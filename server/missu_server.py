"""Missu local server (stdlib only, loopback). Serves web/ + JSON/NDJSON API; talks to llama.cpp llama-server."""
import json, os, re, secrets, sys, threading, hashlib, urllib.request, urllib.error
from http.server import ThreadingHTTPServer, BaseHTTPRequestHandler
from urllib.parse import urlparse, parse_qs

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from db import Store
import persona, components

HOME = os.environ.get("MISSU_HOME", ROOT)            # user data/models/bin live here (installed app: %LOCALAPPDATA%\MissuAI)
WEB = os.environ.get("MISSU_WEB", os.path.join(ROOT, "web"))
_cfg = os.path.join(HOME, "config.json")
CFG = json.load(open(_cfg if os.path.exists(_cfg) else os.path.join(ROOT, "config.json")))
os.makedirs(os.path.join(HOME, os.path.dirname(CFG["db_path"])), exist_ok=True)
STORE = Store(os.path.join(HOME, CFG["db_path"]))
SETUP = components.Setup(HOME, CFG)
INFER_LOCK = threading.Lock()          # one inference at a time (8 GB RAM)
TOKENS = {}                            # owner-unlock tokens (memory only)
REMEMBER = re.compile(r"^\s*(yaad\s*rakh(?:o|na)|remember(?:\s+that)?)\s*[:,-]?\s*(shared\s*[:,-]\s*)?(.+)$", re.I | re.S)

def character():
    return persona.character_state(STORE.get("birthday"), STORE.get("start_age"), STORE.get("start_year"))

def pin_hash(pin):
    return hashlib.sha256(("missu|" + pin).encode()).hexdigest()

def resolve_speaker(sid, token):
    sp = STORE.speaker(sid or "unknown") or STORE.speaker("unknown")
    if sp["role"] == "owner" and STORE.get("owner_pin") and TOKENS.get(token) != "owner":
        return STORE.speaker("unknown"), True   # owner locked -> least privilege
    return sp, False

def stream_llama(messages):
    body = json.dumps({"messages": messages, "stream": True, "max_tokens": CFG["max_reply_tokens"],
                       "temperature": 0.7, "top_p": 0.9, "repeat_penalty": 1.1}).encode()
    req = urllib.request.Request(CFG["llama_url"] + "/v1/chat/completions", body, {"Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=120) as r:
        for line in r:
            line = line.decode("utf-8", "ignore").strip()
            if not line.startswith("data:"):
                continue
            data = line[5:].strip()
            if data == "[DONE]":
                return
            try:
                tok = json.loads(data)["choices"][0]["delta"].get("content")
            except Exception:
                continue
            if tok:
                yield tok

def build_messages(sp, text):
    mems = STORE.search_memories(sp, text, CFG["memory_top_k"])
    mode = STORE.get("persona_mode", "missu")
    msgs = [{"role": "system", "content": persona.system_prompt(mode, sp, mems, character())}]
    hist, budget = [], CFG["history_chars"]
    for m in reversed(STORE.recent(sp, 12)):
        line = m["text"]
        budget -= len(line)
        if budget < 0:
            break
        if m["role"] == "user":
            hist.append({"role": "user", "content": f"[{m['name']}] {line}"})
        else:
            hist.append({"role": "assistant", "content": line})
    msgs += list(reversed(hist))
    msgs.append({"role": "user", "content": f"[{sp['name']}] {text}"})
    return msgs

class H(BaseHTTPRequestHandler):
    server_version = "Missu/0.1"
    def log_message(self, *a): pass

    def _ok_origin(self):
        o = self.headers.get("Origin")
        return not o or urlparse(o).hostname in ("127.0.0.1", "localhost")
    def _json(self, obj, code=200):
        b = json.dumps(obj, ensure_ascii=False).encode()
        self.send_response(code); self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def _body(self):
        n = int(self.headers.get("Content-Length") or 0)
        return json.loads(self.rfile.read(min(n, 65536)) or b"{}")

    def do_GET(self):
        u = urlparse(self.path); q = parse_qs(u.query)
        if u.path.startswith("/api/"):
            if not self._ok_origin(): return self._json({"error": "origin"}, 403)
            sp, locked = resolve_speaker(q.get("speaker", ["unknown"])[0], self.headers.get("X-Token"))
            if u.path == "/api/state":
                return self._json({"speakers": STORE.speakers(), "character": character(), "persona_mode": STORE.get("persona_mode", "missu"),
                                   "owner_locked": bool(STORE.get("owner_pin")), "birthday": STORE.get("birthday"),
                                   "installed": SETUP.installed(), "model_ready": SETUP.llama_up(), "tuned": SETUP.tuned})
            if u.path == "/api/setup":
                return self._json({**SETUP.status, "installed": SETUP.installed(), "missing": SETUP.missing()})
            if u.path == "/api/hardware":
                return self._json({"hw": SETUP.detect("refresh" in q), "prefs": SETUP.prefs, "tuned": SETUP.tuned, "missing": SETUP.missing(),
                                   "models": {k: {"label": v["label"], "mb": v["mb"]} for k, v in components.MODELS.items()},
                                   "gpu_active": SETUP.used_gpu, "gpu_failed": SETUP.gpu_failed})
            if u.path == "/api/memories":
                return self._json({"memories": STORE.list_memories(sp), "locked": locked})
            return self._json({"error": "not found"}, 404)
        path = "index.html" if u.path in ("/", "") else u.path.lstrip("/")
        full = os.path.normpath(os.path.join(WEB, path))
        if not full.startswith(os.path.normpath(WEB)) or not os.path.isfile(full):
            self.send_response(404); self.end_headers(); return
        b = open(full, "rb").read()
        self.send_response(200); self.send_header("Content-Type", "text/html; charset=utf-8" if full.endswith(".html") else ("image/svg+xml" if full.endswith(".svg") else "application/octet-stream"))
        self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)

    def do_POST(self):
        if not self._ok_origin(): return self._json({"error": "origin"}, 403)
        u = urlparse(self.path); d = self._body(); tok = self.headers.get("X-Token")
        if u.path == "/api/setup/start":
            SETUP.start({k: d[k] for k in ("profile", "gpu", "model") if k in d}); return self._json({"ok": True})
        if u.path == "/api/hardware":
            sp, _ = resolve_speaker(d.get("speaker"), tok)
            if STORE.get("owner_pin") and sp["role"] != "owner": return self._json({"error": "owner only"}, 403)
            SETUP.set_prefs(d); STORE.audit("hardware", json.dumps(SETUP.prefs))
            if SETUP.installed(): SETUP.restart_llama()
            return self._json({"ok": True, "missing": SETUP.missing()})
        if u.path == "/api/unlock":
            if STORE.get("owner_pin") == pin_hash(str(d.get("pin", ""))):
                t = secrets.token_urlsafe(16); TOKENS[t] = "owner"; STORE.audit("owner_unlock"); return self._json({"token": t})
            STORE.audit("owner_unlock_failed"); return self._json({"error": "wrong pin"}, 403)
        if u.path == "/api/guest":
            return self._json({"id": STORE.add_guest(str(d.get("name", "Guest")))})
        if u.path == "/api/delete_memory":
            sp, _ = resolve_speaker(d.get("speaker"), tok)
            ok = STORE.delete_memory(sp, int(d.get("id", 0))); STORE.audit("memory_delete", f"{sp['id']}:{d.get('id')}:{ok}")
            return self._json({"deleted": ok})
        if u.path == "/api/settings":
            sp, _ = resolve_speaker(d.get("speaker"), tok)
            if sp["role"] != "owner": return self._json({"error": "owner only"}, 403)
            for k in ("persona_mode", "birthday", "start_age", "start_year"):
                if k in d: STORE.put(k, d[k])
            if d.get("owner_name"): STORE.rename_owner(d["owner_name"])
            if d.get("owner_pin"): STORE.put("owner_pin", pin_hash(str(d["owner_pin"])))
            STORE.audit("settings", ",".join(d.keys())); return self._json({"ok": True})
        if u.path == "/api/chat":
            return self.chat(d, tok)
        self._json({"error": "not found"}, 404)

    def chat(self, d, tok):
        text = str(d.get("text", "")).strip()[:1000]
        sp, locked = resolve_speaker(d.get("speaker"), tok)
        self.send_response(200); self.send_header("Content-Type", "application/x-ndjson; charset=utf-8"); self.end_headers()
        def out(o): self.wfile.write((json.dumps(o, ensure_ascii=False) + "\n").encode()); self.wfile.flush()
        if not text: return out({"done": True})
        mid = STORE.add_message(sp["id"], "user", text, d.get("input_type", "typed"))
        m = REMEMBER.match(text)
        reply = ""
        if m:   # explicit user-confirmed memory write only
            if sp["role"] == "unknown":
                reply = "Pehle batao tum kaun ho (speaker select karo), tab main yaad rakh paungi."
            else:
                STORE.save_memory(sp, m.group(3), shared=bool(m.group(2)), source_msg_id=mid)
                STORE.audit("memory_save", sp["id"]); reply = "Theek hai, yaad rakh liya. ✔"
            out({"t": reply})
        else:
            try:
                with INFER_LOCK:
                    SETUP.touch(True)
                    try:
                        if not SETUP.llama_up():
                            out({"w": "Missu jag rahi hai… (10-30 sec)"})
                            if not SETUP.ensure_running(120): raise OSError("model start fail")
                        for tkn in stream_llama(build_messages(sp, text)):
                            reply += tkn; out({"t": tkn})
                    finally:
                        SETUP.touch(False)
            except (urllib.error.URLError, ConnectionError, TimeoutError, OSError):
                reply = "(Model offline hai — llama-server start karo. Chat aur memory kaam kar rahe hain.)"; out({"t": reply})
        STORE.add_message("missu", "missu", reply.strip() or "…", reply_to=mid)
        out({"done": True, "locked": locked})

threading.Thread(target=SETUP.idle_watch, daemon=True).start()

def make_server():
    return ThreadingHTTPServer((CFG["host"], CFG["port"]), H)

if __name__ == "__main__":
    srv = make_server()
    print(f"Missu running on http://{CFG['host']}:{CFG['port']}  (loopback only)")
    try: srv.serve_forever()
    except KeyboardInterrupt: SETUP.stop_llama()

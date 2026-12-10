"""First-run downloader + llama-server process manager (stdlib only)."""
import json, os, re, subprocess, threading, time, urllib.request, urllib.error, zipfile, shutil

LLAMA_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest"
MODEL_URL = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q5_k_m.gguf"
MODEL_MIN_BYTES = 300_000_000
UA = {"User-Agent": "MissuAI-installer"}
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)

def download(url, dest, cb, tries=4):
    part, last = dest + ".part", None
    for attempt in range(tries):
        try:
            have = os.path.getsize(part) if os.path.exists(part) else 0
            hdr = dict(UA); 
            if have: hdr["Range"] = f"bytes={have}-"
            try:
                r = urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=60)
            except urllib.error.HTTPError as e:
                if e.code == 416: os.replace(part, dest); return
                raise
            with r:
                resumed = have and r.status == 206
                total = int(r.headers.get("Content-Length") or 0) + (have if resumed else 0)
                done = have if resumed else 0
                with open(part, "ab" if resumed else "wb") as f:
                    while True:
                        b = r.read(1 << 18)
                        if not b: break
                        f.write(b); done += len(b)
                        cb(done, total)
            os.replace(part, dest); return
        except (urllib.error.URLError, ConnectionError, TimeoutError, OSError) as e:
            last = e; time.sleep(2 + attempt * 2)
    raise RuntimeError(f"Download fail (internet check karo): {last}")

class Setup:
    def __init__(self, home, cfg):
        self.home, self.cfg = home, cfg
        self.bin_dir = os.path.join(home, "bin")
        self.choice_file = os.path.join(home, "model_choice.txt")
        self.choose(open(self.choice_file).read().strip() if os.path.exists(self.choice_file) else "q5_k_m")
        self.status = {"stage": "idle", "pct": 0, "msg": "", "error": "", "running": False}
        self.proc = None

    def choose(self, q):
        q = q if q in ("q5_k_m", "q4_k_m") else "q5_k_m"
        self.quant = q
        self.model_path = os.path.join(self.home, f"models/qwen2.5-0.5b-instruct-{q}.gguf")
        self.model_url = MODEL_URL.replace("q5_k_m", q)
        try: open(self.choice_file, "w").write(q)
        except OSError: pass

    def server_exe(self):
        for root, _, files in os.walk(self.bin_dir):
            if "llama-server.exe" in files or "llama-server" in files:
                return os.path.join(root, "llama-server.exe" if "llama-server.exe" in files else "llama-server")
        return None
    def model_ok(self): return os.path.isfile(self.model_path) and os.path.getsize(self.model_path) >= MODEL_MIN_BYTES
    def installed(self): return bool(self.server_exe()) and self.model_ok()

    def _set(self, stage=None, pct=None, msg=None, error=None):
        for k, v in (("stage", stage), ("pct", pct), ("msg", msg), ("error", error)):
            if v is not None: self.status[k] = v

    def start(self, quant=None):
        if self.status["running"] or self.installed(): return
        if quant: self.choose(quant)
        self.status.update(running=True, error="")
        threading.Thread(target=self._run, daemon=True).start()

    def _run(self):
        try:
            os.makedirs(self.bin_dir, exist_ok=True); os.makedirs(os.path.dirname(self.model_path), exist_ok=True)
            if shutil.disk_usage(self.home).free < 1_500_000_000: raise RuntimeError("Kam se kam 1.5 GB free disk chahiye.")
            if not self.server_exe():
                self._set("engine", 0, "Missu engine (llama.cpp) dhoondh rahi hoon…")
                rel = json.load(urllib.request.urlopen(urllib.request.Request(LLAMA_API, headers=UA), timeout=30))
                assets = [a for a in rel["assets"] if a["name"].endswith(".zip")]
                pick = next((a for a in assets if re.search(r"win-cpu-x64", a["name"])), None) or \
                       next((a for a in assets if re.search(r"win.*(noavx|avx\.)", a["name"])), None)
                if not pick: raise RuntimeError("Windows CPU build release me nahi mila.")
                z = os.path.join(self.home, "engine.zip")
                download(pick["browser_download_url"], z, lambda d, t: self._set("engine", int(d * 100 / t) if t else 0, f"Engine download {d >> 20} MB"))
                self._set("engine", 100, "Engine unpack ho raha hai…")
                with zipfile.ZipFile(z) as zf: zf.extractall(self.bin_dir)
                os.remove(z)
                exe = self.server_exe()
                if not exe: raise RuntimeError("llama-server zip me nahi mila.")
                try:
                    ok = subprocess.run([exe, "--version"], capture_output=True, timeout=40, creationflags=NOWIN, cwd=os.path.dirname(exe)).returncode == 0
                except Exception: ok = False
                if not ok: raise RuntimeError("Engine is CPU par nahi chala (shayad AVX nahi). Issue report karo / no-AVX build chahiye.")
            if not self.model_ok():
                self._set("model", 0, "Qwen2.5-0.5B model download…")
                download(self.model_url, self.model_path, lambda d, t: self._set("model", int(d * 100 / t) if t else 0, f"Model {d >> 20} / {t >> 20} MB"))
                if not self.model_ok(): raise RuntimeError("Model file adhoori hai, dobara try karo.")
            self._set("done", 100, "Sab ready ✔")
            self.start_llama()
        except Exception as e:
            self._set("error", None, None, str(e))
        finally:
            self.status["running"] = False

    # ---- llama-server process
    def llama_up(self):
        try:
            urllib.request.urlopen(self.cfg["llama_url"] + "/health", timeout=2); return True
        except urllib.error.HTTPError as e: return e.code == 503 and False
        except Exception: return False
    def start_llama(self):
        if not self.installed() or self.llama_up() or (self.proc and self.proc.poll() is None): return
        port = self.cfg["llama_url"].rsplit(":", 1)[1]
        exe = self.server_exe()
        self.proc = subprocess.Popen([exe, "-m", self.model_path, "-c", str(self.cfg["ctx_size"]), "-t", str(self.cfg["threads"]),
                                      "--host", "127.0.0.1", "--port", port], cwd=os.path.dirname(exe), creationflags=NOWIN,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    def stop_llama(self):
        if self.proc and self.proc.poll() is None: self.proc.terminate()

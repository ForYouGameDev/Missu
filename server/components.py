"""First-run downloader + llama-server process manager (stdlib only)."""
import json, os, re, subprocess, tarfile, threading, time, urllib.request, urllib.error, zipfile, shutil

LLAMA_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=12"
ENGINE_PATTERNS = [r"win-cpu-x64", r"cpu-win-x64", r"win-noavx-x64", r"win-avx-x64"]   # newest naming first
ENGINE_FALLBACK = "https://github.com/ggml-org/llama.cpp/releases/download/b10621/llama-b10621-bin-win-cpu-x64.zip"
MODEL_URL = "https://huggingface.co/Qwen/Qwen2.5-0.5B-Instruct-GGUF/resolve/main/qwen2.5-0.5b-instruct-q5_k_m.gguf"
MODEL_MIN_BYTES = 300_000_000
UA = {"User-Agent": "MissuAI-installer"}
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JOB = None

def _bind_to_job(proc):
    """Windows: tie llama-server's life to Missu — if Missu closes OR crashes, Windows kills it (RAM freed)."""
    global _JOB
    if os.name != "nt": return
    try:
        import ctypes
        from ctypes import wintypes as w
        class IOC(ctypes.Structure): _fields_ = [(n, ctypes.c_ulonglong) for n in ("a", "b", "c", "d", "e", "f")]
        class BASIC(ctypes.Structure): _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", w.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", w.DWORD), ("f", ctypes.c_size_t), ("g", w.DWORD), ("h", w.DWORD)]
        class EXT(ctypes.Structure): _fields_ = [("Basic", BASIC), ("Io", IOC), ("p1", ctypes.c_size_t), ("p2", ctypes.c_size_t), ("p3", ctypes.c_size_t), ("p4", ctypes.c_size_t)]
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = w.HANDLE
        k.AssignProcessToJobObject.argtypes = [w.HANDLE, w.HANDLE]
        if _JOB is None:
            _JOB = k.CreateJobObjectW(None, None)
            info = EXT(); info.Basic.LimitFlags = 0x2000          # KILL_ON_JOB_CLOSE
            k.SetInformationJobObject(_JOB, 9, ctypes.byref(info), ctypes.sizeof(info))
        k.AssignProcessToJobObject(_JOB, w.HANDLE(int(proc._handle)))
    except Exception:
        pass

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
        self.proc, self.last_used, self.busy = None, time.time(), 0

    def find_engine_url(self):
        """Scan the latest releases (newest first) for a Windows CPU build; fall back to a pinned known tag."""
        names = []
        try:
            rels = json.load(urllib.request.urlopen(urllib.request.Request(LLAMA_API, headers=UA), timeout=30))
            for pat in ENGINE_PATTERNS:
                for rel in rels:
                    if rel.get("draft"): continue
                    for a in rel.get("assets", []):
                        n = a["name"]
                        if "win" in n: names.append(n)
                        if re.search(pat, n) and n.endswith((".zip", ".tar.gz")) and "cudart" not in n:
                            return a["browser_download_url"]
        except Exception as e:
            names.append(f"(API error: {e})")
        try:    # pinned fallback
            urllib.request.urlopen(urllib.request.Request(ENGINE_FALLBACK, headers={**UA, "Range": "bytes=0-0"}), timeout=30).close()
            return ENGINE_FALLBACK
        except Exception:
            raise RuntimeError("Engine release nahi mila. Mile naam: " + (", ".join(sorted(set(names))[:6]) or "koi nahi") + " — internet/GitHub access check karo.")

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
                url = self.find_engine_url()
                z = os.path.join(self.home, "engine.pkg")
                download(url, z, lambda d, t: self._set("engine", int(d * 100 / t) if t else 0, f"Engine download {d >> 20} MB"))
                self._set("engine", 100, "Engine unpack ho raha hai…")
                if zipfile.is_zipfile(z):
                    with zipfile.ZipFile(z) as zf: zf.extractall(self.bin_dir)
                else:
                    with tarfile.open(z) as tf: tf.extractall(self.bin_dir)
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
        _bind_to_job(self.proc)
    def ensure_running(self, timeout=120):
        """Lazy start: model RAM is used only while Missu is actually in use."""
        if self.llama_up(): return True
        self.start_llama()
        end = time.time() + timeout
        while time.time() < end:
            if self.llama_up(): return True
            if self.proc and self.proc.poll() is not None: return False
            time.sleep(0.5)
        return False
    def touch(self, busy=None):
        self.last_used = time.time()
        if busy is not None: self.busy = max(0, self.busy + (1 if busy else -1))
    def idle_watch(self):
        """Unload the model (free its RAM) after N idle seconds. 0 = never."""
        while True:
            time.sleep(15)
            limit = self.cfg.get("idle_unload_seconds", 300)
            if limit and self.proc and self.proc.poll() is None and not self.busy and time.time() - self.last_used > limit:
                self.stop_llama()
    def stop_llama(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try: self.proc.wait(5)
            except Exception: self.proc.kill()

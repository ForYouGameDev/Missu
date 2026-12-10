"""Hardware detection, first-run downloader (engine/GPU engine/model) and llama-server manager (stdlib only)."""
import json, os, platform, re, subprocess, tarfile, threading, time, urllib.request, urllib.error, zipfile, shutil

LLAMA_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=12"
CPU_PATTERNS = [r"win-cpu-x64", r"cpu-win-x64", r"win-noavx-x64", r"win-avx-x64"]
VULKAN_PATTERNS = [r"win-vulkan-x64", r"vulkan-win-x64"]
CPU_FALLBACK = "https://github.com/ggml-org/llama.cpp/releases/download/b10621/llama-b10621-bin-win-cpu-x64.zip"
VULKAN_FALLBACK = "https://github.com/ggml-org/llama.cpp/releases/download/b10621/llama-b10621-bin-win-vulkan-x64.zip"
HF = "https://huggingface.co/Qwen/{repo}/resolve/main/{file}"
MODELS = {   # kv = approx KV-cache KB per token
    "q5_k_m":  dict(label="Qwen2.5-0.5B · Q5_K_M — behtar quality", repo="Qwen2.5-0.5B-Instruct-GGUF", file="qwen2.5-0.5b-instruct-q5_k_m.gguf", mb=420, min=300_000_000, kv=12),
    "q4_k_m":  dict(label="Qwen2.5-0.5B · Q4_K_M — tez, kam RAM", repo="Qwen2.5-0.5B-Instruct-GGUF", file="qwen2.5-0.5b-instruct-q4_k_m.gguf", mb=400, min=300_000_000, kv=12),
    "1.5b_q4": dict(label="Qwen2.5-1.5B · Q4_K_M — zyada smart, slow (~1.1 GB, 16 GB RAM / achhe CPU ke liye)", repo="Qwen2.5-1.5B-Instruct-GGUF", file="qwen2.5-1.5b-instruct-q4_k_m.gguf", mb=1100, min=800_000_000, kv=28),
}
PROFILES = {"low": (1024, 128), "balanced": (4096, 512), "high": (8192, 512)}   # (max ctx, batch)
UA = {"User-Agent": "MissuAI-installer"}
NOWIN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_JOB = None

def ram_mb():
    """(total, available) physical RAM in MB."""
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as w
            class MS(ctypes.Structure):
                _fields_ = [("dwLength", w.DWORD), ("dwMemoryLoad", w.DWORD), ("tp", ctypes.c_ulonglong), ("ap", ctypes.c_ulonglong),
                            ("a", ctypes.c_ulonglong), ("b", ctypes.c_ulonglong), ("c", ctypes.c_ulonglong), ("d", ctypes.c_ulonglong), ("e", ctypes.c_ulonglong)]
            m = MS(); m.dwLength = ctypes.sizeof(m); ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m))
            return m.tp >> 20, m.ap >> 20
        info = {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo")}
        return info["MemTotal"] >> 10, info["MemAvailable"] >> 10
    except Exception:
        return 8192, 3000

def win_info():
    v = platform.version().split("."); build = int(v[2]) if len(v) > 2 and v[2].isdigit() else 0
    arch = platform.machine().lower()
    name = "Windows 11" if build >= 22000 else "Windows 10" if build >= 10240 else f"{platform.system()} {platform.release()}"
    ok = os.name != "nt" or (build >= 17763 and arch in ("amd64", "x86_64"))
    return {"name": name, "build": build, "arch": arch, "ok": ok,
            "warn": "" if ok else "Windows 10 (1809+) 64-bit chahiye; is system par Missu shayad na chale."}

def classify_gpu(name):
    n = name or ""
    if re.search(r"NVIDIA|GeForce|GTX|RTX|Quadro|Radeon\s*(RX|Pro|R9|R7)|Arc\s*A", n, re.I): kind = "discrete"
    else: kind = "integrated"
    return {"name": n, "kind": kind}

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
            hdr = dict(UA)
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
        self.bin_dir, self.gpu_dir = os.path.join(home, "bin"), os.path.join(home, "bin_gpu")
        self.prefs_file = os.path.join(home, "hardware.json")
        self.prefs = {"profile": "auto", "gpu": "off", "model": "q5_k_m"}
        try: self.prefs.update(json.load(open(self.prefs_file)))
        except Exception:
            old = os.path.join(home, "model_choice.txt")      # migrate older installs
            if os.path.exists(old): self.prefs["model"] = open(old).read().strip()
        if self.prefs["model"] not in MODELS: self.prefs["model"] = "q5_k_m"
        self.status = {"stage": "idle", "pct": 0, "msg": "", "error": "", "running": False}
        self.proc, self.last_used, self.busy, self.tuned = None, time.time(), 0, {}
        self.used_gpu, self.gpu_failed, self._hw = False, False, None

    # ---- preferences / model
    @property
    def model_key(self): return self.prefs["model"]
    @property
    def model_path(self): return os.path.join(self.home, "models", MODELS[self.model_key]["file"])
    @property
    def model_url(self): m = MODELS[self.model_key]; return HF.format(repo=m["repo"], file=m["file"])
    def set_prefs(self, d):
        for k, allowed in (("profile", ("auto",) + tuple(PROFILES)), ("gpu", ("off", "auto", "on")), ("model", tuple(MODELS))):
            if d.get(k) in allowed: self.prefs[k] = d[k]
        self.gpu_failed = False
        try: json.dump(self.prefs, open(self.prefs_file, "w"))
        except OSError: pass

    # ---- hardware
    def detect(self, refresh=False):
        if self._hw and not refresh: return self._hw
        total, avail = ram_mb()
        cpu = {"name": platform.processor() or "CPU", "cores": os.cpu_count() or 2, "avx2": None}
        gpus = []
        if os.name == "nt":
            try:
                import ctypes
                cpu["avx2"] = bool(ctypes.windll.kernel32.IsProcessorFeaturePresent(40))
                ps = ("$c=Get-CimInstance Win32_Processor|select -First 1 Name;$g=@(Get-CimInstance Win32_VideoController|select Name);"
                      "ConvertTo-Json -Compress -Depth 3 @{cpu=$c.Name;gpu=@($g|%{$_.Name})}")
                j = json.loads(subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True, timeout=25, creationflags=NOWIN).stdout)
                cpu["name"] = (j.get("cpu") or cpu["name"]).strip()
                g = j.get("gpu") or []; g = [g] if isinstance(g, str) else g
                gpus = [classify_gpu(x) for x in g if x]
            except Exception: pass
        slow = (cpu["avx2"] is False) or bool(re.search(r"Pentium|Celeron|Atom", cpu["name"], re.I))
        if total < 3500: prof, model = "low", "q4_k_m"
        elif total < 12000: prof, model = "balanced", "q5_k_m"
        else: prof, model = "high", ("q5_k_m" if slow else "1.5b_q4")
        discrete = any(g["kind"] == "discrete" for g in gpus)
        self._hw = {"ram_total_mb": total, "ram_free_mb": avail, "cpu": cpu, "slow_cpu": slow, "gpus": gpus, "discrete_gpu": discrete,
                    "windows": win_info(), "rec": {"profile": prof, "model": model, "gpu": "auto" if discrete else "off"}}
        return self._hw
    def profile(self):
        p = self.prefs["profile"]
        return p if p in PROFILES else self.detect()["rec"]["profile"]
    def want_gpu(self):
        g = self.prefs["gpu"]
        return g == "on" or (g == "auto" and self.detect()["discrete_gpu"])

    # ---- files
    def _find_exe(self, d):
        for root, _, files in os.walk(d):
            for n in ("llama-server.exe", "llama-server"):
                if n in files: return os.path.join(root, n)
        return None
    def server_exe(self): return self._find_exe(self.bin_dir)
    def gpu_exe(self): return self._find_exe(self.gpu_dir)
    def model_ok(self): return os.path.isfile(self.model_path) and os.path.getsize(self.model_path) >= MODELS[self.model_key]["min"]
    def installed(self): return bool(self.server_exe()) and self.model_ok()
    def missing(self):
        m = []
        if not self.server_exe(): m.append("engine")
        if self.want_gpu() and not self.gpu_exe() and not self.gpu_failed: m.append("gpu_engine")
        if not self.model_ok(): m.append("model")
        return m

    def find_engine_url(self, patterns, fallback):
        names = []
        try:
            rels = json.load(urllib.request.urlopen(urllib.request.Request(LLAMA_API, headers=UA), timeout=30))
            for pat in patterns:
                for rel in rels:
                    if rel.get("draft"): continue
                    for a in rel.get("assets", []):
                        n = a["name"]
                        if "win" in n: names.append(n)
                        if re.search(pat, n) and n.endswith((".zip", ".tar.gz")) and "cudart" not in n:
                            return a["browser_download_url"]
        except Exception as e:
            names.append(f"(API error: {e})")
        try:
            urllib.request.urlopen(urllib.request.Request(fallback, headers={**UA, "Range": "bytes=0-0"}), timeout=30).close()
            return fallback
        except Exception:
            raise RuntimeError("Engine release nahi mila. Mile naam: " + (", ".join(sorted(set(names))[:6]) or "koi nahi") + " — internet/GitHub access check karo.")

    def _set(self, stage=None, pct=None, msg=None, error=None):
        for k, v in (("stage", stage), ("pct", pct), ("msg", msg), ("error", error)):
            if v is not None: self.status[k] = v

    def start(self, prefs=None):
        if self.status["running"]: return
        if prefs: self.set_prefs(prefs)
        if not self.missing(): return
        self.status.update(running=True, error="")
        threading.Thread(target=self._run, daemon=True).start()

    def _get_engine(self, dest, patterns, fallback, stage, label):
        os.makedirs(dest, exist_ok=True)
        self._set(stage, 0, f"{label} dhoondh rahi hoon…")
        z = os.path.join(self.home, "engine.pkg")
        download(self.find_engine_url(patterns, fallback), z, lambda d, t: self._set(stage, int(d * 100 / t) if t else 0, f"{label} download {d >> 20} MB"))
        self._set(stage, 100, f"{label} unpack ho raha hai…")
        if zipfile.is_zipfile(z):
            with zipfile.ZipFile(z) as zf: zf.extractall(dest)
        else:
            with tarfile.open(z) as tf: tf.extractall(dest)
        os.remove(z)
        exe = self._find_exe(dest)
        if not exe: raise RuntimeError("llama-server package me nahi mila.")
        try: ok = subprocess.run([exe, "--version"], capture_output=True, timeout=40, creationflags=NOWIN, cwd=os.path.dirname(exe)).returncode == 0
        except Exception: ok = False
        return exe, ok

    def _run(self):
        try:
            os.makedirs(os.path.join(self.home, "models"), exist_ok=True)
            if shutil.disk_usage(self.home).free < 1_500_000_000 + MODELS[self.model_key]["mb"] * 2**20: raise RuntimeError("Disk me jagah kam hai (kam se kam ~2 GB free chahiye).")
            if not self.server_exe():
                _, ok = self._get_engine(self.bin_dir, CPU_PATTERNS, CPU_FALLBACK, "engine", "Missu engine (CPU)")
                if not ok: raise RuntimeError("Engine is CPU par nahi chala (shayad AVX nahi). Issue report karo / no-AVX build chahiye.")
            if self.want_gpu() and not self.gpu_exe() and not self.gpu_failed:
                try:
                    _, ok = self._get_engine(self.gpu_dir, VULKAN_PATTERNS, VULKAN_FALLBACK, "gpu", "GPU engine (Vulkan)")
                    if not ok: self.gpu_failed = True; shutil.rmtree(self.gpu_dir, ignore_errors=True)
                except Exception: self.gpu_failed = True; shutil.rmtree(self.gpu_dir, ignore_errors=True)   # GPU is optional -> CPU continues
            if not self.model_ok():
                self._set("model", 0, f"{MODELS[self.model_key]['label'].split(' — ')[0]} download…")
                download(self.model_url, self.model_path, lambda d, t: self._set("model", int(d * 100 / t) if t else 0, f"Model {d >> 20} / {t >> 20} MB"))
                if not self.model_ok(): raise RuntimeError("Model file adhoori hai, dobara try karo.")
            self._set("done", 100, "Sab ready ✔" + (" (GPU nahi chala, CPU use hoga)" if self.gpu_failed and self.want_gpu() else ""))
        except Exception as e:
            self._set("error", None, None, str(e))
        finally:
            self.status["running"] = False

    # ---- tuning from real hardware + chosen profile
    def tune(self):
        total, avail = ram_mb()
        m = MODELS[self.model_key]
        model_mb = (os.path.getsize(self.model_path) >> 20) if os.path.isfile(self.model_path) else m["mb"]
        cap_ctx, cap_batch = PROFILES[self.profile()]
        budget_mb = avail * 0.5 - model_mb - 250          # keep half of free RAM for Windows + other apps
        ctx = int(max(512, min(cap_ctx, budget_mb * 1024 / m["kv"])) // 256 * 256)
        batch = min(cap_batch, 512 if avail >= 3000 else 256 if avail >= 1800 else 128)
        threads = os.cpu_count() or 2
        if avail < 1200: threads = min(threads, 2)
        t = {"profile": self.profile(), "model": self.model_key, "ram_total_mb": total, "ram_free_mb": avail, "ctx": ctx, "batch": batch, "threads": threads,
             "gpu": False, "note": "RAM kam hai: chhota context, Q4_K_M model behtar rahega." if avail < 1500 else "ok"}
        self.tuned = t
        self.cfg["history_chars"] = int(ctx * 1.15)
        self.cfg["max_reply_tokens"] = min(200, ctx // 4)
        return t

    # ---- llama-server process
    def llama_up(self):
        try:
            urllib.request.urlopen(self.cfg["llama_url"] + "/health", timeout=2); return True
        except Exception: return False
    def start_llama(self):
        if not self.installed() or self.llama_up() or (self.proc and self.proc.poll() is None): return
        if self.proc and self.used_gpu: self.gpu_failed = True       # GPU run died -> fall back to CPU
        port = self.cfg["llama_url"].rsplit(":", 1)[1]
        t = self.tune() if self.cfg.get("auto_tune", True) else {"ctx": self.cfg["ctx_size"], "threads": self.cfg["threads"], "batch": 512}
        gexe = self.gpu_exe() if (self.want_gpu() and not self.gpu_failed) else None
        exe = gexe or self.server_exe()
        self.used_gpu = bool(gexe); self.tuned["gpu"] = self.used_gpu
        args = [exe, "-m", self.model_path, "-c", str(t["ctx"]), "-t", str(t["threads"]), "-b", str(t["batch"]), "-ub", str(t["batch"]), "-np", "1"]
        if gexe: args += ["-ngl", "99"]
        self.proc = subprocess.Popen(args + ["--host", "127.0.0.1", "--port", port], cwd=os.path.dirname(exe), creationflags=NOWIN,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        _bind_to_job(self.proc)
    def ensure_running(self, timeout=120):
        if self.llama_up(): return True
        self.start_llama()
        end = time.time() + timeout
        while time.time() < end:
            if self.llama_up(): return True
            if self.proc and self.proc.poll() is not None:
                if self.used_gpu and not self.gpu_failed: self.start_llama(); continue
                return False
            time.sleep(0.5)
        return False
    def restart_llama(self):
        self.stop_llama(); self.proc = None; self.used_gpu = False
        threading.Thread(target=self.start_llama, daemon=True).start()
    def touch(self, busy=None):
        self.last_used = time.time()
        if busy is not None: self.busy = max(0, self.busy + (1 if busy else -1))
    def idle_watch(self):
        while True:
            time.sleep(15)
            limit = self.cfg.get("idle_unload_seconds", 0)
            if limit and self.proc and self.proc.poll() is None and not self.busy and time.time() - self.last_used > limit:
                self.stop_llama()
    def stop_llama(self):
        if self.proc and self.proc.poll() is None:
            self.proc.terminate()
            try: self.proc.wait(5)
            except Exception: self.proc.kill()

"""Hardware detection, first-run downloader (engine/GPU engine/model) and llama-server manager (stdlib only)."""
import json, os, platform, re, signal, socket, subprocess, tarfile, threading, time, urllib.request, urllib.error, zipfile, shutil

LLAMA_API = "https://api.github.com/repos/ggml-org/llama.cpp/releases?per_page=12"
CPU_PATTERNS = [r"win-cpu-x64", r"cpu-win-x64", r"win-noavx-x64", r"win-avx-x64"]
VULKAN_PATTERNS = [r"win-vulkan-x64", r"vulkan-win-x64"]
CPU_FALLBACK = "https://github.com/ggml-org/llama.cpp/releases/download/b10621/llama-b10621-bin-win-cpu-x64.zip"
VULKAN_FALLBACK = "https://github.com/ggml-org/llama.cpp/releases/download/b10621/llama-b10621-bin-win-vulkan-x64.zip"
HF = "https://huggingface.co/{repo}/resolve/main/{file}"
# kv = approx KV-cache KB per token (Qwen3.5 is a hybrid model, values are conservative estimates)
# mb = download size, min = smallest byte size that still counts as a complete file, params = billions
# think_off = Qwen3.5 thinks by default -> Missu turns thinking off (short, fast replies)
MODELS = {
    "q4_k_m":  dict(label="Qwen2.5-0.5B · Q4_K_M — tez, kam RAM (4 GB PC ke liye)", repo="Qwen/Qwen2.5-0.5B-Instruct-GGUF", file="qwen2.5-0.5b-instruct-q4_k_m.gguf", mb=400, min=300_000_000, kv=12, params=0.5),
    "q5_k_m":  dict(label="Qwen2.5-0.5B · Q5_K_M — behtar quality (default)", repo="Qwen/Qwen2.5-0.5B-Instruct-GGUF", file="qwen2.5-0.5b-instruct-q5_k_m.gguf", mb=420, min=300_000_000, kv=12, params=0.5),
    "q35_0_8b": dict(label="Qwen3.5-0.8B · Q4_K_M — naya, chhota (~0.6 GB)", repo="bartowski/Qwen_Qwen3.5-0.8B-GGUF", file="Qwen_Qwen3.5-0.8B-Q4_K_M.gguf", mb=560, min=450_000_000, kv=24, params=0.8, think_off=True),
    "1.5b_q4": dict(label="Qwen2.5-1.5B · Q4_K_M — zyada smart, slow (~1.1 GB)", repo="Qwen/Qwen2.5-1.5B-Instruct-GGUF", file="qwen2.5-1.5b-instruct-q4_k_m.gguf", mb=1100, min=800_000_000, kv=28, params=1.5),
    "q35_2b":  dict(label="Qwen3.5-2B · Q4_K_M — smart (~1.4 GB, 8 GB RAM ok)", repo="bartowski/Qwen_Qwen3.5-2B-GGUF", file="Qwen_Qwen3.5-2B-Q4_K_M.gguf", mb=1340, min=1_100_000_000, kv=24, params=2.0, think_off=True),
    "3b_q4":   dict(label="Qwen2.5-3B · Q4_K_M — zyada smart (~2.1 GB, 8 GB RAM, slow)", repo="Qwen/Qwen2.5-3B-Instruct-GGUF", file="qwen2.5-3b-instruct-q4_k_m.gguf", mb=2000, min=1_700_000_000, kv=36, params=3.1),
    "q35_4b":  dict(label="Qwen3.5-4B · Q4_K_M — bahut smart (~2.9 GB, 8 GB RAM tight/slow)", repo="bartowski/Qwen_Qwen3.5-4B-GGUF", file="Qwen_Qwen3.5-4B-Q4_K_M.gguf", mb=2900, min=2_300_000_000, kv=40, params=4.0, think_off=True),
    "q35_9b_iq3": dict(label="Qwen3.5-9B · IQ3_XXS — 9B, 8 GB RAM par experimental (~4.5 GB, bahut slow)", repo="bartowski/Qwen_Qwen3.5-9B-GGUF", file="Qwen_Qwen3.5-9B-IQ3_XXS.gguf", mb=4400, min=3_800_000_000, kv=40, params=9.0, think_off=True),
    "q35_9b_q4": dict(label="Qwen3.5-9B · Q4_K_M — 9B best quality (~6.2 GB, 16 GB RAM chahiye)", repo="bartowski/Qwen_Qwen3.5-9B-GGUF", file="Qwen_Qwen3.5-9B-Q4_K_M.gguf", mb=5900, min=5_200_000_000, kv=40, params=9.0, think_off=True),
}
PROFILES = {"tiny": (512, 64), "low": (1024, 128), "balanced": (4096, 512), "high": (8192, 512), "max": (16384, 1024)}   # (max ctx, batch)
RAM_CAPS = (0, 1024, 1536, 2048, 3072, 4096, 6144, 8192, 12288)      # MB limit for Missu's AI model (0 = auto)
IDLE_CHOICES = (-1, 0, 120, 300, 600, 1800)                           # seconds (-1 = use config.json, 0 = never)

def model_fit(m, total_mb, ctx=1024):
    """('ok'|'tight'|'no', needed_mb): file + KV cache + runtime overhead vs total RAM (leave room for Windows)."""
    need = m["mb"] + m["kv"] * ctx / 1024 + 450
    return ("ok" if need <= total_mb * 0.55 else "tight" if need <= total_mb * 0.78 else "no"), int(need)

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
        with open("/proc/meminfo") as f: info = {l.split(":")[0]: int(l.split()[1]) for l in f}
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
        k.SetInformationJobObject.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD]   # 64-bit safe handles
        if _JOB is None:
            _JOB = k.CreateJobObjectW(None, None)
            info = EXT(); info.Basic.LimitFlags = 0x2000          # KILL_ON_JOB_CLOSE
            k.SetInformationJobObject(_JOB, 9, ctypes.byref(info), ctypes.sizeof(info))
        k.AssignProcessToJobObject(_JOB, w.HANDLE(int(proc._handle)))
    except Exception:
        pass


# ---------------- process helpers (RSS / alive / kill / port) — used to PROVE the model really left RAM ----------------
def proc_rss_mb(pid):
    """Resident memory of a process in MB (Windows: working set = what Task Manager shows; Linux: VmRSS)."""
    if not pid: return 0.0
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as w
            class PMC(ctypes.Structure):
                _fields_ = [("cb", w.DWORD), ("PageFaultCount", w.DWORD)] + [(n, ctypes.c_size_t) for n in (
                    "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                    "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = w.HANDLE; k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
            k.CloseHandle.argtypes = [w.HANDLE]
            k.K32GetProcessMemoryInfo.argtypes = [w.HANDLE, ctypes.POINTER(PMC), w.DWORD]
            h = k.OpenProcess(0x1000, False, int(pid))                  # PROCESS_QUERY_LIMITED_INFORMATION
            if not h: return 0.0
            try:
                m = PMC(); m.cb = ctypes.sizeof(m)
                return m.WorkingSetSize / 1048576 if k.K32GetProcessMemoryInfo(h, ctypes.byref(m), m.cb) else 0.0
            finally: k.CloseHandle(h)
        with open(f"/proc/{int(pid)}/status") as f:
            for line in f:
                if line.startswith("VmRSS:"): return int(line.split()[1]) / 1024
    except Exception: pass
    return 0.0

def pid_alive(pid):
    if not pid: return False
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes as w
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.restype = w.HANDLE; k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
            k.CloseHandle.argtypes = [w.HANDLE]; k.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
            h = k.OpenProcess(0x1000, False, int(pid))
            if not h: return False
            try:
                code = w.DWORD(); ok = k.GetExitCodeProcess(h, ctypes.byref(code))
                return bool(ok) and code.value == 259                   # STILL_ACTIVE
            finally: k.CloseHandle(h)
        os.kill(int(pid), 0)
        try:                                                           # zombie (dead but not reaped) = gone
            with open(f"/proc/{int(pid)}/stat") as f:
                if f.read().rsplit(")", 1)[1].split()[0] == "Z": return False
        except Exception: pass
        return True
    except (OSError, ProcessLookupError): return False
    except Exception: return False

def image_name(pid):
    try:
        if os.name == "nt":
            out = subprocess.run(["tasklist", "/FI", f"PID eq {int(pid)}", "/FO", "CSV", "/NH"], capture_output=True, text=True, timeout=10, creationflags=NOWIN).stdout
            return out.split(",")[0].strip('"').lower()
        return open(f"/proc/{int(pid)}/comm").read().strip().lower()
    except Exception: return ""

def find_listen_pid(port):
    """PID that listens on 127.0.0.1:port (to stop a llama-server that was started outside Missu, e.g. by start_missu.bat)."""
    port = int(port)
    try:
        if os.name == "nt":
            out = subprocess.run(["netstat", "-ano", "-p", "TCP"], capture_output=True, text=True, timeout=15, creationflags=NOWIN).stdout
            for line in out.splitlines():
                p = line.split()
                if len(p) >= 5 and p[3].upper() == "LISTENING" and p[1].rsplit(":", 1)[-1] == str(port): return int(p[4])
            return None
        inodes = set()
        for f in ("/proc/net/tcp", "/proc/net/tcp6"):
            try:
                for line in open(f).read().splitlines()[1:]:
                    c = line.split()
                    if c[3] == "0A" and int(c[1].rsplit(":", 1)[1], 16) == port: inodes.add(c[9])
            except OSError: pass
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    for fd in os.listdir(f"/proc/{d}/fd"):
                        if os.readlink(f"/proc/{d}/fd/{fd}") in {f"socket:[{i}]" for i in inodes}: return int(d)
                except OSError: pass
    except Exception: pass
    return None

def port_open(port, host="127.0.0.1"):
    with socket.socket() as s:
        s.settimeout(.4)
        return s.connect_ex((host, int(port))) == 0

def kill_pid(pid, grace=6.0, proc=None):
    """Polite terminate -> wait -> kill the whole process tree. Returns True when the process is really gone."""
    if not pid or not pid_alive(pid): return True
    try:
        if proc is not None: proc.terminate()
        elif os.name == "nt": subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=15, creationflags=NOWIN)
        else: os.kill(pid, signal.SIGTERM)
    except Exception: pass
    end = time.time() + grace
    while time.time() < end and pid_alive(pid):
        if proc is not None:
            try: proc.wait(0.2)
            except Exception: pass
        else: time.sleep(0.2)
    if pid_alive(pid):                                                  # still there -> hard kill (+children)
        try:
            if os.name == "nt": subprocess.run(["taskkill", "/PID", str(pid), "/T", "/F"], capture_output=True, timeout=15, creationflags=NOWIN)
            else: os.kill(pid, signal.SIGKILL)
        except Exception: pass
        end = time.time() + 4
        while time.time() < end and pid_alive(pid):
            if proc is not None:
                try: proc.wait(0.2)
                except Exception: pass
            else: time.sleep(0.2)
    return not pid_alive(pid)

def find_release_asset(api, patterns, fallback=None, exclude=("cudart",)):
    """First matching asset URL in the newest GitHub releases; pinned fallback if the API is unreachable."""
    names = []
    try:
        rels = json.load(urllib.request.urlopen(urllib.request.Request(api, headers=UA), timeout=30))
        for pat in patterns:
            for rel in rels:
                if rel.get("draft"): continue
                for a in rel.get("assets", []):
                    n = a["name"]; names.append(n)
                    if re.search(pat, n) and n.endswith((".zip", ".tar.gz")) and not any(x in n for x in exclude):
                        return a["browser_download_url"]
    except Exception as e:
        names.append(f"(API error: {e})")
    if fallback:
        try:
            urllib.request.urlopen(urllib.request.Request(fallback, headers={**UA, "Range": "bytes=0-0"}), timeout=30).close()
            return fallback
        except Exception: pass
    raise RuntimeError("Release nahi mila. Mile naam: " + (", ".join(sorted(set(names))[:6]) or "koi nahi") + " — internet/GitHub access check karo.")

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
        self.prefs = {"profile": "auto", "gpu": "off", "model": "q5_k_m", "ram_cap": 0, "idle_unload": -1}
        try: self.prefs.update(json.load(open(self.prefs_file)))
        except Exception:
            old = os.path.join(home, "model_choice.txt")      # migrate older installs
            if os.path.exists(old): self.prefs["model"] = open(old).read().strip()
        if self.prefs["model"] not in MODELS: self.prefs["model"] = "q5_k_m"
        self.status = {"stage": "idle", "pct": 0, "msg": "", "error": "", "running": False}
        self.proc, self.last_used, self.busy, self.tuned = None, time.time(), 0, {}
        self.used_gpu, self.gpu_failed, self._hw = False, False, None
        self.ext_pid = None                  # llama-server started outside Missu (e.g. start_missu.bat) that we adopted
        self.closing = False                 # app is closing: never (re)start the model
        self._unloading = False
        self._plock = threading.RLock()      # serialises start / unload so a late start can't survive a close
        self.last_unload = None              # report of the latest unload (shown in the UI as proof)
        self.kill_names = ("llama",)         # only ever stop an adopted external process whose image name contains one of these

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
        for k, allowed in (("ram_cap", RAM_CAPS), ("idle_unload", IDLE_CHOICES)):
            try:
                if int(d.get(k)) in allowed: self.prefs[k] = int(d[k])
            except (TypeError, ValueError): pass
        self.gpu_failed = False
        try: json.dump(self.prefs, open(self.prefs_file, "w"))
        except OSError: pass
    def idle_seconds(self):
        v = self.prefs.get("idle_unload", -1)
        return self.cfg.get("idle_unload_seconds", 0) if v == -1 else v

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
        if total < 2500: prof, model = "tiny", "q4_k_m"
        elif total < 3500: prof, model = "low", "q4_k_m"
        elif total < 12000: prof, model = "balanced", ("q5_k_m" if slow else "q35_2b")
        elif total < 24000: prof, model = "high", ("q5_k_m" if slow else "q35_4b")
        else: prof, model = "max", ("q35_2b" if slow else "q35_9b_q4")
        discrete = any(g["kind"] == "discrete" for g in gpus)
        self._hw = {"ram_total_mb": total, "ram_free_mb": avail, "cpu": cpu, "slow_cpu": slow, "gpus": gpus, "discrete_gpu": discrete,
                    "windows": win_info(), "rec": {"profile": prof, "model": model, "gpu": "auto" if discrete else "off"},
                    "fit": {k: dict(zip(("level", "need_mb"), model_fit(m, total))) for k, m in MODELS.items()}}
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
        cap = int(self.prefs.get("ram_cap") or 0)
        limit = min(avail * 0.5, cap) if cap else avail * 0.5       # keep half of free RAM for Windows + other apps (or the user's own cap)
        budget_mb = limit - model_mb - 250
        ctx = int(max(512, min(cap_ctx, budget_mb * 1024 / m["kv"])) // 256 * 256)
        batch = min(cap_batch, 512 if avail >= 3000 else 256 if avail >= 1800 else 128)
        threads = os.cpu_count() or 2
        if avail < 1200: threads = min(threads, 2)
        note = "ok"
        if model_mb + 250 > avail * 0.85: note = "⚠ Model free RAM ke liye bada hai — PC slow/hang ho sakta hai. Chhota model chuno."
        elif cap and model_mb + 250 > cap: note = "⚠ RAM limit model se chhoti hai — limit badhao ya chhota model chuno."
        elif avail < 1500: note = "RAM kam hai: chhota context, Q4_K_M model behtar rahega."
        t = {"profile": self.profile(), "model": self.model_key, "ram_total_mb": total, "ram_free_mb": avail, "ram_cap_mb": cap, "ctx": ctx, "batch": batch,
             "threads": threads, "gpu": False, "note": note}
        self.tuned = t
        self.cfg["history_chars"] = int(ctx * 1.15)
        self.cfg["max_reply_tokens"] = min(200, ctx // 4)
        return t

    # ---- llama-server process
    def llama_port(self): return int(self.cfg["llama_url"].rsplit(":", 1)[1])
    def llama_up(self):
        try:
            urllib.request.urlopen(self.cfg["llama_url"] + "/health", timeout=2); return True
        except Exception: return False
    def llama_pid(self):
        if self.proc and self.proc.poll() is None: return self.proc.pid
        return self.ext_pid if self.ext_pid and pid_alive(self.ext_pid) else None
    def llama_state(self):
        """unloaded | loading | ready | unloading"""
        if self._unloading: return "unloading"
        if self.llama_up(): return "ready"
        return "loading" if self.llama_pid() else "unloaded"
    def llama_cmd(self, exe, t, port, gpu):
        """Command line for llama-server (separate method so tests can swap in a stub)."""
        args = [exe, "-m", self.model_path, "-c", str(t["ctx"]), "-t", str(t["threads"]), "-b", str(t["batch"]), "-ub", str(t["batch"]), "-np", "1"]
        if MODELS[self.model_key].get("think_off"): args += ["--jinja"]
        if gpu: args += ["-ngl", "99"]
        return args + ["--host", "127.0.0.1", "--port", str(port)]
    def start_llama(self):
        with self._plock:
            if self.closing or not self.installed() or (self.proc and self.proc.poll() is None): return
            if self.llama_up():                                   # someone else already runs it -> adopt, so close can unload it too
                if not self.ext_pid: self.ext_pid = find_listen_pid(self.llama_port())
                return
            if self.proc and self.used_gpu: self.gpu_failed = True       # GPU run died -> fall back to CPU
            total, _ = ram_mb()
            if os.path.isfile(self.model_path) and os.path.getsize(self.model_path) > total * 1048576 * 0.85:
                self._set(error="Model RAM se bhi bada hai — chhota model chuno (Hardware page)."); return
            t = self.tune() if self.cfg.get("auto_tune", True) else {"ctx": self.cfg["ctx_size"], "threads": self.cfg["threads"], "batch": 512}
            if not self.cfg.get("auto_tune", True): self.tuned = dict(t)
            gexe = self.gpu_exe() if (self.want_gpu() and not self.gpu_failed) else None
            exe = gexe or self.server_exe()
            self.used_gpu = bool(gexe); self.tuned["gpu"] = self.used_gpu
            self.proc = subprocess.Popen(self.llama_cmd(exe, t, self.llama_port(), bool(gexe)), cwd=os.path.dirname(exe), creationflags=NOWIN,
                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            _bind_to_job(self.proc)
    def ensure_running(self, timeout=120):
        if self.llama_up(): return True
        self.start_llama()
        end = time.time() + timeout
        while time.time() < end:
            if self.closing: return False
            if self.llama_up(): return True
            if self.proc and self.proc.poll() is not None:
                if self.used_gpu and not self.gpu_failed: self.start_llama(); continue
                return False
            time.sleep(0.5)
        return False
    def restart_llama(self):
        def go():
            self.unload("restart"); self.start_llama()
        threading.Thread(target=go, daemon=True).start()
    def touch(self, busy=None):
        self.last_used = time.time()
        if busy is not None: self.busy = max(0, self.busy + (1 if busy else -1))
    def idle_watch(self):
        while True:
            time.sleep(15)
            limit = self.idle_seconds()
            if limit and self.llama_pid() and not self._unloading and not self.busy and time.time() - self.last_used > limit:
                self.unload("idle")

    # ---- unload: model leaves RAM, and we VERIFY it
    def unload(self, reason="manual"):
        """Stop llama-server, wait until the process and its port are gone, then watch free RAM rise. Returns a proof report."""
        with self._plock:
            self._unloading = True
            t0 = time.time()
            total, free0 = ram_mb()
            pid = self.llama_pid(); own = self.proc if (self.proc and self.proc.poll() is None) else None
            rss0 = proc_rss_mb(pid) if pid else 0.0
            rep = {"reason": reason, "stage": "stopping", "was_running": bool(pid), "pid": pid, "external": bool(pid and not own),
                   "rss_before_mb": round(rss0), "free_before_mb": free0, "ram_total_mb": total, "done": False}
            self.last_unload = rep
            try:
                if pid:
                    if not own and image_name(pid) and not any(n in image_name(pid) for n in self.kill_names):
                        rep["error"] = f"PID {pid} llama-server nahi hai ({image_name(pid)}) — nahi roka."
                    else:
                        kill_pid(pid, proc=own)
                rep["stage"] = "verifying"
                end = time.time() + 5
                while time.time() < end and (pid_alive(pid) or port_open(self.llama_port())): time.sleep(0.2)
                rep["process_gone"] = not pid_alive(pid) if pid else True
                rep["port_closed"] = not port_open(self.llama_port())
                rep["stage"] = "freeing"
                total, free1 = ram_mb()
                end = time.time() + (5 if rss0 > 50 else 0.3)           # OS may need a moment to hand the pages back
                while rss0 > 50 and free1 - free0 < rss0 * 0.6 and time.time() < end:
                    time.sleep(0.25); total, free1 = ram_mb()
                rep.update(free_after_mb=free1, freed_mb=max(0, free1 - free0), rss_after_mb=round(proc_rss_mb(pid)) if pid and pid_alive(pid) else 0)
            finally:
                self.proc, self.ext_pid, self.used_gpu = None, None, False
                self._unloading = False
                rep.update(stage="done", done=True, ms=int((time.time() - t0) * 1000), ts=time.time())
            return rep

    def stop_llama(self): return self.unload("stop")            # backwards compatible name

    def mem_report(self):
        total, avail = ram_mb(); pid = self.llama_pid()
        own = bool(self.proc and self.proc.poll() is None)
        return {"ram_total_mb": total, "ram_avail_mb": avail, "ram_used_mb": max(0, total - avail),
                "llama": {"state": self.llama_state(), "pid": pid, "rss_mb": round(proc_rss_mb(pid)) if pid else 0, "model": self.model_key,
                          "label": MODELS[self.model_key]["label"].split(" — ")[0], "external": bool(pid and not own)},
                "app_rss_mb": round(proc_rss_mb(os.getpid())), "last_unload": self.last_unload, "closing": self.closing}

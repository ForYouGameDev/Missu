"""Missu voice (stdlib only): female anime-inspired TTS (Piper) + offline speech recognition (whisper.cpp).

RAM policy for an 8 GB PC:
  * Piper runs one short process per sentence -> uses RAM only while speaking (0 MB at rest).
  * whisper-server is started on first use and unloaded after `stt_idle` seconds / when Missu closes.
"""
import io, json, os, re, subprocess, threading, time, urllib.request, urllib.error, uuid, wave, zipfile, tempfile, shutil
import components as C

PIPER_API = "https://api.github.com/repos/rhasspy/piper/releases?per_page=8"
PIPER_PAT = [r"piper_windows_amd64"]
PIPER_FALLBACK = "https://github.com/rhasspy/piper/releases/download/2023.11.14-2/piper_windows_amd64.zip"
WHISPER_API = "https://api.github.com/repos/ggml-org/whisper.cpp/releases?per_page=8"
WHISPER_PAT = [r"^whisper-bin-x64\.zip$", r"whisper-bin-x64", r"bin-x64"]
PV = "https://huggingface.co/rhasspy/piper-voices/resolve/main/{path}/{name}"

VOICES = {   # female voices (Piper, MIT; each voice keeps its dataset licence — see MODEL_CARD in rhasspy/piper-voices)
    "hi_priyamvada": dict(label="Hindi · Priyamvada (female)", lang="hi", path="hi/hi_IN/priyamvada/medium", name="hi_IN-priyamvada-medium", mb=64),
    "en_amy":        dict(label="English · Amy (female)", lang="en", path="en/en_US/amy/medium", name="en_US-amy-medium", mb=64),
}
# Anime-inspired = a little higher/brighter pitch with lively intonation, never squeaky. pitch lifts the voice (+x%),
# length is the base speaking speed (higher = slower), noise/noisew = how lively/varied the prosody is.
PRESETS = {
    "anime":    dict(label="Anime · cute & lively (default)", pitch=1.13, length=1.00, noise=0.85, noisew=0.95),
    "soft":     dict(label="Soft · calm anime sister", pitch=1.08, length=1.08, noise=0.70, noisew=0.80),
    "energetic": dict(label="Energetic · excited anime", pitch=1.18, length=0.92, noise=0.95, noisew=1.00),
    "natural":  dict(label="Natural · no pitch change", pitch=1.00, length=1.00, noise=0.667, noisew=0.80),
}
STT_MODELS = {   # whisper.cpp ggml models (multilingual -> Hindi works). q5 = smaller RAM/disk.
    "tiny_q5": dict(label="Tiny q5 · 31 MB — sabse halka, Hindi basic", file="ggml-tiny-q5_1.bin", mb=31, min=25_000_000),
    "base_q5": dict(label="Base q5 · 57 MB — balanced (default, 8 GB PC)", file="ggml-base-q5_1.bin", mb=57, min=45_000_000),
    "small_q5": dict(label="Small q5 · 181 MB — behtar Hindi, slow CPU par dheema", file="ggml-small-q5_1.bin", mb=181, min=150_000_000),
    "base":    dict(label="Base · 142 MB — full precision", file="ggml-base.bin", mb=142, min=120_000_000),
    "small":   dict(label="Small · 466 MB — best Hindi, 8 GB par bhari", file="ggml-small.bin", mb=466, min=400_000_000),
}
STT_URL = "https://huggingface.co/ggerganov/whisper.cpp/resolve/main/{file}"
DEV = re.compile(r"[\u0900-\u097F]")
NOISE = re.compile(r"[\[\(][^\]\)]{0,30}[\]\)]|\*[^*]{0,30}\*")          # [BLANK_AUDIO] (music) *noise*


def retime(wav_bytes, pitch):
    """Lift pitch with stdlib only: same samples, higher playback rate (speed also rises by `pitch`; synth() slows Piper to compensate)."""
    if abs(pitch - 1.0) < 0.005: return wav_bytes
    with wave.open(io.BytesIO(wav_bytes)) as r:
        p, frames = r.getparams(), r.readframes(r.getnframes())
    out = io.BytesIO()
    with wave.open(out, "wb") as w:
        w.setnchannels(p.nchannels); w.setsampwidth(p.sampwidth); w.setframerate(int(p.framerate * pitch)); w.writeframes(frames)
    return out.getvalue()


def emotion_for(text):
    """Very light, bounded affect from punctuation (a style hint, not a claim of feelings)."""
    t = text.strip()
    if t.endswith("?") or t.endswith("？"): return dict(pitch=1.04, length=1.0)         # curious: brighter question contour
    if "!" in t[-3:]: return dict(pitch=1.05, length=0.94)                              # happy/excited: livelier
    if t.endswith("…") or t.endswith("..."): return dict(pitch=0.98, length=1.08)        # soft/hesitant: slower
    return dict(pitch=1.0, length=1.0)


class Voice:
    def __init__(self, home, cfg):
        self.home, self.cfg = home, cfg
        self.piper_dir, self.voice_dir = os.path.join(home, "piper"), os.path.join(home, "voices")
        self.whisper_dir, self.stt_model_dir = os.path.join(home, "whisper"), os.path.join(home, "stt_models")
        self.prefs_file = os.path.join(home, "voice.json")
        self.prefs = {"stt_model": "base_q5", "stt_idle": 60}
        try: self.prefs.update(json.load(open(self.prefs_file)))
        except Exception: pass
        if self.prefs["stt_model"] not in STT_MODELS: self.prefs["stt_model"] = "base_q5"
        self.status = {"stage": "idle", "pct": 0, "msg": "", "error": "", "running": False}
        self.stt_proc, self.stt_last, self.stt_busy, self.stt_failed, self.closing = None, 0.0, 0, False, False
        self.tts_lock, self.stt_lock = threading.Lock(), threading.RLock()
        self.stt_port = int(cfg.get("stt_port", 8082))
        threading.Thread(target=self._idle_watch, daemon=True).start()

    # ---- files
    def _exe(self, d, names):
        for root, _, files in os.walk(d):
            for n in names:
                if n in files: return os.path.join(root, n)
        return None
    def piper_exe(self): return self._exe(self.piper_dir, ("piper.exe", "piper"))
    def whisper_exe(self): return self._exe(self.whisper_dir, ("whisper-server.exe", "whisper-server"))
    def voice_paths(self, key):
        v = VOICES[key]; return os.path.join(self.voice_dir, v["name"] + ".onnx"), os.path.join(self.voice_dir, v["name"] + ".onnx.json")
    def voice_ok(self, key):
        o, j = self.voice_paths(key); return os.path.isfile(o) and os.path.getsize(o) > 20_000_000 and os.path.isfile(j)
    def stt_model_path(self, key=None): return os.path.join(self.stt_model_dir, STT_MODELS[key or self.prefs["stt_model"]]["file"])
    def stt_model_ok(self, key=None):
        k = key or self.prefs["stt_model"]; p = self.stt_model_path(k); return os.path.isfile(p) and os.path.getsize(p) >= STT_MODELS[k]["min"]
    def tts_ready(self): return bool(self.piper_exe()) and any(self.voice_ok(k) for k in VOICES)
    def stt_ready(self): return bool(self.whisper_exe()) and self.stt_model_ok() and not self.stt_failed

    def info(self):
        return {"tts_ready": self.tts_ready(), "stt_ready": self.stt_ready(), "piper": bool(self.piper_exe()), "whisper": bool(self.whisper_exe()),
                "stt_failed": self.stt_failed, "stt_state": self.stt_state(), "prefs": self.prefs, "status": self.status,
                "voices": {k: dict(label=v["label"], lang=v["lang"], mb=v["mb"], installed=self.voice_ok(k)) for k, v in VOICES.items()},
                "presets": {k: v["label"] for k, v in PRESETS.items()},
                "stt_models": {k: dict(label=v["label"], mb=v["mb"], installed=self.stt_model_ok(k)) for k, v in STT_MODELS.items()}}
    def set_prefs(self, d):
        if d.get("stt_model") in STT_MODELS and d["stt_model"] != self.prefs["stt_model"]:
            self.prefs["stt_model"] = d["stt_model"]; self.stt_failed = False; self.stop_stt("model_change")
        try:
            if int(d.get("stt_idle", -1)) in (15, 30, 60, 180, 600): self.prefs["stt_idle"] = int(d["stt_idle"])
        except (TypeError, ValueError): pass
        try: json.dump(self.prefs, open(self.prefs_file, "w"))
        except OSError: pass

    # ---- installer (runs in a thread, resumable downloads)
    def _set(self, **k): self.status.update({a: b for a, b in k.items() if b is not None})
    def start_setup(self, want_tts=True, want_stt=True, voices=None, stt_model=None):
        if self.status["running"]: return False
        if stt_model in STT_MODELS: self.set_prefs({"stt_model": stt_model})
        voices = [v for v in (voices or ["hi_priyamvada", "en_amy"]) if v in VOICES]
        self.status.update(running=True, error="", stage="start", pct=0, msg="Shuru…")
        threading.Thread(target=self._setup, args=(want_tts, want_stt, voices), daemon=True).start()
        return True
    def _unpack(self, api, pats, fallback, dest, stage, label, exe_names):
        if self._exe(dest, exe_names): return
        os.makedirs(dest, exist_ok=True)
        self._set(stage=stage, pct=0, msg=f"{label} dhoondh rahi hoon…")
        z = os.path.join(self.home, stage + ".pkg")
        C.download(C.find_release_asset(api, pats, fallback), z, lambda d, t: self._set(stage=stage, pct=int(d * 100 / t) if t else 0, msg=f"{label} download {d >> 20} MB"))
        self._set(msg=f"{label} unpack ho raha hai…")
        with zipfile.ZipFile(z) as zf: zf.extractall(dest)
        os.remove(z)
        if not self._exe(dest, exe_names): raise RuntimeError(f"{label}: package me exe nahi mila.")
    def _setup(self, want_tts, want_stt, voices):
        try:
            if shutil.disk_usage(self.home).free < 600_000_000: raise RuntimeError("Disk me jagah kam hai (~600 MB free chahiye).")
            if want_tts:
                self._unpack(PIPER_API, PIPER_PAT, PIPER_FALLBACK, self.piper_dir, "piper", "Piper voice engine", ("piper.exe", "piper"))
                os.makedirs(self.voice_dir, exist_ok=True)
                for k in voices:
                    v = VOICES[k]
                    for suffix in (".onnx", ".onnx.json"):
                        dest = os.path.join(self.voice_dir, v["name"] + suffix)
                        if os.path.isfile(dest) and (suffix.endswith("json") or os.path.getsize(dest) > 20_000_000): continue
                        C.download(PV.format(path=v["path"], name=v["name"] + suffix), dest, lambda d, t, k=k: self._set(stage="voice", pct=int(d * 100 / t) if t else 0, msg=f"Voice {VOICES[k]['label']} {d >> 20} MB"))
            if want_stt:
                self._unpack(WHISPER_API, WHISPER_PAT, None, self.whisper_dir, "whisper", "Speech engine (whisper.cpp)", ("whisper-server.exe", "whisper-server"))
                if not self.stt_model_ok():
                    os.makedirs(self.stt_model_dir, exist_ok=True); k = self.prefs["stt_model"]
                    C.download(STT_URL.format(file=STT_MODELS[k]["file"]), self.stt_model_path(k), lambda d, t: self._set(stage="stt", pct=int(d * 100 / t) if t else 0, msg=f"Speech model {d >> 20} / {t >> 20} MB"))
                    if not self.stt_model_ok(): raise RuntimeError("Speech model file adhoori hai, dobara try karo.")
                self.stt_failed = False
            self._set(stage="done", pct=100, msg="Voice ready ✔")
        except Exception as e:
            self._set(error=str(e))
        finally:
            self.status["running"] = False

    # ---- TTS (one sentence per call; process exits right after -> no resident RAM)
    def synth(self, text, lang="hi", preset="anime", rate=1.0):
        text = re.sub(r"\s+", " ", text or "").strip()[:500]
        if not text: raise ValueError("empty text")
        exe = self.piper_exe()
        if not exe: raise RuntimeError("Piper install nahi hai")
        key = next((k for k, v in VOICES.items() if v["lang"] == lang and self.voice_ok(k)), None) or next((k for k in VOICES if self.voice_ok(k)), None)
        if not key: raise RuntimeError("Koi voice install nahi hai")
        pr = PRESETS.get(preset, PRESETS["anime"]); em = emotion_for(text)
        pitch = min(1.3, max(0.9, pr["pitch"] * em["pitch"])); rate = min(1.5, max(0.6, float(rate or 1.0)))
        length = pr["length"] * em["length"] * pitch / rate          # pitch-lift speeds speech up by `pitch` -> slow Piper down by the same factor
        onnx, cfgp = self.voice_paths(key)
        tmp = os.path.join(tempfile.gettempdir(), f"missu_{uuid.uuid4().hex}.wav")
        cmd = [exe, "--model", onnx, "--config", cfgp, "--output_file", tmp, "--length_scale", f"{length:.3f}",
               "--noise_scale", f"{pr['noise']:.3f}", "--noise_w", f"{pr['noisew']:.3f}", "--sentence_silence", "0.12"]
        try:
            with self.tts_lock:                                      # one synth at a time (8 GB RAM)
                r = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True, timeout=90, cwd=os.path.dirname(exe), creationflags=C.NOWIN)
            if r.returncode != 0 or not os.path.isfile(tmp): raise RuntimeError("Piper fail: " + r.stderr.decode("utf-8", "ignore")[-200:])
            return retime(open(tmp, "rb").read(), pitch)
        finally:
            try: os.remove(tmp)
            except OSError: pass

    # ---- STT (whisper-server, loaded on demand, unloaded when idle / on close)
    def stt_pid(self): return self.stt_proc.pid if self.stt_proc and self.stt_proc.poll() is None else None
    def stt_up(self):
        try: urllib.request.urlopen(f"http://127.0.0.1:{self.stt_port}/", timeout=1.5); return True
        except urllib.error.HTTPError: return True                   # any HTTP answer = server alive
        except Exception: return False
    def stt_state(self):
        if self.stt_up(): return "ready"
        return "loading" if self.stt_pid() else "unloaded"
    def start_stt(self, timeout=60):
        with self.stt_lock:
            if self.closing or self.stt_failed or not self.stt_ready_files(): return False
            if not self.stt_pid():
                exe = self.whisper_exe()
                threads = max(1, min(4, os.cpu_count() or 2))
                self.stt_proc = subprocess.Popen([exe, "-m", self.stt_model_path(), "--host", "127.0.0.1", "--port", str(self.stt_port), "-t", str(threads), "-nt"],
                                                 cwd=os.path.dirname(exe), creationflags=C.NOWIN, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                C._bind_to_job(self.stt_proc)
        end = time.time() + timeout
        while time.time() < end:
            if self.stt_up(): return True
            if self.stt_proc and self.stt_proc.poll() is not None:
                self.stt_failed = True; return False                  # crashed at start (e.g. CPU without needed instructions) -> browser STT fallback
            time.sleep(0.4)
        return False
    def stt_ready_files(self): return bool(self.whisper_exe()) and self.stt_model_ok()
    def transcribe(self, wav_bytes, lang="hi"):
        if not self.start_stt(): raise RuntimeError("STT engine start nahi hui")
        self.stt_busy += 1; self.stt_last = time.time()
        try:
            b = uuid.uuid4().hex
            parts = [("temperature", "0.0"), ("response_format", "json"), ("language", lang if lang in ("hi", "en", "auto") else "auto")]
            body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in parts)
            body += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() + wav_bytes + f"\r\n--{b}--\r\n".encode()
            req = urllib.request.Request(f"http://127.0.0.1:{self.stt_port}/inference", body, {"Content-Type": f"multipart/form-data; boundary={b}"})
            with urllib.request.urlopen(req, timeout=120) as r:
                j = json.loads(r.read().decode("utf-8", "ignore"))
            text = NOISE.sub(" ", j.get("text", "")).strip()
            return re.sub(r"\s+", " ", text)
        finally:
            self.stt_busy -= 1; self.stt_last = time.time()
    def stop_stt(self, reason="manual"):
        with self.stt_lock:
            pid, p = self.stt_pid(), self.stt_proc
            rss = C.proc_rss_mb(pid) if pid else 0
            ok = C.kill_pid(pid, proc=p) if pid else True
            self.stt_proc = None
            return {"stopped": bool(pid), "gone": ok, "rss_before_mb": round(rss), "reason": reason}
    def _idle_watch(self):
        while True:
            time.sleep(5)
            if self.stt_pid() and not self.stt_busy and time.time() - self.stt_last > self.prefs.get("stt_idle", 60): self.stop_stt("idle")
    def shutdown(self):
        self.closing = True
        return self.stop_stt("close")
    def mem_report(self):
        pid = self.stt_pid()
        return {"state": self.stt_state(), "pid": pid, "rss_mb": round(C.proc_rss_mb(pid)) if pid else 0, "model": self.prefs["stt_model"]}

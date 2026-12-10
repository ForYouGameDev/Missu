"""Voice engine tests with fake Piper / whisper (no downloads). Piper test is skipped on Windows (needs a real .exe)."""
import sys, os, io, json, wave, tempfile, threading, unittest, stat
from http.server import BaseHTTPRequestHandler, HTTPServer
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import voice as v
CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config.json")))

def make_wav(rate=22050, secs=0.5):
    b = io.BytesIO()
    with wave.open(b, "wb") as w:
        w.setnchannels(1); w.setsampwidth(2); w.setframerate(rate); w.writeframes(b"\x00\x01" * int(rate * secs))
    return b.getvalue()

class T(unittest.TestCase):
    def mk(self, **cfg):
        return v.Voice(tempfile.mkdtemp(), dict(CFG, **cfg))
    def test_retime_raises_pitch_keeps_samples(self):
        src = make_wav(22050); out = v.retime(src, 1.13)
        with wave.open(io.BytesIO(out)) as r: self.assertEqual(r.getframerate(), int(22050 * 1.13)); n = r.getnframes()
        with wave.open(io.BytesIO(src)) as r: self.assertEqual(n, r.getnframes())
        self.assertEqual(v.retime(src, 1.0), src)
    def test_presets_are_bounded_and_anime_is_higher_than_natural(self):
        self.assertGreater(v.PRESETS["anime"]["pitch"], v.PRESETS["natural"]["pitch"])
        for p in v.PRESETS.values(): self.assertTrue(1.0 <= p["pitch"] <= 1.25 and 0.85 <= p["length"] <= 1.15)
    def test_emotion_is_light(self):
        self.assertGreater(v.emotion_for("Kya haal hai?")["pitch"], 1.0); self.assertLess(v.emotion_for("Wah!")["length"], 1.0); self.assertEqual(v.emotion_for("Theek hai.")["pitch"], 1.0)
    def test_not_ready_without_files(self):
        x = self.mk(); self.assertFalse(x.tts_ready()); self.assertFalse(x.stt_ready())
        with self.assertRaises(RuntimeError): x.synth("namaste")
        i = x.info(); self.assertIn("hi_priyamvada", i["voices"]); self.assertFalse(i["voices"]["hi_priyamvada"]["installed"])
    def test_prefs_validated(self):
        x = self.mk(); x.set_prefs({"stt_model": "nope", "stt_idle": 7}); self.assertEqual((x.prefs["stt_model"], x.prefs["stt_idle"]), ("base_q5", 60))
        x.set_prefs({"stt_model": "small_q5", "stt_idle": 30}); self.assertEqual((x.prefs["stt_model"], x.prefs["stt_idle"]), ("small_q5", 30))
        self.assertEqual(v.Voice(x.home, dict(CFG)).prefs["stt_model"], "small_q5")
    @unittest.skipIf(os.name == "nt", "needs POSIX shebang script")
    def test_synth_uses_female_hindi_voice_and_compensates_speed(self):
        x = self.mk(); os.makedirs(x.piper_dir); os.makedirs(x.voice_dir)
        exe = os.path.join(x.piper_dir, "piper"); log = os.path.join(x.home, "args.json")
        open(exe, "w").write(f"#!{sys.executable}\nimport sys,json,io,wave\na=sys.argv[1:]\njson.dump(a,open({log!r},'w'))\nout=a[a.index('--output_file')+1]\nw=wave.open(out,'wb');w.setnchannels(1);w.setsampwidth(2);w.setframerate(22050);w.writeframes(b'\\x00\\x01'*4000);w.close()\n")
        os.chmod(exe, os.stat(exe).st_mode | stat.S_IEXEC)
        for k in v.VOICES:
            o, j = x.voice_paths(k); open(o, "wb").write(b"0" * 20_000_100); open(j, "w").write("{}")
        wav = x.synth("Namaste!", "hi", "anime", 1.0)
        a = json.load(open(log)); self.assertIn("hi_IN-priyamvada-medium.onnx", a[a.index("--model") + 1])
        pitch = v.PRESETS["anime"]["pitch"] * v.emotion_for("Namaste!")["pitch"]
        self.assertAlmostEqual(float(a[a.index("--length_scale") + 1]), v.PRESETS["anime"]["length"] * 0.94 * pitch, places=2)
        with wave.open(io.BytesIO(wav)) as r: self.assertEqual(r.getframerate(), int(22050 * pitch))
        x.synth("Hello there", "en", "natural", 1.0); a = json.load(open(log)); self.assertIn("en_US-amy-medium.onnx", a[a.index("--model") + 1])
    def test_transcribe_posts_wav_and_cleans_noise(self):
        seen = {}
        class H(BaseHTTPRequestHandler):
            def log_message(self, *a): pass
            def do_POST(self):
                seen["body"] = self.rfile.read(int(self.headers["Content-Length"])); out = json.dumps({"text": " [BLANK_AUDIO] नमस्ते  Missu (music) "}).encode()
                self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        srv = HTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
        x = self.mk(stt_port=srv.server_address[1]); x.start_stt = lambda timeout=60: True
        text = x.transcribe(make_wav(16000), "hi"); srv.shutdown()
        self.assertEqual(text, "नमस्ते Missu"); self.assertIn(b'name="language"\r\n\r\nhi', seen["body"]); self.assertIn(b"RIFF", seen["body"])
    def test_stop_stt_when_not_running(self):
        r = self.mk().stop_stt("t"); self.assertFalse(r["stopped"]); self.assertTrue(r["gone"])
unittest.main(verbosity=1)

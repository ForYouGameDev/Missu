"""Proof tests: when Missu closes / unloads, the model process really exits, its port closes and its RAM is released.
Uses tests/fake_llama.py (holds real RAM like a loaded model). Runs on Windows and Linux."""
import sys, os, json, socket, subprocess, tempfile, time, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import components as c
CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config.json")))
FAKE = os.path.join(os.path.dirname(__file__), "fake_llama.py")
MB = 150

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0)); return s.getsockname()[1]

class T(unittest.TestCase):
    def mk(self):
        self.port = free_port()
        cfg = dict(CFG, llama_url=f"http://127.0.0.1:{self.port}", auto_tune=True)
        s = c.Setup(tempfile.mkdtemp(), cfg)
        s.kill_names = ("llama", "python")                      # the stub is a python process
        s.installed = lambda: True
        s.server_exe = lambda: sys.executable
        s.llama_cmd = lambda exe, t, port, gpu: [sys.executable, FAKE, str(port), str(MB)]
        return s
    def tearDown(self):
        for p in getattr(self, "extra", []):
            try: p.kill(); p.wait(5)
            except Exception: pass

    def test_unload_proves_memory_is_released(self):
        s = self.mk(); s.start_llama()
        self.assertTrue(s.ensure_running(40)); self.assertEqual(s.llama_state(), "ready")
        pid = s.llama_pid(); self.assertTrue(pid and c.pid_alive(pid))
        rss = c.proc_rss_mb(pid); self.assertGreater(rss, MB * 0.8)
        mem = s.mem_report(); self.assertEqual(mem["llama"]["state"], "ready"); self.assertGreater(mem["llama"]["rss_mb"], MB * 0.8)
        rep = s.unload("test")
        self.assertTrue(rep["done"]); self.assertTrue(rep["was_running"])
        self.assertTrue(rep["process_gone"]); self.assertTrue(rep["port_closed"])
        self.assertFalse(c.pid_alive(pid)); self.assertFalse(c.port_open(self.port))
        self.assertEqual(s.llama_state(), "unloaded"); self.assertIsNone(s.llama_pid())
        self.assertGreater(rep["rss_before_mb"], MB * 0.8); self.assertEqual(rep["rss_after_mb"], 0)
        self.assertEqual(s.mem_report()["llama"]["rss_mb"], 0)

    def test_unload_when_nothing_loaded_is_harmless(self):
        s = self.mk(); rep = s.unload("test")
        self.assertTrue(rep["done"]); self.assertFalse(rep["was_running"]); self.assertTrue(rep["port_closed"])

    def test_external_llama_is_adopted_and_unloaded(self):          # e.g. started by start_missu.bat
        s = self.mk()
        p = subprocess.Popen([sys.executable, FAKE, str(self.port), str(MB)]); self.extra = [p]
        end = time.time() + 30
        while time.time() < end and not s.llama_up(): time.sleep(0.2)
        self.assertTrue(s.llama_up()); s.start_llama()
        self.assertEqual(s.ext_pid, p.pid); self.assertTrue(s.mem_report()["llama"]["external"])
        rep = s.unload("test"); p.wait(10)
        self.assertTrue(rep["process_gone"]); self.assertFalse(c.port_open(self.port)); self.assertIsNotNone(p.poll())

    def test_closing_blocks_late_start(self):
        s = self.mk(); s.closing = True; s.start_llama()
        self.assertIsNone(s.llama_pid()); self.assertFalse(s.ensure_running(2))

    def test_unload_then_reload_works(self):
        s = self.mk(); s.start_llama(); self.assertTrue(s.ensure_running(40))
        s.unload("idle"); self.assertEqual(s.llama_state(), "unloaded")
        self.assertTrue(s.ensure_running(40)); self.assertEqual(s.llama_state(), "ready"); s.unload("test")

    def test_kill_pid_stops_stubborn_process(self):
        p = subprocess.Popen([sys.executable, "-c", "import signal,time\ntry: signal.signal(signal.SIGTERM, signal.SIG_IGN)\nexcept Exception: pass\ntime.sleep(60)"])
        self.extra = [p]; time.sleep(0.5)
        self.assertTrue(c.kill_pid(p.pid, grace=1.0, proc=p)); self.assertFalse(c.pid_alive(p.pid))

unittest.main(verbosity=1)

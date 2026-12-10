import sys, os, tempfile, json, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
import components as c
CFG = json.load(open(os.path.join(os.path.dirname(__file__), "..", "config.json")))

class T(unittest.TestCase):
    def mk(self, total, avail):
        c.ram_mb = lambda: (total, avail)
        return c.Setup(tempfile.mkdtemp(), dict(CFG))
    def test_profiles_cap_context(self):
        s = self.mk(16384, 12000)
        s.set_prefs({"profile": "low"}); self.assertEqual(s.tune()["ctx"], 1024)
        s.set_prefs({"profile": "high"}); self.assertEqual(s.tune()["ctx"], 8192)
    def test_low_free_ram_shrinks_context(self):
        s = self.mk(8192, 800); self.assertEqual(s.tune()["ctx"], 512)
    def test_big_model_uses_more_kv(self):
        s = self.mk(16384, 3000); s.set_prefs({"profile": "high", "model": "1.5b_q4"})
        self.assertLess(s.tune()["ctx"], 8192)
    def test_recommendation(self):
        self.assertEqual(self.mk(2048, 1500).detect()["rec"]["model"], "q4_k_m")
        self.assertEqual(self.mk(8192, 5000).detect()["rec"]["profile"], "balanced")
        h = self.mk(16384, 12000).detect(); self.assertEqual(h["rec"]["profile"], "high")
    def test_prefs_validated_and_persist(self):
        s = self.mk(8192, 5000); s.set_prefs({"gpu": "bogus", "model": "nope", "profile": "high"})
        self.assertEqual((s.prefs["gpu"], s.prefs["model"], s.prefs["profile"]), ("off", "q5_k_m", "high"))
        s2 = c.Setup(s.home, dict(CFG)); self.assertEqual(s2.prefs["profile"], "high")
    def test_missing_and_gpu(self):
        s = self.mk(8192, 5000); self.assertEqual(s.missing(), ["engine", "model"])
        s._hw = {"discrete_gpu": True, "gpus": [], "rec": {"profile": "balanced"}}; s.set_prefs({"gpu": "auto"})
        self.assertIn("gpu_engine", s.missing())
    def test_gpu_classify(self):
        self.assertEqual(c.classify_gpu("NVIDIA GeForce GTX 1650")["kind"], "discrete")
        self.assertEqual(c.classify_gpu("Intel(R) HD Graphics")["kind"], "integrated")
unittest.main(verbosity=1)

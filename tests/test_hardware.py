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
    def test_catalogue_is_complete(self):
        for k, m in c.MODELS.items():
            for f in ("label", "repo", "file", "mb", "min", "kv", "params"): self.assertIn(f, m, k)
            self.assertTrue(m["file"].endswith(".gguf")); self.assertLess(m["min"], m["mb"] * 2**20)
        self.assertTrue({"q35_0_8b", "q35_2b", "q35_4b", "q35_9b_iq3", "q35_9b_q4", "3b_q4"} <= set(c.MODELS))
        s = self.mk(8192, 5000); s.set_prefs({"model": "q35_9b_q4"}); self.assertIn("Qwen_Qwen3.5-9B-Q4_K_M.gguf", s.model_url); self.assertTrue(c.MODELS["q35_9b_q4"]["think_off"])
    def test_fit_levels_for_8gb_pc(self):
        fit = self.mk(8192, 5000).detect()["fit"]
        for k in ("q4_k_m", "q5_k_m", "q35_0_8b", "1.5b_q4", "q35_2b", "3b_q4", "q35_4b"): self.assertEqual(fit[k]["level"], "ok", k)
        self.assertEqual(fit["q35_9b_iq3"]["level"], "tight"); self.assertEqual(fit["q35_9b_q4"]["level"], "no")
        self.assertEqual(self.mk(16384, 12000).detect()["fit"]["q35_9b_q4"]["level"], "ok")
    def test_ram_cap_limits_context(self):
        s = self.mk(16384, 12000); s.set_prefs({"profile": "high", "ram_cap": 0, "model": "q35_2b"}); free = s.tune()["ctx"]
        s.set_prefs({"ram_cap": 1536}); capped = s.tune()
        self.assertLess(capped["ctx"], free); self.assertEqual(capped["ram_cap_mb"], 1536)
        s.set_prefs({"ram_cap": 999}); self.assertEqual(s.prefs["ram_cap"], 1536)      # invalid value ignored
    def test_new_profiles_and_idle(self):
        s = self.mk(2048, 1500); self.assertEqual(s.detect()["rec"]["profile"], "tiny"); s.set_prefs({"profile": "tiny"}); self.assertEqual(s.tune()["ctx"], 512)
        s = self.mk(32768, 28000); s.set_prefs({"profile": "max"}); self.assertEqual(s.tune()["ctx"], 16384)
        s.set_prefs({"idle_unload": 300}); self.assertEqual(s.idle_seconds(), 300); s.set_prefs({"idle_unload": -1}); self.assertEqual(s.idle_seconds(), 0)
    def test_big_model_warns_when_ram_is_short(self):
        s = self.mk(8192, 2500); s.set_prefs({"model": "q35_9b_iq3"}); self.assertIn("⚠", s.tune()["note"])
unittest.main(verbosity=1)

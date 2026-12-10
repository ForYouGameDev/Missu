import sys, os, tempfile, datetime as dt, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "server"))
from db import Store
import persona

class T(unittest.TestCase):
    def setUp(self):
        self.s = Store(os.path.join(tempfile.mkdtemp(), "t.db"))
        self.owner = self.s.speaker("owner"); self.unk = self.s.speaker("unknown")
        self.g = self.s.speaker(self.s.add_guest("Riya"))
    def test_private_memory_isolated(self):
        self.s.save_memory(self.owner, "meri pasandida rang neela hai")
        self.assertTrue(self.s.search_memories(self.owner, "pasandida rang"))
        self.assertFalse(self.s.search_memories(self.g, "pasandida rang"))
        self.assertFalse(self.s.search_memories(self.unk, "pasandida rang"))
    def test_shared_and_guest(self):
        self.s.save_memory(self.owner, "sunday ko picnic hai", shared=True)
        self.s.save_memory(self.g, "Riya ko chai pasand hai")
        self.assertTrue(self.s.search_memories(self.g, "picnic sunday"))
        self.assertTrue(self.s.search_memories(self.unk, "picnic sunday"))
        self.assertFalse(self.s.search_memories(self.owner, "Riya chai"))
    def test_unknown_cannot_write(self):
        self.assertIsNone(self.s.save_memory(self.unk, "hack"))
    def test_delete_propagates_to_index(self):
        i = self.s.save_memory(self.owner, "secret code purple")
        self.assertTrue(self.s.delete_memory(self.owner, i))
        self.assertFalse(self.s.search_memories(self.owner, "secret purple"))
    def test_owner_cannot_delete_guest_private(self):
        i = self.s.save_memory(self.g, "guest private note")
        self.assertFalse(self.s.delete_memory(self.owner, i))
    def test_timeline_visibility(self):
        a = self.s.add_message("owner", "user", "owner private talk")
        self.s.add_message("missu", "missu", "reply to owner", reply_to=a)
        b = self.s.add_message(self.g["id"], "user", "hello from guest")
        self.s.add_message("missu", "missu", "hi guest", reply_to=b)
        texts = [m["text"] for m in self.s.recent(self.g)]
        self.assertNotIn("owner private talk", texts); self.assertIn("hi guest", texts)
        self.assertEqual(len(self.s.recent(self.owner)), 4)
    def test_birthday_and_leap(self):
        c = persona.character_state("03-10", 0, 2026, dt.date(2027, 3, 10))
        self.assertEqual(c, {"age": 1, "birthday_today": True})
        c = persona.character_state("03-10", 0, 2026, dt.date(2027, 3, 9)); self.assertEqual(c["age"], 0)
        c = persona.character_state("02-29", 0, 2024, dt.date(2025, 2, 28)); self.assertTrue(c["birthday_today"])
    def test_prompt_has_no_foreign_memory(self):
        self.s.save_memory(self.owner, "owner ka raaz")
        mem = self.s.search_memories(self.g, "owner raaz")
        self.assertNotIn("raaz", persona.system_prompt("missu", self.g, mem, None))
unittest.main(verbosity=1)

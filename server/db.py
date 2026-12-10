"""Missu storage: ONE chronological timeline + speaker-scoped memory (SQLite, on SSD)."""
import sqlite3, time, threading, re

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS speakers(id TEXT PRIMARY KEY, name TEXT NOT NULL, role TEXT NOT NULL CHECK(role IN('owner','guest','unknown')), created_at REAL);
CREATE TABLE IF NOT EXISTS messages(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, speaker_id TEXT, role TEXT CHECK(role IN('user','missu')), text TEXT, input_type TEXT DEFAULT 'typed', reply_to INTEGER);
CREATE TABLE IF NOT EXISTS memories(id INTEGER PRIMARY KEY AUTOINCREMENT, scope TEXT CHECK(scope IN('owner','guest','shared')), speaker_id TEXT, content TEXT NOT NULL, source_msg_id INTEGER, confidence REAL DEFAULT 1.0, user_confirmed INTEGER DEFAULT 1, created_at REAL);
CREATE VIRTUAL TABLE IF NOT EXISTS mem_fts USING fts5(content, content='memories', content_rowid='id');
CREATE TRIGGER IF NOT EXISTS mem_ai AFTER INSERT ON memories BEGIN INSERT INTO mem_fts(rowid,content) VALUES(new.id,new.content); END;
CREATE TRIGGER IF NOT EXISTS mem_ad AFTER DELETE ON memories BEGIN INSERT INTO mem_fts(mem_fts,rowid,content) VALUES('delete',old.id,old.content); END;
CREATE TRIGGER IF NOT EXISTS mem_au AFTER UPDATE ON memories BEGIN INSERT INTO mem_fts(mem_fts,rowid,content) VALUES('delete',old.id,old.content); INSERT INTO mem_fts(rowid,content) VALUES(new.id,new.content); END;
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL, event TEXT, detail TEXT);
"""

def _fts_query(text):
    words = [w for w in re.findall(r"\w+", text.lower()) if len(w) > 2][:8]
    return " OR ".join(f'"{w}"' for w in words)

class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        with self.lock:
            self.db.executescript(SCHEMA)
            if not self.db.execute("SELECT 1 FROM speakers WHERE role='owner'").fetchone():
                self.db.execute("INSERT INTO speakers VALUES('owner','Owner','owner',?)", (time.time(),))
            if not self.db.execute("SELECT 1 FROM speakers WHERE id='unknown'").fetchone():
                self.db.execute("INSERT INTO speakers VALUES('unknown','Unknown','unknown',?)", (time.time(),))
            self.db.commit()

    # ---- settings / audit
    def get(self, key, default=None):
        r = self.db.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
        return r["value"] if r else default
    def put(self, key, value):
        with self.lock:
            self.db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
            self.db.commit()
    def audit(self, event, detail=""):
        with self.lock:
            self.db.execute("INSERT INTO audit(ts,event,detail) VALUES(?,?,?)", (time.time(), event, detail[:300]))
            self.db.commit()

    # ---- speakers
    def speakers(self):
        return [dict(r) for r in self.db.execute("SELECT * FROM speakers ORDER BY created_at")]
    def speaker(self, sid):
        r = self.db.execute("SELECT * FROM speakers WHERE id=?", (sid,)).fetchone()
        return dict(r) if r else None
    def add_guest(self, name):
        sid = "g_" + str(int(time.time() * 1000))
        with self.lock:
            self.db.execute("INSERT INTO speakers VALUES(?,?, 'guest', ?)", (sid, name.strip()[:40] or "Guest", time.time()))
            self.db.commit()
        return sid
    def rename_owner(self, name):
        with self.lock:
            self.db.execute("UPDATE speakers SET name=? WHERE id='owner'", (name.strip()[:40] or "Owner",))
            self.db.commit()

    # ---- timeline
    def add_message(self, speaker_id, role, text, input_type="typed", reply_to=None):
        with self.lock:
            c = self.db.execute("INSERT INTO messages(ts,speaker_id,role,text,input_type,reply_to) VALUES(?,?,?,?,?,?)",
                                (time.time(), speaker_id, role, text, input_type, reply_to))
            self.db.commit()
            return c.lastrowid
    def recent(self, speaker, limit=12):
        """Owner sees the whole timeline; others only their own turns + Missu's replies to them."""
        if speaker["role"] == "owner":
            rows = self.db.execute("SELECT m.*, s.name FROM messages m LEFT JOIN speakers s ON s.id=m.speaker_id ORDER BY m.id DESC LIMIT ?", (limit,)).fetchall()
        else:
            rows = self.db.execute(
                "SELECT m.*, s.name FROM messages m LEFT JOIN speakers s ON s.id=m.speaker_id WHERE m.speaker_id=? "
                "OR (m.role='missu' AND m.reply_to IN (SELECT id FROM messages WHERE speaker_id=?)) ORDER BY m.id DESC LIMIT ?",
                (speaker["id"], speaker["id"], limit)).fetchall()
        return [dict(r) for r in reversed(rows)]
    def timeline(self, limit=200):
        return [dict(r) for r in self.db.execute("SELECT m.*, s.name FROM messages m LEFT JOIN speakers s ON s.id=m.speaker_id ORDER BY m.id DESC LIMIT ?", (limit,))][::-1]

    # ---- memory (scoped)
    def _allowed_scopes(self, speaker):
        # unknown speakers: shared only. owner/guest: own private + shared.
        if speaker["role"] == "unknown":
            return "(scope='shared')", ()
        scope = "owner" if speaker["role"] == "owner" else "guest"
        return "((scope=? AND speaker_id=?) OR scope='shared')", (scope, speaker["id"])
    def save_memory(self, speaker, content, shared=False, source_msg_id=None):
        if speaker["role"] == "unknown":
            return None  # least privilege: unknown speakers cannot write memory
        scope = "shared" if shared else ("owner" if speaker["role"] == "owner" else "guest")
        with self.lock:
            c = self.db.execute("INSERT INTO memories(scope,speaker_id,content,source_msg_id,created_at) VALUES(?,?,?,?,?)",
                                (scope, speaker["id"], content.strip()[:500], source_msg_id, time.time()))
            self.db.commit()
            return c.lastrowid
    def search_memories(self, speaker, text, k=4):
        q = _fts_query(text)
        if not q:
            return []
        cond, params = self._allowed_scopes(speaker)
        rows = self.db.execute(
            f"SELECT m.id, m.scope, m.content FROM mem_fts f JOIN memories m ON m.id=f.rowid WHERE mem_fts MATCH ? AND {cond.replace('scope','m.scope').replace('speaker_id','m.speaker_id')} ORDER BY rank LIMIT ?",
            (q, *params, k)).fetchall()
        return [dict(r) for r in rows]
    def list_memories(self, speaker):
        cond, params = self._allowed_scopes(speaker)
        return [dict(r) for r in self.db.execute(f"SELECT id,scope,content,created_at FROM memories WHERE {cond} ORDER BY id DESC", params)]
    def delete_memory(self, speaker, mem_id):
        """Only the memory's owner may delete it (shared: any confirmed speaker who wrote it, or the owner)."""
        r = self.db.execute("SELECT * FROM memories WHERE id=?", (mem_id,)).fetchone()
        if not r:
            return False
        if speaker["role"] != "owner" and r["speaker_id"] != speaker["id"]:
            return False
        if speaker["role"] == "owner" and r["scope"] == "guest":
            return False  # guest-private stays out of the owner's reach
        with self.lock:
            self.db.execute("DELETE FROM memories WHERE id=?", (mem_id,))
            self.db.commit()
        return True

"""Local explicit and selected memories. Working conversation history stays in Brain."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import re
import sqlite3
from threading import Lock
import time

CATEGORIES = ("personal", "episodic", "self")
DEFAULT_PATH = Path("~/Library/Application Support/Meccanoid/cognitive-memory.sqlite3")
MAX_TEXT = 280
DEFAULT_SELF_KNOWLEDGE = ("I am Meccanoid, a household robot. I can answer questions and use local camera and "
                          "sonar observations. Movement depends on the selected mode and motion-safety.")
EPISODES = {
    "recovered": "Explore verified a recovery and clear forward progress.",
    "recovery_exhausted": "Explore reached its recovery limit without verifying recovery.",
}
_WORDS = re.compile(r"[^\W_]+")
_STOP_WORDS = frozenset("a an and about do for i in is it me my of on or our that the to what you your".split())


@dataclass(frozen=True)
class Memory:
    id: int
    category: str
    text: str
    person_id: str | None
    provenance: str
    created_at: float
    updated_at: float


class MemoryStore:
    def __init__(self, path=DEFAULT_PATH, clock=time.time, *, self_knowledge=None):
        self.path = Path(path).expanduser().absolute()
        self.clock = clock
        self.self_knowledge = self_knowledge
        self._initialized = False
        self._init_lock = Lock()

    def _connect(self):
        if not self._initialized:
            with self._init_lock:
                if not self._initialized:
                    self._initialize()
                    self._initialized = True
        db = sqlite3.connect(self.path.as_uri() + "?mode=rw", uri=True, timeout=0.05)
        try:
            db.execute("PRAGMA secure_delete=ON")
        except sqlite3.Error:
            db.close()
            raise
        return db

    def _initialize(self):
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            if self.path.stat().st_mode & 0o077:
                raise PermissionError("memory database permissions must be private")
        else:
            os.close(fd)
        with closing(sqlite3.connect(self.path, timeout=0.05)) as db, db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS memory (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    category TEXT NOT NULL CHECK(category IN ('personal', 'episodic', 'self')),
                    text TEXT NOT NULL,
                    search_text TEXT NOT NULL,
                    person_id TEXT,
                    provenance TEXT NOT NULL,
                    created_at REAL NOT NULL,
                    updated_at REAL NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS memory_scope ON memory(person_id, updated_at)")
            if self.self_knowledge:
                self._seed_self(db)

    def _seed_self(self, db):
        text = self._text(self.self_knowledge)
        db.execute("""CREATE TABLE IF NOT EXISTS self_configuration (
                       slot INTEGER PRIMARY KEY CHECK(slot = 1), configured_hash TEXT, memory_id INTEGER)""")
        digest = hashlib.sha256(text.encode()).hexdigest()
        previous = db.execute("SELECT configured_hash, memory_id FROM self_configuration").fetchone()
        if previous and previous[0] == digest:
            return
        now = self.clock()
        if previous:
            db.execute("DELETE FROM memory WHERE id = ? AND category = 'self'", (previous[1],))
        cur = db.execute("""INSERT INTO memory (category, text, search_text, provenance, created_at, updated_at)
                            VALUES ('self', ?, ?, 'configuration', ?, ?)""", (text, text.casefold(), now, now))
        db.execute("INSERT OR REPLACE INTO self_configuration VALUES (1, ?, ?)", (digest, cur.lastrowid))

    def record_episode(self, kind):
        """Keep a bounded set of significant outcomes, with no identities or sensor data."""
        text, now = EPISODES[kind], self.clock()
        provenance = "explorer:" + kind
        with closing(self._connect()) as db, db:
            db.execute("BEGIN IMMEDIATE")
            if db.execute("SELECT 1 FROM memory WHERE provenance = ? AND created_at > ? LIMIT 1",
                          (provenance, now - 6 * 3600)).fetchone():
                return
            db.execute("""INSERT INTO memory (category, text, search_text, provenance, created_at, updated_at)
                          VALUES ('episodic', ?, ?, ?, ?, ?)""", (text, text.casefold(), provenance, now, now))
            db.execute("""DELETE FROM memory WHERE id IN (SELECT id FROM memory WHERE category = 'episodic'
                          ORDER BY created_at DESC, id DESC LIMIT -1 OFFSET 100)""")

    @staticmethod
    def _text(text):
        normalized = " ".join(text.split())
        if not 0 < len(normalized) <= MAX_TEXT:
            raise ValueError("memory must be a short fact")
        return normalized

    def add(self, text, *, category="personal", provenance="explicit_chat", person_id=None):
        text = self._text(text)
        if category not in CATEGORIES or not provenance:
            raise ValueError("unknown category or missing provenance")
        now = self.clock()
        with closing(self._connect()) as db, db:
            cur = db.execute(
                """INSERT INTO memory (category, text, search_text, person_id, provenance, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (category, text, text.casefold(), person_id, provenance, now, now),
            )
            return cur.lastrowid

    def recall(self, query=None, *, person_id=None, limit=3):
        """Shared facts are available to an unverified caller. Attribution requires a trusted caller."""
        limit = max(1, min(10, limit))
        select = "id, category, text, person_id, provenance, created_at, updated_at"
        scope = "(person_id IS NULL OR person_id = ?)"
        with closing(self._connect()) as db:
            if query is None:
                rows = db.execute(f"""SELECT {select} FROM memory WHERE {scope}
                                      ORDER BY updated_at DESC, id DESC LIMIT ?""", (person_id, limit))
            else:
                terms = [t for t in dict.fromkeys(_WORDS.findall(query.casefold()))
                         if len(t) >= 2 and t not in _STOP_WORDS][:6]
                if not terms:
                    return []
                score = " + ".join("(search_text LIKE ?)" for _ in terms)
                rows = db.execute(
                    f"""SELECT {select} FROM (
                            SELECT {select}, {score} AS score FROM memory WHERE {scope}
                        )
                        WHERE score > 0 ORDER BY score DESC, updated_at DESC, id DESC LIMIT ?""",
                    (*[f"%{term}%" for term in terms], person_id, limit),
                )
            return [Memory(*row) for row in rows]

    def correct(self, memory_id, text, *, person_id=None):
        text = self._text(text)
        with closing(self._connect()) as db, db:
            cur = db.execute("""UPDATE memory SET text = ?, search_text = ?, updated_at = ?
                                WHERE id = ? AND person_id IS ?""",
                             (text, text.casefold(), self.clock(), memory_id, person_id))
            return cur.rowcount == 1

    def forget(self, memory_id, *, person_id=None):
        with closing(self._connect()) as db, db:
            cur = db.execute("DELETE FROM memory WHERE id = ? AND person_id IS ?", (memory_id, person_id))
            return cur.rowcount == 1

    def counts(self):
        with closing(self._connect()) as db:
            recorded = dict(db.execute("SELECT category, count(*) FROM memory GROUP BY category"))
        return {category: recorded.get(category, 0) for category in CATEGORIES}

"""Wallet persistence: a small SQLite key-value table and an append-only, hash-chained audit log."""
import hashlib
import json
import sqlite3
from contextlib import contextmanager

from . import common as c

GENESIS = "0" * 64


class Store:
    def __init__(self, path):
        self.db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("CREATE TABLE IF NOT EXISTS kv(k TEXT PRIMARY KEY, v TEXT)")
        self.db.execute("CREATE TABLE IF NOT EXISTS audit("
                        "n INTEGER PRIMARY KEY, t REAL, actor TEXT, event TEXT, data TEXT, prev TEXT, hash TEXT)")

    @contextmanager
    def transaction(self):
        self.db.execute("BEGIN IMMEDIATE")
        try:
            yield
        except BaseException:
            self.db.execute("ROLLBACK")
            raise
        self.db.execute("COMMIT")

    # ---------------------------------------------------------------- key-value
    def get(self, key, default=None):
        row = self.db.execute("SELECT v FROM kv WHERE k=?", (key,)).fetchone()
        return json.loads(row[0]) if row else default

    def put(self, key, value):
        # an upsert keeps the row's rowid, so all() stays in creation order
        self.db.execute("INSERT INTO kv(k, v) VALUES(?, ?) ON CONFLICT(k) DO UPDATE SET v=excluded.v",
                        (key, json.dumps(value, ensure_ascii=False)))

    def all(self, prefix):
        """Every value whose key starts with prefix, oldest first."""
        rows = self.db.execute("SELECT v FROM kv WHERE substr(k, 1, ?)=? ORDER BY rowid", (len(prefix), prefix))
        return [json.loads(v) for (v,) in rows]

    # ---------------------------------------------------------------- audit log
    @staticmethod
    def _hash(prev, t, actor, event, data):
        return hashlib.sha256(c.canonical([prev, t, actor, event, data])).hexdigest()

    def log(self, actor, event, **data):
        """Append one entry and re-sign the head, atomically: removing the newest entries is detectable too."""
        with self.transaction():
            last = self.db.execute("SELECT hash FROM audit ORDER BY n DESC LIMIT 1").fetchone()
            prev = last[0] if last else GENESIS
            t, body = c.now(), json.dumps(data, ensure_ascii=False, sort_keys=True)
            h = self._hash(prev, t, actor, event, body)
            self.db.execute("INSERT INTO audit(t, actor, event, data, prev, hash) VALUES(?,?,?,?,?,?)",
                            (t, actor, event, body, prev, h))
            count = self.db.execute("SELECT COUNT(*) FROM audit").fetchone()[0]
            self.put("audit_head", c.sign({"count": count, "hash": h}, "wallet"))

    def audit(self, limit=200):
        rows = self.db.execute("SELECT n, t, actor, event, data, hash FROM audit ORDER BY n DESC LIMIT ?", (limit,))
        return [{"n": n, "t": t, "actor": a, "event": e, "data": json.loads(d), "hash": h} for n, t, a, e, d, h in rows]

    def verify_audit(self) -> bool:
        prev, count = GENESIS, 0
        for t, a, e, d, p, h in self.db.execute("SELECT t, actor, event, data, prev, hash FROM audit ORDER BY n"):
            if p != prev or h != self._hash(prev, t, a, e, d):
                return False
            prev, count = h, count + 1
        head = self.get("audit_head")
        if head is None:
            return count == 0
        return c.verify(head, "wallet") and head.get("count") == count and head.get("hash") == prev

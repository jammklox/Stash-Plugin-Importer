"""SQLite store: media + detections, presets, settings, sync watermarks.

Used from the asyncio thread only (queries are tiny and indexed).
"""

import json
import sqlite3
import time

from . import presets as P

SCHEMA = """
CREATE TABLE IF NOT EXISTS media (
    kind TEXT NOT NULL,
    id INTEGER NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',   -- pending | done | error
    priority INTEGER NOT NULL DEFAULT 0,
    stash_updated TEXT,
    source_sha TEXT,
    model TEXT,
    width INTEGER,
    height INTEGER,
    dets TEXT,                                -- JSON [[label, score, x, y, w, h], ...] normalised
    detected_at REAL,
    error TEXT,
    PRIMARY KEY (kind, id)
);
CREATE INDEX IF NOT EXISTS media_queue ON media (status, priority DESC, id DESC);
CREATE TABLE IF NOT EXISTS presets (
    id TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    hash TEXT NOT NULL,
    created REAL
);
CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);
"""


class DB:
    def __init__(self, path):
        self.db = sqlite3.connect(path, isolation_level=None, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.executescript(SCHEMA)
        if not self.db.execute("SELECT 1 FROM presets LIMIT 1").fetchone():
            for pid, data in P.DEFAULT_PRESETS.items():
                self.save_preset(pid, data)

    # ------------------------------------------------------------ settings
    def settings(self):
        out = dict(P.DEFAULT_SETTINGS)
        for row in self.db.execute("SELECT key, value FROM settings"):
            if row["key"] in out:
                out[row["key"]] = json.loads(row["value"])
        if out["active_preset"] not in self.preset_ids():
            ids = self.preset_ids()
            out["active_preset"] = ids[0] if ids else ""
        return out

    def set_settings(self, values):
        defaults = P.DEFAULT_SETTINGS
        for key, value in values.items():
            if key not in defaults:
                continue
            want = type(defaults[key])
            if want is bool:
                value = bool(value)
            elif want is int:
                value = int(float(value))
            else:
                value = str(value)
            self.db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    def get_meta(self, key, default=None):
        row = self.db.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def set_meta(self, key, value):
        self.db.execute("INSERT OR REPLACE INTO meta VALUES (?, ?)", (key, value))

    # ------------------------------------------------------------- presets
    def preset_ids(self):
        return [r["id"] for r in self.db.execute("SELECT id FROM presets ORDER BY created, id")]

    def presets(self):
        out = []
        for r in self.db.execute("SELECT id, data, hash FROM presets ORDER BY created, id"):
            data = json.loads(r["data"])
            data.update(id=r["id"], hash=r["hash"])
            out.append(data)
        return out

    def preset(self, pid):
        r = self.db.execute("SELECT data, hash FROM presets WHERE id=?", (pid,)).fetchone()
        if not r:
            return None
        data = json.loads(r["data"])
        data.update(id=pid, hash=r["hash"])
        return data

    def save_preset(self, pid, data):
        clean = P.clean_preset(data)
        h = P.preset_hash(clean)
        row = self.db.execute("SELECT created FROM presets WHERE id=?", (pid,)).fetchone()
        created = row["created"] if row else time.time()
        self.db.execute("INSERT OR REPLACE INTO presets VALUES (?, ?, ?, ?)",
                        (pid, json.dumps(clean), h, created))
        clean.update(id=pid, hash=h)
        return clean

    def delete_preset(self, pid):
        self.db.execute("DELETE FROM presets WHERE id=?", (pid,))

    def preset_hashes(self):
        return {r["hash"] for r in self.db.execute("SELECT hash FROM presets")}

    # --------------------------------------------------------------- media
    def media(self, kind, mid):
        return self.db.execute("SELECT * FROM media WHERE kind=? AND id=?", (kind, mid)).fetchone()

    def upsert_seen(self, kind, mid, stash_updated):
        """Register an item reported by Stash; re-queue it if it changed."""
        row = self.media(kind, mid)
        if row is None:
            self.db.execute("INSERT INTO media (kind, id, stash_updated) VALUES (?, ?, ?)",
                            (kind, mid, stash_updated))
            return True
        if row["stash_updated"] != stash_updated:
            self.db.execute("UPDATE media SET stash_updated=?, status='pending' WHERE kind=? AND id=?",
                            (stash_updated, kind, mid))
            return True
        return False

    def bulk_seen(self, items):
        if not items:
            return 0
        changed = 0
        self.db.execute("BEGIN")
        try:
            for kind, mid, updated in items:
                changed += self.upsert_seen(kind, mid, updated)
            self.db.execute("COMMIT")
        except Exception:
            self.db.execute("ROLLBACK")
            raise
        return changed

    def store_detection(self, kind, mid, sha, model, width, height, dets):
        self.db.execute(
            """INSERT INTO media (kind, id, status, source_sha, model, width, height, dets, detected_at)
               VALUES (?, ?, 'done', ?, ?, ?, ?, ?, ?)
               ON CONFLICT(kind, id) DO UPDATE SET status='done', priority=0, source_sha=excluded.source_sha,
                 model=excluded.model, width=excluded.width, height=excluded.height,
                 dets=excluded.dets, detected_at=excluded.detected_at, error=NULL""",
            (kind, mid, sha, model, width, height, json.dumps(dets), time.time()))

    def mark_unchanged(self, kind, mid):
        self.db.execute("UPDATE media SET status='done', priority=0, error=NULL WHERE kind=? AND id=?",
                        (kind, mid))

    def mark_error(self, kind, mid, error):
        self.db.execute(
            """INSERT INTO media (kind, id, status, error) VALUES (?, ?, 'error', ?)
               ON CONFLICT(kind, id) DO UPDATE SET status='error', priority=0, error=excluded.error""",
            (kind, mid, str(error)[:300]))

    def next_pending(self, limit, kinds):
        marks = ",".join("?" * len(kinds))
        return self.db.execute(
            "SELECT kind, id FROM media WHERE status='pending' AND kind IN (%s) "
            "ORDER BY priority DESC, id DESC LIMIT ?" % marks, (*kinds, limit)).fetchall()

    def requeue(self, where="1=1", params=()):
        cur = self.db.execute("UPDATE media SET status='pending' WHERE " + where, params)
        return cur.rowcount

    def reset_all(self):
        cur = self.db.execute("UPDATE media SET status='pending', source_sha=NULL, dets=NULL")
        return cur.rowcount

    def counts(self):
        out = {}
        for r in self.db.execute("SELECT kind, status, count(*) n FROM media GROUP BY kind, status"):
            out.setdefault(r["kind"], {})[r["status"]] = r["n"]
        return out

    def done_ids(self, kind, after_id, limit):
        return [r["id"] for r in self.db.execute(
            "SELECT id FROM media WHERE kind=? AND status='done' AND id>? ORDER BY id LIMIT ?",
            (kind, after_id, limit))]

    def recent_errors(self, limit=10):
        return [dict(r) for r in self.db.execute(
            "SELECT kind, id, error FROM media WHERE status='error' ORDER BY rowid DESC LIMIT ?", (limit,))]

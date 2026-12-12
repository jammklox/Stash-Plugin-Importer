"""Persistent plugin data in one SQLite file.

Stored outside the plugin folder (default: <stash config dir>/plugin_data/
erome-nudostar-importer/importer.db) so plugin updates do not wipe it.
"""

import json
import os
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS watchlist (
    site TEXT NOT NULL,
    key TEXT NOT NULL,
    label TEXT,
    folder TEXT,
    last_num INTEGER DEFAULT 0,
    seen TEXT DEFAULT '[]',
    baseline_pending INTEGER DEFAULT 0,
    enabled INTEGER DEFAULT 1,
    added_at REAL,
    last_checked REAL,
    last_result TEXT,
    PRIMARY KEY (site, key)
);
CREATE TABLE IF NOT EXISTS queue (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    site TEXT NOT NULL,
    source_url TEXT NOT NULL,
    title TEXT,
    payload TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    message TEXT,
    scan_job TEXT,
    created_at REAL,
    updated_at REAL
);
CREATE TABLE IF NOT EXISTS history (
    media_key TEXT PRIMARY KEY,
    site TEXT,
    page_url TEXT,
    path TEXT,
    imported_at REAL
);
CREATE TABLE IF NOT EXISTS mappings (
    kind TEXT NOT NULL,
    source TEXT NOT NULL,
    target_id TEXT,
    target_name TEXT,
    ignore INTEGER DEFAULT 0,
    PRIMARY KEY (kind, source)
);
"""


def default_data_dir(config_dir, plugin_dir):
    base = config_dir or os.path.dirname(os.path.dirname(plugin_dir or ".")) or "."
    return os.path.join(base, "plugin_data", "erome-nudostar-importer")


class Store:
    def __init__(self, data_dir):
        os.makedirs(data_dir, exist_ok=True)
        self.path = os.path.join(data_dir, "importer.db")
        self.db = sqlite3.connect(self.path, timeout=30)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        cols = {r[1] for r in self.db.execute("PRAGMA table_info(watchlist)")}
        for col in ("total_count", "imported_count", "new_count"):
            if col not in cols:  # added in 0.2.0: results of the count-only check
                self.db.execute("ALTER TABLE watchlist ADD COLUMN %s INTEGER" % col)
        qcols = {r[1] for r in self.db.execute("PRAGMA table_info(queue)")}
        if "progress" not in qcols:  # added in 0.3.0: live download progress (JSON)
            self.db.execute("ALTER TABLE queue ADD COLUMN progress TEXT")
        self.db.commit()

    def close(self):
        self.db.close()

    # ------------------------------------------------------------ history
    def imported_keys(self, keys):
        keys = list(keys)
        found = set()
        for i in range(0, len(keys), 500):
            chunk = keys[i:i + 500]
            rows = self.db.execute(
                "SELECT media_key FROM history WHERE media_key IN (%s)"
                % ",".join("?" * len(chunk)), chunk)
            found.update(r[0] for r in rows)
        return found

    def add_history(self, entries):
        now = time.time()
        self.db.executemany(
            "INSERT OR REPLACE INTO history VALUES (?,?,?,?,?)",
            [(e["key"], e.get("site"), e.get("page_url"), e.get("path"), now)
             for e in entries])
        self.db.commit()

    def count_history(self, prefix):
        return self.db.execute("SELECT count(*) FROM history WHERE media_key LIKE ?",
                               (prefix + "%",)).fetchone()[0]

    def imported_album_ids(self):
        ids = set()
        for (url,) in self.db.execute(
                "SELECT DISTINCT page_url FROM history WHERE site='erome'"):
            ids.add((url or "").rstrip("/").rsplit("/", 1)[-1])
        return ids

    def forget_history(self, prefix):
        self.db.execute("DELETE FROM history WHERE media_key LIKE ?", (prefix + "%",))
        self.db.commit()

    # ------------------------------------------------------------ mappings
    def get_mapping(self, kind, source):
        row = self.db.execute(
            "SELECT * FROM mappings WHERE kind=? AND source=?",
            (kind, source.casefold())).fetchone()
        return dict(row) if row else None

    def set_mapping(self, kind, source, target_id=None, target_name=None, ignore=False):
        self.db.execute(
            "INSERT OR REPLACE INTO mappings VALUES (?,?,?,?,?)",
            (kind, source.casefold(), target_id, target_name, 1 if ignore else 0))
        self.db.commit()

    def delete_mapping(self, kind, source):
        self.db.execute("DELETE FROM mappings WHERE kind=? AND source=?",
                        (kind, source.casefold()))
        self.db.commit()

    def list_mappings(self):
        return [dict(r) for r in self.db.execute(
            "SELECT * FROM mappings ORDER BY kind, source")]

    # ------------------------------------------------------------- queue
    def enqueue(self, site, source_url, title, payload):
        now = time.time()
        existing = self.db.execute(
            "SELECT id FROM queue WHERE source_url=? AND status IN ('pending','downloaded')",
            (source_url,)).fetchone()
        if existing:
            self.db.execute(
                "UPDATE queue SET payload=?, title=?, status='pending', updated_at=? WHERE id=?",
                (json.dumps(payload), title, now, existing[0]))
            self.db.commit()
            return existing[0]
        cur = self.db.execute(
            "INSERT INTO queue (site, source_url, title, payload, status, created_at, updated_at)"
            " VALUES (?,?,?,?, 'pending', ?, ?)",
            (site, source_url, title, json.dumps(payload), now, now))
        self.db.commit()
        return cur.lastrowid

    def queue_entries(self, statuses=None, limit=200):
        sql = "SELECT * FROM queue"
        params = []
        if statuses:
            sql += " WHERE status IN (%s)" % ",".join("?" * len(statuses))
            params = list(statuses)
        sql += " ORDER BY id DESC LIMIT ?"
        params.append(limit)
        rows = []
        for r in self.db.execute(sql, params):
            row = dict(r)
            row["payload"] = json.loads(row["payload"] or "{}")
            row["progress"] = json.loads(row.get("progress") or "null")
            rows.append(row)
        return rows

    def set_progress(self, entry_id, progress):
        """Live download progress for the UI; does not touch status/updated_at."""
        self.db.execute("UPDATE queue SET progress=? WHERE id=?",
                        (json.dumps(progress) if progress is not None else None, entry_id))
        self.db.commit()

    def update_queue(self, entry_id, status, message=None, payload=None, scan_job=None):
        fields = ["status=?", "updated_at=?"]
        values = [status, time.time()]
        if message is not None:
            fields.append("message=?")
            values.append(str(message)[:2000])
        if payload is not None:
            fields.append("payload=?")
            values.append(json.dumps(payload))
        if scan_job is not None:
            fields.append("scan_job=?")
            values.append(str(scan_job))
        values.append(entry_id)
        self.db.execute("UPDATE queue SET %s WHERE id=?" % ", ".join(fields), values)
        self.db.commit()

    def delete_queue(self, entry_id=None, statuses=None):
        if entry_id is not None:
            self.db.execute("DELETE FROM queue WHERE id=?", (entry_id,))
        elif statuses:
            self.db.execute("DELETE FROM queue WHERE status IN (%s)"
                            % ",".join("?" * len(statuses)), list(statuses))
        self.db.commit()

    # --------------------------------------------------------- watchlist
    def watch_list(self):
        rows = []
        for r in self.db.execute("SELECT * FROM watchlist ORDER BY site, lower(label), key"):
            row = dict(r)
            row["seen"] = json.loads(row["seen"] or "[]")
            row["seen_count"] = len(row["seen"])
            rows.append(row)
        return rows

    def watch_get(self, site, key):
        r = self.db.execute("SELECT * FROM watchlist WHERE site=? AND key=?",
                            (site, key)).fetchone()
        if not r:
            return None
        row = dict(r)
        row["seen"] = json.loads(row["seen"] or "[]")
        return row

    def watch_upsert(self, site, key, label=None, folder=None, last_num=None,
                     baseline_pending=None, keep_higher=True):
        current = self.watch_get(site, key)
        now = time.time()
        if current is None:
            self.db.execute(
                "INSERT INTO watchlist (site, key, label, folder, last_num, seen,"
                " baseline_pending, enabled, added_at) VALUES (?,?,?,?,?,'[]',?,1,?)",
                (site, key, label or key, folder or key, int(last_num or 0),
                 1 if baseline_pending else 0, now))
            self.db.commit()
            return "added"
        updates = {}
        if label and (not current["label"] or current["label"] == current["key"]):
            updates["label"] = label
        if folder and (not current["folder"] or current["folder"] == current["key"]):
            updates["folder"] = folder
        if last_num is not None:
            new = int(last_num)
            if not keep_higher or new > int(current["last_num"] or 0):
                updates["last_num"] = new
        if baseline_pending is not None and not current["last_checked"]:
            updates["baseline_pending"] = 1 if baseline_pending else 0
        if updates:
            self.db.execute(
                "UPDATE watchlist SET %s WHERE site=? AND key=?"
                % ", ".join(k + "=?" for k in updates),
                list(updates.values()) + [site, key])
            self.db.commit()
            return "updated"
        return "unchanged"

    def watch_set(self, site, key, **fields):
        if "seen" in fields:
            fields["seen"] = json.dumps(sorted(set(fields["seen"])))
        if not fields:
            return
        self.db.execute(
            "UPDATE watchlist SET %s WHERE site=? AND key=?"
            % ", ".join(k + "=?" for k in fields),
            list(fields.values()) + [site, key])
        self.db.commit()

    def watch_delete(self, site, key):
        self.db.execute("DELETE FROM watchlist WHERE site=? AND key=?", (site, key))
        self.db.commit()

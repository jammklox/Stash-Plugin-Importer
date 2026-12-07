"""Import the old NudoStar scraper DB and Firefox bookmarks into the watchlist.

Accepted uploads:
  * accounts.db / accounts_v2.db  (table accounts: acc, folder, num, newnum)
  * Firefox bookmarks export: bookmarks.html or bookmarks-*.json
  * Firefox places.sqlite (copy it while Firefox is closed)
  * any text file containing URLs
"""

import base64
import json
import os
import re
import sqlite3
import tempfile

import importer
from sites import erome, nudostar

URL_RE = re.compile(r"https?://[^\s\"'<>\\]+", re.I)


def _from_urls(urls, result):
    for url in urls:
        detected = erome.parse_url(url) if "erome.com" in url.lower() else None
        if detected:
            if detected["type"] == "album":
                result["erome_albums"].setdefault(detected["id"], url)
            elif detected["type"] == "user":
                result["erome_users"].setdefault(detected["user"], url)
            continue
        detected = nudostar.parse_url(url) if "nudostar.tv" in url.lower() else None
        if detected:
            slug = detected["slug"]
            entry = result["nudostar"].setdefault(
                slug, {"slug": slug, "folder": slug, "num": 0, "source": "bookmark"})
            if detected.get("num"):
                entry["bookmark_num"] = max(entry.get("bookmark_num", 0), detected["num"])


def _from_sqlite(path, result):
    db = sqlite3.connect("file:%s?mode=ro" % path, uri=True)
    try:
        tables = {r[0] for r in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if "accounts" in tables:
            cols = [r[1] for r in db.execute("PRAGMA table_info(accounts)")]
            acc_col = "acc" if "acc" in cols else ("account" if "account" in cols else None)
            if not acc_col:
                raise ValueError("Tabelle 'accounts' ohne Spalte acc/account")
            folder_col = "folder" if "folder" in cols else acc_col
            num_col = "num" if "num" in cols else None
            new_col = "newnum" if "newnum" in cols else None
            sql = "SELECT %s, %s, %s, %s FROM accounts" % (
                acc_col, folder_col, num_col or "0", new_col or "0")
            for acc, folder, num, newnum in db.execute(sql):
                if not acc:
                    continue
                slug = str(acc).strip().lower()
                result["nudostar"][slug] = {
                    "slug": slug,
                    "folder": (folder or slug).strip().replace("\\", "/"),
                    "num": int(num or 0),
                    "pending_until": int(newnum or 0),
                    "source": "accounts-db",
                }
            result["kind"] = "accounts-db"
        if "moz_places" in tables:
            urls = [r[0] for r in db.execute(
                "SELECT p.url FROM moz_bookmarks b JOIN moz_places p ON p.id = b.fk "
                "WHERE p.url LIKE '%erome.com%' OR p.url LIKE '%nudostar.tv%'")]
            _from_urls(urls, result)
            result["kind"] = "firefox-places"
    finally:
        db.close()


def analyze(data_dir, filename, data_b64):
    raw = base64.b64decode(data_b64)
    result = {"kind": "text", "filename": filename, "nudostar": {},
              "erome_users": {}, "erome_albums": {}}
    if raw[:16] == b"SQLite format 3\x00":
        fd, path = tempfile.mkstemp(suffix=".sqlite")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(raw)
            _from_sqlite(path, result)
        finally:
            os.remove(path)
    else:
        text = raw.decode("utf-8", errors="replace")
        if filename.lower().endswith(".json") or text.lstrip().startswith("{"):
            result["kind"] = "firefox-json"
        elif "NETSCAPE-Bookmark-file" in text[:500]:
            result["kind"] = "firefox-html"
        urls = [u.rstrip(").,;") for u in URL_RE.findall(text.replace("\\/", "/"))]
        _from_urls(urls, result)

    with open(os.path.join(data_dir, "migration_preview.json"), "w", encoding="utf-8") as fh:
        json.dump(result, fh)
    return summarize(result)


def summarize(result):
    return {
        "kind": result["kind"],
        "filename": result.get("filename"),
        "nudostar": sorted(result["nudostar"].values(), key=lambda e: e["slug"]),
        "erome_users": sorted(result["erome_users"]),
        "erome_albums": sorted(result["erome_albums"]),
    }


def apply(store, data_dir, options):
    path = os.path.join(data_dir, "migration_preview.json")
    if not os.path.exists(path):
        raise ValueError("Keine Vorschau vorhanden - Datei bitte erneut hochladen.")
    with open(path, encoding="utf-8") as fh:
        result = json.load(fh)
    # fromStart (default): every NudoStar model is downloaded again from image #1,
    # ignoring the old scraper's progress and bookmark numbers. Files that already
    # exist in the target folder are skipped by the downloader anyway.
    from_start = bool(options.get("fromStart", True))
    only_new = bool(options.get("onlyNew")) and not from_start
    use_albums = bool(options.get("queueAlbums", True))
    use_users = bool(options.get("watchUsers", True))
    use_models = bool(options.get("watchModels", True))
    stats = {"nudostar_added": 0, "nudostar_updated": 0, "erome_users_added": 0,
             "erome_albums_queued": 0, "skipped": 0}

    if use_models:
        for e in result["nudostar"].values():
            if from_start:
                status = store.watch_upsert("nudostar", e["slug"], folder=e["folder"])
                store.watch_set("nudostar", e["slug"], last_num=0, baseline_pending=0)
                if status == "unchanged":
                    status = "updated"
            elif e["source"] == "accounts-db":
                # num = already downloaded by the old scraper -> continue after it
                status = store.watch_upsert("nudostar", e["slug"], folder=e["folder"],
                                            last_num=e["num"])
            else:
                status = store.watch_upsert("nudostar", e["slug"], folder=e["folder"],
                                            baseline_pending=only_new)
            if status == "added":
                stats["nudostar_added"] += 1
            elif status == "updated":
                stats["nudostar_updated"] += 1
            else:
                stats["skipped"] += 1

    if use_users:
        for user in result["erome_users"]:
            status = store.watch_upsert("erome", user, baseline_pending=only_new)
            if status == "added":
                stats["erome_users_added"] += 1

    if use_albums:
        done = {r[0] for r in store.db.execute(
            "SELECT DISTINCT page_url FROM history WHERE site='erome'")}
        for album_id in result["erome_albums"]:
            if erome.album_url(album_id) in done:
                stats["skipped"] += 1
                continue
            importer.enqueue_lazy_erome(store, album_id)
            stats["erome_albums_queued"] += 1

    os.remove(path)
    return stats

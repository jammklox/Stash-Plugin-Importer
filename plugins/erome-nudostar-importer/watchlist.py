"""Watchlist: fetch only new NudoStar images / new erome albums."""

import time

import importer
import plog
from sites import SiteError, erome, nudostar


def _check_nudostar(stash, store, config, client, w):
    slug = w["key"]
    model = nudostar.fetch_model(client, slug)
    count = model["count"]
    if not count:
        count = nudostar.probe_count(client, slug, int(w["last_num"] or 0) + 1)
        model["count"] = count
    last = int(w["last_num"] or 0)
    if model["name"] and (not w["label"] or w["label"] == slug):
        store.watch_set("nudostar", slug, label=model["name"])
    if w["baseline_pending"]:
        store.watch_set("nudostar", slug, last_num=count, baseline_pending=0)
        return "Startpunkt gesetzt (%d Bilder vorhanden)" % count
    if count <= last:
        return "keine neuen Bilder (%d)" % count
    items = nudostar.model_items(model, last + 1, count)
    draft = nudostar.draft_metadata(model)
    draft["auto"] = True
    reviewed = importer.review(stash, store, config, draft)
    info = dict(model, folder=w["folder"] or slug)
    payload = importer.build_payload(config, "nudostar", info, items, reviewed,
                                     watch={"site": "nudostar", "key": slug,
                                            "last_num": count})
    store.enqueue("nudostar", model["page_url"] + "#%d-%d" % (last + 1, count),
                  "%s (%d neu)" % (model["name"], len(items)), payload)
    return "%d neue Bilder eingereiht" % len(items)


def _check_erome(store, client, w):
    user = w["key"]
    seen = set(w["seen"])
    new_ids = []
    page = 1
    while True:
        listing = erome.fetch_listing(client, {"type": "user", "user": user}, page)
        ids = [a["id"] for a in listing["albums"]]
        fresh = [i for i in ids if i not in seen and i not in new_ids]
        new_ids.extend(fresh)
        if not listing["has_more"] or (seen and not fresh) or page >= 200:
            break
        page += 1
    if w["baseline_pending"]:
        store.watch_set("erome", user, seen=list(seen | set(new_ids)), baseline_pending=0)
        return "Startpunkt gesetzt (%d Alben vorhanden)" % len(new_ids)
    for album_id in reversed(new_ids):  # oldest first
        importer.enqueue_lazy_erome(store, album_id,
                                    watch={"site": "erome", "key": user,
                                           "seen_add": [album_id]})
    return "%d neue Alben eingereiht" % len(new_ids) if new_ids else "keine neuen Alben"


def update(stash, store, config, only=None):
    """only: optional list of {"site":..,"key":..} to restrict the run."""
    config.require()
    client = config.client()
    entries = [w for w in store.watch_list() if w["enabled"]]
    if only:
        wanted = {(o["site"], o["key"]) for o in only}
        entries = [w for w in entries if (w["site"], w["key"]) in wanted]
    else:
        # oldest check first; limit per run so huge watchlists are worked off gradually
        entries.sort(key=lambda w: w["last_checked"] or 0)
        if config.watch_batch > 0 and len(entries) > config.watch_batch:
            plog.info("Checking %d of %d watchlist entries this run (setting 'Watchlist entries per run')."
                      % (config.watch_batch, len(entries)))
            entries = entries[:config.watch_batch]
    results = []
    for n, w in enumerate(entries, 1):
        try:
            if w["site"] == "nudostar":
                result = _check_nudostar(stash, store, config, client, w)
            else:
                result = _check_erome(store, client, w)
        except SiteError as exc:
            result = "Fehler: %s" % exc
            plog.warning("%s/%s: %s" % (w["site"], w["key"], exc))
        store.watch_set(w["site"], w["key"], last_checked=time.time(), last_result=result)
        plog.info("%s %s: %s" % (w["site"], w["label"] or w["key"], result))
        results.append({"site": w["site"], "key": w["key"], "result": result})
        plog.progress(n / max(1, len(entries)) * 0.3)
    processed = importer.process_queue(stash, store, config)
    return {"checked": len(results), "results": results, "queue": processed}

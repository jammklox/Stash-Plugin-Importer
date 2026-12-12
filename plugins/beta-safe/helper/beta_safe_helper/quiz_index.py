"""Body Quiz index: which body part in which picture belongs to which performer.

Stash tells us the performers of a picture, NudeNet tells us the boxes. A box
can only be credited to a performer when that is unambiguous:

* exactly one performer in the picture: every part is theirs, unless a
  gendered part contradicts the performer's gender (then someone else is in
  the picture);
* several performers: only gendered parts (breasts, pussy, cock, male chest),
  and only if exactly one performer of that gender is tagged.

`extra_faces` marks pictures where NudeNet sees more faces than performers are
tagged (an untagged person). The game skips those by default.
"""

import json
import logging
import time
from collections import Counter

from . import presets as P

log = logging.getLogger("beta-safe")

CAND_FLOOR = 0.3          # boxes below this score are never used by the game
FACE_SCORE = 0.4          # faces counted for the untagged-person check
UNION_FACTOR = 2.5        # boxes of one part are shown as one crop if their union is at most this x their sum
MAX_BOXES = 4


def union_box(boxes):
    x0 = min(b[0] for b in boxes)
    y0 = min(b[1] for b in boxes)
    x1 = max(b[0] + b[2] for b in boxes)
    y1 = max(b[1] + b[3] for b in boxes)
    return [x0, y0, x1 - x0, y1 - y0]


def use_union(boxes, w=1, h=1):
    """True if the boxes are close enough to show them as one crop."""
    if len(boxes) < 2:
        return True
    u = union_box(boxes)
    area = u[2] * w * u[3] * h
    total = sum(b[2] * w * b[3] * h for b in boxes)
    return area <= UNION_FACTOR * total


def part_px(boxes, w, h):
    """Short side in original pixels of what the game shows (union crop, or the largest box)."""
    if not boxes or not w or not h:
        return 0
    if use_union(boxes, w, h):
        b = union_box(boxes)
    else:
        b = max(boxes, key=lambda x: x[2] * w * x[3] * h)
    return int(round(min(b[2] * w, b[3] * h)))


def build_candidates(image_id, w, h, performer_ids, genders, dets):
    """Pure function: rows for the candidates table.

    performer_ids: performers tagged on the picture; genders: {performer_id: "FEMALE"|...};
    dets: [[label, score, x, y, w, h], ...] normalised.
    """
    n = len(performer_ids)
    if n == 0 or not dets:
        return []
    faces = Counter()
    for label, score, *_ in dets:
        if label in P.FACE_LABELS and score >= FACE_SCORE:
            faces[P.LABEL_GENDER[label]] += 1
    extra_any = 1 if sum(faces.values()) > n else 0

    groups = {}
    for label, score, x, y, bw, bh in dets:
        if score < CAND_FLOOR:
            continue
        part, covered = P.label_part(label)
        if part is None:
            continue
        gender = P.LABEL_GENDER.get(label)
        groups.setdefault((part, covered, gender), []).append((score, [x, y, bw, bh]))

    rows = []
    for (part, covered, gender), items in groups.items():
        if n == 1:
            pid = performer_ids[0]
            pg = genders.get(pid) or ""
            if gender and pg in ("MALE", "FEMALE") and pg != gender:
                continue          # e.g. a cock on a picture tagged with one woman: someone else is there
            extra = extra_any
        else:
            if not gender:
                continue          # feet/ass/... of several people cannot be credited
            same = [p for p in performer_ids if genders.get(p) == gender]
            if len(same) != 1:
                continue
            pid = same[0]
            extra = 1 if faces[gender] > 1 or extra_any else 0
        items.sort(key=lambda it: -it[0])
        boxes = [b for _s, b in items[:MAX_BOXES]]
        rows.append({
            "image_id": image_id, "part": part, "covered": covered, "performer_id": pid,
            "n_perf": n, "extra_faces": extra, "boxes": boxes,
            "part_px": part_px(boxes, w, h), "score": round(items[0][0], 3),
        })
    return rows


class QuizIndex:
    """Keeps img_index / performers / candidates in step with Stash and the detections."""

    def __init__(self, db, stash):
        self.db = db
        self.stash = stash
        self.last_sync = None
        self.syncing = False

    @property
    def sql(self):
        return self.db.db

    # ------------------------------------------------------------- sync
    async def sync(self, full=False):
        """Pull changed performers and images from Stash. Returns the number of changed images."""
        if self.syncing:
            return 0
        self.syncing = True
        try:
            changed_perf = await self._sync_performers(full)
            changed = await self._sync_images(full)
            if changed_perf:
                ids = self._images_of(changed_perf)
                self.rebuild(ids)
            self.last_sync = time.time()
            return changed
        finally:
            self.syncing = False

    async def _sync_performers(self, full):
        since = None if full else self.db.get_meta("wm_idx_performer")
        newest = since or ""
        changed_gender = []
        batch = []

        def flush():
            if not batch:
                return
            self.sql.execute("BEGIN")
            try:
                for p in batch:
                    old = self.sql.execute("SELECT gender FROM performers WHERE id=?", (p["id"],)).fetchone()
                    if old is not None and (old["gender"] or "") != p["gender"]:
                        changed_gender.append(p["id"])
                    self.sql.execute(
                        "INSERT OR REPLACE INTO performers (id, name, aliases, gender, favorite, ethnicity, "
                        "hair_color, eye_color, country, birth_year, tag_ids, updated) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                        (p["id"], p["name"], json.dumps(p["aliases"]), p["gender"], p["favorite"], p["ethnicity"],
                         p["hair_color"], p["eye_color"], p["country"], p["birth_year"], json.dumps(p["tags"]),
                         p["updated"]))
                self.sql.execute("COMMIT")
            except Exception:
                self.sql.execute("ROLLBACK")
                raise
            batch.clear()

        async for p in self.stash.list_performer_index(since):
            batch.append(p)
            newest = max(newest, p["updated"] or "")
            if len(batch) >= 500:
                flush()
        flush()
        if newest:
            self.db.set_meta("wm_idx_performer", newest)
        return changed_gender

    async def _sync_images(self, full):
        since = None if full else self.db.get_meta("wm_idx_image")
        newest = since or ""
        count = 0
        batch = []

        def flush():
            if not batch:
                return
            self.sql.execute("BEGIN")
            try:
                for im in batch:
                    self.sql.execute(
                        "INSERT OR REPLACE INTO img_index (image_id, w, h, is_video, rating, perf_count, path, updated) "
                        "VALUES (?,?,?,?,?,?,?,?)",
                        (im["id"], im["w"], im["h"], im["is_video"], im["rating"], len(im["performers"]),
                         im["path"], im["updated"]))
                    self.sql.execute("DELETE FROM img_perf WHERE image_id=?", (im["id"],))
                    self.sql.executemany("INSERT OR IGNORE INTO img_perf VALUES (?, ?)",
                                         [(im["id"], p) for p in im["performers"]])
                    self.sql.execute("DELETE FROM img_tag WHERE image_id=?", (im["id"],))
                    self.sql.executemany("INSERT OR IGNORE INTO img_tag VALUES (?, ?)",
                                         [(im["id"], t) for t in im["tags"]])
                self.sql.execute("COMMIT")
            except Exception:
                self.sql.execute("ROLLBACK")
                raise
            self.rebuild([im["id"] for im in batch])
            batch.clear()

        async for im in self.stash.list_image_index(since):
            batch.append(im)
            count += 1
            newest = max(newest, im["updated"] or "")
            if len(batch) >= 500:
                flush()
        flush()
        if newest:
            self.db.set_meta("wm_idx_image", newest)
        return count

    def _images_of(self, performer_ids):
        if not performer_ids:
            return []
        marks = ",".join("?" * len(performer_ids))
        return [r[0] for r in self.sql.execute(
            "SELECT DISTINCT image_id FROM img_perf WHERE performer_id IN (%s)" % marks, performer_ids)]

    # --------------------------------------------------------- candidates
    def rebuild(self, image_ids):
        """Recompute the candidates of these images from index + detections."""
        if not image_ids:
            return 0
        made = 0
        self.sql.execute("BEGIN")
        try:
            for start in range(0, len(image_ids), 500):
                chunk = image_ids[start:start + 500]
                marks = ",".join("?" * len(chunk))
                self.sql.execute("DELETE FROM candidates WHERE image_id IN (%s)" % marks, chunk)
                rows = self.sql.execute(
                    "SELECT i.image_id, i.w, i.h, i.is_video, m.dets FROM img_index i "
                    "JOIN media m ON m.kind='image' AND m.id=i.image_id "
                    "WHERE i.image_id IN (%s) AND i.perf_count > 0 AND m.dets IS NOT NULL" % marks, chunk).fetchall()
                for r in rows:
                    if r["is_video"]:
                        continue
                    perfs = [x[0] for x in self.sql.execute(
                        "SELECT performer_id FROM img_perf WHERE image_id=?", (r["image_id"],))]
                    genders = {}
                    for pid in perfs:
                        g = self.sql.execute("SELECT gender FROM performers WHERE id=?", (pid,)).fetchone()
                        genders[pid] = (g["gender"] if g else "") or ""
                    for c in build_candidates(r["image_id"], r["w"], r["h"], perfs, genders, json.loads(r["dets"])):
                        self.sql.execute(
                            "INSERT OR REPLACE INTO candidates VALUES (?,?,?,?,?,?,?,?,?)",
                            (c["image_id"], c["part"], c["covered"], c["performer_id"], c["n_perf"],
                             c["extra_faces"], json.dumps(c["boxes"]), c["part_px"], c["score"]))
                        made += 1
            self.sql.execute("COMMIT")
        except Exception:
            self.sql.execute("ROLLBACK")
            raise
        return made

    def rebuild_all(self):
        ids = [r[0] for r in self.sql.execute("SELECT image_id FROM img_index WHERE perf_count > 0")]
        return self.rebuild(ids)

    def forget_image(self, image_id):
        for table in ("candidates", "img_perf", "img_tag", "img_index"):
            self.sql.execute("DELETE FROM %s WHERE image_id=?" % table, (image_id,))

    def ready_counts(self):
        """Usable pictures per part (exposed only, no untagged people) for the status card."""
        out = {}
        for r in self.sql.execute(
                "SELECT part, covered, count(DISTINCT image_id) n, count(DISTINCT performer_id) p FROM candidates "
                "WHERE extra_faces=0 GROUP BY part, covered"):
            out.setdefault(r["part"], {})["covered" if r["covered"] else "exposed"] = {"images": r["n"],
                                                                                     "performers": r["p"]}
        idx = self.sql.execute("SELECT count(*), sum(perf_count > 0) FROM img_index").fetchone()
        return {"parts": out, "indexed": idx[0] or 0, "with_performers": idx[1] or 0,
                "last_sync": self.last_sync}

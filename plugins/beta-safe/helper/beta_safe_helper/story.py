"""Strip round: a story of one performer that moves up (more explicit) on right
answers and down (more clothed) on wrong ones, with a finale at either end.

A story has levels "-M".."-1", "0", "1".."N" plus "win" and "lose". Each level
holds steps: an image, a scene part (start/end seconds) or a scene preview.
"""

import json
import logging
import random
import re
import time
import uuid

from . import worker

log = logging.getLogger("beta-safe")

KINDS = ("image", "scene", "preview")
FOLDER = "/stories/"

# how explicit a detected label is (auto-generated stories)
EXPLICIT_WEIGHT = {
    "FEMALE_GENITALIA_EXPOSED": 6, "MALE_GENITALIA_EXPOSED": 6, "ANUS_EXPOSED": 7,
    "FEMALE_BREAST_EXPOSED": 4, "BUTTOCKS_EXPOSED": 3, "MALE_BREAST_EXPOSED": 1,
    "BELLY_EXPOSED": 1, "FEMALE_BREAST_COVERED": 0.6, "FEMALE_GENITALIA_COVERED": 0.8,
    "BUTTOCKS_COVERED": 0.6, "ARMPITS_EXPOSED": 0.4, "FEET_EXPOSED": 0.3,
}


def explicitness(dets, min_score=0.4):
    weights = [EXPLICIT_WEIGHT.get(d[0], 0) for d in dets or [] if d[1] >= min_score]
    if not weights:
        return 0.0
    return max(weights) + 0.15 * (sum(weights) - max(weights))


def level_key(name):
    """Folder or level name -> canonical level ('win', 'lose', '-2', '0', '3') or None."""
    n = str(name).strip().lower()
    if n in ("win", "won", "finale", "finale-win", "top"):
        return "win"
    if n in ("lose", "lost", "loss", "finale-lose", "bottom"):
        return "lose"
    m = re.match(r"^([+-]?)\s*(\d{1,2})", n)
    if not m:
        return None
    v = int(m.group(2))
    return str(-v if m.group(1) == "-" else v)


def ladder(levels):
    nums = [int(k) for k in levels if k not in ("win", "lose")]
    top = max([n for n in nums if n > 0] or [5]) + 1
    bottom = min([n for n in nums if n < 0] or [-3]) - 1
    return top, bottom


class StoryManager:
    def __init__(self, db, stash, engine, game):
        self.db = db
        self.stash = stash
        self.engine = engine
        self.game = game
        self.tokens = {}
        game.story = self

    @property
    def sql(self):
        return self.db.db

    # --------------------------------------------------------------- crud
    def list(self):
        out = []
        for r in self.sql.execute("SELECT * FROM stories ORDER BY name COLLATE NOCASE"):
            d = dict(r)
            d["performer_ids"] = json.loads(d["performer_ids"] or "[]")
            d["settings"] = json.loads(d["settings"] or "{}")
            d["steps"] = self.sql.execute("SELECT count(*) FROM story_steps WHERE story_id=?", (d["id"],)).fetchone()[0]
            d["levels"] = sorted({x[0] for x in self.sql.execute(
                "SELECT DISTINCT level FROM story_steps WHERE story_id=?", (d["id"],))}, key=_level_sort)
            names = [self.sql.execute("SELECT name FROM performers WHERE id=?", (p,)).fetchone()
                     for p in d["performer_ids"]]
            d["performers"] = [{"id": p, "name": n["name"] if n else str(p)} for p, n in zip(d["performer_ids"], names)]
            out.append(d)
        return out

    def get(self, sid):
        r = self.sql.execute("SELECT * FROM stories WHERE id=?", (sid,)).fetchone()
        if not r:
            raise KeyError("story not found")
        d = dict(r)
        d["performer_ids"] = json.loads(d["performer_ids"] or "[]")
        d["settings"] = json.loads(d["settings"] or "{}")
        d["steps"] = [dict(s) for s in self.sql.execute(
            "SELECT id, level, kind, media_id, start, end, sort FROM story_steps WHERE story_id=? ORDER BY sort, id",
            (sid,))]
        return d

    def save(self, body):
        name = str(body.get("name") or "Story").strip()[:80] or "Story"
        pids = [int(p) for p in body.get("performer_ids") or [] if str(p).isdigit()]
        settings = body.get("settings") if isinstance(body.get("settings"), dict) else {}
        now = time.time()
        sid = int(body.get("id") or 0)
        if sid:
            self.sql.execute("UPDATE stories SET name=?, performer_ids=?, settings=?, updated=? WHERE id=?",
                             (name, json.dumps(pids), json.dumps(settings), now, sid))
        else:
            cur = self.sql.execute(
                "INSERT INTO stories (name, performer_ids, source, settings, created, updated) VALUES (?,?,?,?,?,?)",
                (name, json.dumps(pids), str(body.get("source") or "editor"), json.dumps(settings), now, now))
            sid = cur.lastrowid
        if isinstance(body.get("steps"), list):
            self._replace_steps(sid, body["steps"])
        return self.get(sid)

    def _replace_steps(self, sid, steps):
        self.sql.execute("BEGIN")
        try:
            self.sql.execute("DELETE FROM story_steps WHERE story_id=?", (sid,))
            for i, st in enumerate(steps):
                level = level_key(st.get("level"))
                kind = st.get("kind")
                if level is None or kind not in KINDS or not str(st.get("media_id", "")).isdigit():
                    continue
                start = float(st["start"]) if st.get("start") not in (None, "") else None
                end = float(st["end"]) if st.get("end") not in (None, "") else None
                self.sql.execute(
                    "INSERT INTO story_steps (story_id, level, kind, media_id, start, end, sort) VALUES (?,?,?,?,?,?,?)",
                    (sid, level, kind, int(st["media_id"]), start, end, int(st.get("sort", i))))
            self.sql.execute("COMMIT")
        except Exception:
            self.sql.execute("ROLLBACK")
            raise

    def delete(self, sid):
        self.sql.execute("DELETE FROM story_steps WHERE story_id=?", (sid,))
        self.sql.execute("DELETE FROM stories WHERE id=?", (sid,))

    # ------------------------------------------------------------ playing
    async def attach(self, sess, story_id):
        story = self.get(int(story_id or 0))
        levels = {}
        for st in story["steps"]:
            levels.setdefault(st["level"], []).append(st)
        if not levels:
            raise ValueError("the story '%s' has no pictures or clips yet" % story["name"])
        top, bottom = ladder(levels)
        sess.story = {"id": story["id"], "name": story["name"], "performer_ids": story["performer_ids"],
                      "levels": levels, "top": top, "bottom": bottom, "level": 0, "result": None, "media": None}
        if sess.s["story_pool"] == "story":
            missing = [p for p in story["performer_ids"] if p not in sess.pool.perfs]
            if story["performer_ids"] and len(missing) == len(story["performer_ids"]):
                raise ValueError("The story performer has no usable body-part pictures with this preset's filters.")
        self._show(sess)

    def move(self, sess, ok):
        st = sess.story
        events = []
        if ok:
            st["level"] = min(st["top"], st["level"] + sess.s["story_up"])
            events.append("story_up")
        else:
            st["level"] = max(st["bottom"], st["level"] - sess.s["story_down"])
            events.append("story_down")
        if st["level"] >= st["top"]:
            st["result"] = "win"
            events.append("story_win")
        elif st["level"] <= st["bottom"]:
            st["result"] = "lose"
            events.append("story_lose")
        self._show(sess)
        return events

    def _show(self, sess):
        st = sess.story
        steps = st["levels"].get(st["result"]) if st["result"] else None
        if not steps:
            # The level itself, else the nearest defined level towards 0 (also when a
            # story has no win/lose finale: it then shows the last picture reached).
            lv = st["level"]
            steps = st["levels"].get(str(lv))
            while lv != 0 and not steps:
                lv += -1 if lv > 0 else 1
                steps = st["levels"].get(str(lv))
            steps = steps or []
        if not steps:
            st["media"] = None
            return
        step = random.choice(steps)
        st["media"] = self._media(step)

    def _media(self, step):
        kind = step["kind"]
        if kind == "image":
            tok = uuid.uuid4().hex
            self.tokens[tok] = step["media_id"]
            if len(self.tokens) > 500:
                self.tokens.pop(next(iter(self.tokens)))
            return {"kind": "image", "url": "game/story-img/%s" % tok}
        if kind == "preview":
            return {"kind": "video", "scene_id": step["media_id"], "url": "/scene/%d/preview" % step["media_id"],
                    "start": 0, "end": None}
        return {"kind": "video", "scene_id": step["media_id"], "url": "/scene/%d/stream" % step["media_id"],
                "start": step["start"] or 0, "end": step["end"]}

    async def image(self, tok):
        image_id = self.tokens.get(tok)
        if image_id is None:
            raise KeyError("unknown picture")
        data = await self.stash.fetch_source("image", image_id, full=True)
        return await self.engine._run(worker.render_original, data, 2000, self.db.settings()["jpeg_quality"])

    # ---------------------------------------------------- folder import
    async def import_folders(self):
        """Build stories from <library>/.../stories/<story name>/<level>/<files>."""
        items = await self.stash.media_under_path(FOLDER)
        stories = {}
        for it in items:
            path = it["path"].replace("\\", "/")
            idx = path.lower().rfind(FOLDER)
            if idx < 0:
                continue
            rest = path[idx + len(FOLDER):].split("/")
            if len(rest) < 3:
                continue
            name, level = rest[0], level_key(rest[1])
            if level is None:
                continue
            st = stories.setdefault(name, {"steps": [], "performers": {}})
            kind = "image" if it["kind"] == "image" else "scene"
            st["steps"].append({"level": level, "kind": kind, "media_id": it["id"], "path": path})
            for pid, pname in it["performers"]:
                st["performers"][pid] = pname
        made = []
        for name, st in stories.items():
            pids = list(st["performers"])
            if not pids:
                row = self.sql.execute("SELECT id FROM performers WHERE lower(name)=lower(?)", (name,)).fetchone()
                pids = [row["id"]] if row else []
            st["steps"].sort(key=lambda s: s["path"])
            source = "folder:" + name
            row = self.sql.execute("SELECT id FROM stories WHERE source=?", (source,)).fetchone()
            body = {"id": row["id"] if row else 0, "name": name, "performer_ids": pids, "source": source,
                    "steps": [dict(s, sort=i) for i, s in enumerate(st["steps"])]}
            saved = self.save(body)
            made.append({"id": saved["id"], "name": name, "steps": len(saved["steps"])})
        return {"stories": made, "files": len(items)}

    # ---------------------------------------------------- auto generate
    async def generate(self, performer_id, up=5, down=3, clothed_tag_id=None, per_level=6):
        pid = int(performer_id)
        prow = self.sql.execute("SELECT name FROM performers WHERE id=?", (pid,)).fetchone()
        if not prow:
            raise KeyError("performer not in the index yet - wait for the next sync")
        rows = self.sql.execute(
            "SELECT i.image_id, i.perf_count, m.dets FROM img_perf ip JOIN img_index i ON i.image_id=ip.image_id "
            "JOIN media m ON m.kind='image' AND m.id=i.image_id WHERE ip.performer_id=? AND i.is_video=0 "
            "AND m.dets IS NOT NULL", (pid,)).fetchall()
        clothed_ids = set()
        if clothed_tag_id:
            clothed_ids = {r[0] for r in self.sql.execute("SELECT image_id FROM img_tag WHERE tag_id=?",
                                                          (int(clothed_tag_id),))}
        plus, minus = [], []
        for r in rows:
            score = explicitness(json.loads(r["dets"]))
            if r["image_id"] in clothed_ids or (score == 0 and r["perf_count"] == 1):
                minus.append(r["image_id"])
            elif score > 0 and r["perf_count"] == 1:
                plus.append((score, r["image_id"]))
        if len(plus) < up:
            raise ValueError("%s has only %d single-performer pictures with detected nudity - need at least %d"
                             % (prow["name"], len(plus), up))
        plus.sort()
        steps = []
        for lv in range(up):
            bucket = plus[lv * len(plus) // up:(lv + 1) * len(plus) // up]
            random.shuffle(bucket)
            for _s, iid in bucket[:per_level]:
                steps.append({"level": str(lv + 1), "kind": "image", "media_id": iid})
        random.shuffle(minus)
        for lv in range(down):
            for iid in minus[lv * per_level:(lv + 1) * per_level]:
                steps.append({"level": str(-(lv + 1)), "kind": "image", "media_id": iid})
        for iid in minus[down * per_level:down * per_level + per_level] or [i for _s, i in plus[:3]]:
            steps.append({"level": "0", "kind": "image", "media_id": iid})
        for scene in await self.stash.performer_scenes(pid, 3):
            steps.append({"level": "win", "kind": "preview", "media_id": scene})
        name = "Auto: %s" % prow["name"]
        row = self.sql.execute("SELECT id FROM stories WHERE source=?", ("auto:%d" % pid,)).fetchone()
        return self.save({"id": row["id"] if row else 0, "name": name, "performer_ids": [pid],
                          "source": "auto:%d" % pid, "steps": [dict(s, sort=i) for i, s in enumerate(steps)]})


def _level_sort(k):
    if k == "lose":
        return -1000
    if k == "win":
        return 1000
    try:
        return int(k)
    except ValueError:
        return 0

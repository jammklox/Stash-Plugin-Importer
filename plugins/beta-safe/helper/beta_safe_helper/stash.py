"""Async access to Stash: GraphQL, media sources and login checks."""

import ssl
import time

import aiohttp

# media kind -> Stash URL of the picture NudeNet looks at
SOURCES = {
    "image": "/image/%d/thumbnail",
    "scene": "/scene/%d/screenshot",
    "performer": "/performer/%d/image",
    "gallery": "/gallery/%d/cover",
    "group_front": "/group/%d/frontimage",
    "group_back": "/group/%d/backimage",
}

_LIST = {
    "image": ("findImages", "image_filter", "ImageFilterType", "images", ""),
    "scene": ("findScenes", "scene_filter", "SceneFilterType", "scenes", ""),
    "performer": ("findPerformers", "performer_filter", "PerformerFilterType", "performers", ""),
    "gallery": ("findGalleries", "gallery_filter", "GalleryFilterType", "galleries", ""),
    "group": ("findGroups", "group_filter", "GroupFilterType", "groups", "back_image_path"),
}


class StashError(Exception):
    pass


class Stash:
    def __init__(self, config):
        self.config = config
        self.base = config.stash_url
        self.session = None
        self._auth_cache = {}
        self._open_login = (0.0, None)

    async def open(self):
        """Create the HTTP session (must run inside the event loop)."""
        ctx = None
        if self.base.startswith("https"):
            ctx = ssl.create_default_context()
            ctx.check_hostname = False
            ctx.verify_mode = ssl.CERT_NONE
        self.session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(limit=64, ssl=ctx if ctx else False),
            auto_decompress=False,
            cookie_jar=aiohttp.DummyCookieJar(),
            timeout=aiohttp.ClientTimeout(total=None, connect=10, sock_read=600),
        )

    async def close(self):
        if self.session is not None:
            await self.session.close()

    def _headers(self):
        h = {"User-Agent": "beta-safe-helper", "Accept-Encoding": "identity"}
        if self.config.api_key:
            h["ApiKey"] = self.config.api_key
        return h

    # --------------------------------------------------------------- graphql
    async def gql(self, query, variables=None, retry=True):
        async with aiohttp.ClientSession(
                connector=aiohttp.TCPConnector(ssl=False), cookie_jar=aiohttp.DummyCookieJar(),
                timeout=aiohttp.ClientTimeout(total=120)) as s:
            async with s.post(self.base + "/graphql", headers=self._headers(), allow_redirects=False,
                              json={"query": query, "variables": variables or {}}) as resp:
                if resp.status in (301, 302, 303, 307, 401) and retry:
                    self.config.reload_api_key()
                    return await self.gql(query, variables, retry=False)
                if resp.status != 200:
                    raise StashError("Stash GraphQL HTTP %d (API key missing? see README)" % resp.status)
                data = await resp.json(content_type=None)
        if data.get("errors"):
            raise StashError("; ".join(e.get("message", "?") for e in data["errors"]))
        return data.get("data") or {}

    async def fetch_source(self, kind, mid, full=False):
        path = "/image/%d/image" % mid if full else SOURCES[kind] % mid
        return await self.fetch_url(path)

    async def fetch_url(self, path_qs, retry=True):
        """GET a Stash URL with the helper's own credentials (never follows the login redirect)."""
        async with self.session.get(self.base + path_qs, headers=self._headers(), allow_redirects=False) as resp:
            if resp.status in (301, 302, 303, 307, 401) and retry:
                await resp.read()
                self.config.reload_api_key()
                return await self.fetch_url(path_qs, retry=False)
            if resp.status in (301, 302, 303, 307, 401):
                raise StashError("Stash wants a login for %s - create an API key in Stash "
                                 "(Settings > Security)" % path_qs)
            if resp.status != 200:
                raise StashError("HTTP %d for %s" % (resp.status, path_qs))
            if resp.headers.get("Content-Encoding"):
                return await _decoded(resp)
            return await resp.read()

    # ----------------------------------------------------------------- auth
    async def authorized(self, request):
        """Ask Stash whether the browser's credentials are valid (cached 60 s)."""
        cookie = request.headers.get("Cookie", "")
        session = request.cookies.get("session", "")
        apikey = request.headers.get("ApiKey", "") or request.query.get("apikey", "")
        if not session and not apikey:
            # no credentials: only fine while Stash itself has no login (checked every 10 s)
            return await self.login_disabled()
        key = (session, apikey)
        now = time.monotonic()
        hit = self._auth_cache.get(key)
        if hit and hit[0] > now:
            return hit[1]
        headers = {"Content-Type": "application/json"}
        if cookie:
            headers["Cookie"] = cookie
        if apikey:
            headers["ApiKey"] = apikey
        ok = False
        try:
            async with self.session.post(self.base + "/graphql", headers=headers,
                                         json={"query": "{ version { version } }"},
                                         allow_redirects=False) as resp:
                ok = resp.status == 200
                await resp.read()
        except aiohttp.ClientError:
            ok = False
        if len(self._auth_cache) > 2000:
            self._auth_cache.clear()
        self._auth_cache[key] = (now + (60 if ok else 5), ok)
        return ok

    async def login_disabled(self):
        """True if Stash answers without any credentials (no username/password set)."""
        now = time.monotonic()
        if self._open_login[1] is not None and self._open_login[0] > now:
            return self._open_login[1]
        try:
            async with self.session.post(self.base + "/graphql", json={"query": "{ version { version } }"},
                                         headers={"Content-Type": "application/json"},
                                         allow_redirects=False) as resp:
                result = resp.status == 200
                await resp.read()
        except aiohttp.ClientError:
            result = False
        self._open_login = (now + 10, result)
        return result

    # --------------------------------------------------------------- listing
    async def list_changed(self, group, since):
        """Yield (kind, id, updated_at) of items updated after `since` (or all)."""
        fn, arg, ftype, field, extra = _LIST[group]
        query = ("query BSList($f: FindFilterType, $c: %s) { %s(filter: $f, %s: $c) "
                 "{ count %s { id updated_at %s } } }" % (ftype, fn, arg, field, extra))
        page = 1
        criteria = {"updated_at": {"value": since, "modifier": "GREATER_THAN"}} if since else {}
        while True:
            data = await self.gql(query, {
                "f": {"page": page, "per_page": 500, "sort": "updated_at", "direction": "ASC"},
                "c": criteria,
            })
            items = (data.get(fn) or {}).get(field) or []
            for item in items:
                mid = int(item["id"])
                if group == "group":
                    yield "group_front", mid, item["updated_at"]
                    if item.get("back_image_path"):
                        yield "group_back", mid, item["updated_at"]
                else:
                    yield group, mid, item["updated_at"]
            if len(items) < 500:
                return
            page += 1


async def _decoded(resp):
    import gzip
    import zlib

    raw = await resp.read()
    enc = resp.headers.get("Content-Encoding", "").lower()
    if enc == "gzip":
        return gzip.decompress(raw)
    if enc == "deflate":
        return zlib.decompress(raw)
    if enc == "br":
        import brotli  # optional

        return brotli.decompress(raw)
    return raw

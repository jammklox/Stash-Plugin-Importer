"""erome.com extractor (album, user, search, explore).

Album markup (2026):
  og:title                          -> title
  <a ... id="user_name">USER</a>    -> uploader
  <a class="album-tag" href="...search?q=a+b">#a b</a>  -> tags
  <div class="media-group"> ... <source src="...mp4" res="720"> -> video
                            ... <div class="img" data-src="...jpg?v=TS"> -> image
Videos need "Referer: https://www.erome.com/", images do not.
"""

import datetime
import re
import time
import urllib.parse

from .base import NotFound, SiteError, clean_text

ROOT = "https://www.erome.com"
SITE = "erome"
PAGE_SIZE = 36

ALBUM_RE = re.compile(r"(?:https?://)?(?:www\.)?erome\.com/a/([A-Za-z0-9]+)", re.I)
SEARCH_RE = re.compile(r"(?:https?://)?(?:www\.)?erome\.com/search/?\?([^#\s]+)", re.I)
EXPLORE_RE = re.compile(r"(?:https?://)?(?:www\.)?erome\.com/explore(?:/([a-z]+))?", re.I)
USER_RE = re.compile(r"(?:https?://)?(?:www\.)?erome\.com/([A-Za-z0-9._-]+)/?(?:\?([^#\s]*))?(?:$|[\s#\"'])", re.I)
RESERVED = {
    "a", "search", "explore", "user", "upload", "login", "register", "logout",
    "terms", "privacy", "dmca", "contact", "faq", "2257", "notifications",
    "messages", "settings", "account", "manage", "tags", "categories",
}


def parse_url(value):
    value = (value or "").strip()
    m = ALBUM_RE.search(value)
    if m:
        return {"type": "album", "id": m.group(1)}
    m = SEARCH_RE.search(value)
    if m:
        query = urllib.parse.parse_qs(m.group(1)).get("q", [""])[0]
        return {"type": "search", "query": query}
    m = EXPLORE_RE.search(value)
    if m:
        return {"type": "explore", "sort": m.group(1) or ""}
    m = USER_RE.search(value)
    if m and m.group(1).lower() not in RESERVED:
        return {"type": "user", "user": m.group(1)}
    return None


def album_url(album_id):
    return "%s/a/%s" % (ROOT, album_id)


def user_url(user):
    return "%s/%s" % (ROOT, urllib.parse.quote(user))


def _get(client, url, referer=ROOT + "/"):
    """GET with the 'Please wait a few moments' check gallery-dl also uses."""
    for _ in range(5):
        page = client.get_text(url, referer=referer)
        if "<title>Please wait a few moments</title>" not in page[:2000]:
            return page
        time.sleep(5)
    raise SiteError("erome keeps showing its 'please wait' page for %s" % url)


def _attr(fragment, pattern):
    m = re.search(pattern, fragment, re.S | re.I)
    return clean_text(m.group(1)) if m else ""


def _media_id(url):
    path = urllib.parse.urlparse(url).path
    name = path.rsplit("/", 1)[-1]
    name = re.sub(r"_\d+p(?=\.)", "", name)
    return name.rsplit(".", 1)[0]


def _ext(url, default):
    path = urllib.parse.urlparse(url).path
    if "." in path.rsplit("/", 1)[-1]:
        return "." + path.rsplit(".", 1)[-1].lower()
    return default


def fetch_album(client, album_id):
    url = album_url(album_id)
    try:
        page = _get(client, url)
    except NotFound:
        raise SiteError("erome album %s was removed or does not exist" % album_id)

    title = _attr(page, r'property="og:title"\s+content="([^"]*)"')
    user = _attr(page, r'href="https://www\.erome\.com/([^"/?#]+)"\s+id="user_name"')
    if not user:
        user = _attr(page, r'id="user_name"[^>]*>([^<]+)<')

    tags = []
    for href, label in re.findall(
            r'class="album-tag"\s+href="[^"]*?[?&]q=([^"&]*)"[^>]*>([^<]*)<', page):
        name = clean_text(label).lstrip("#").strip() or \
            urllib.parse.unquote_plus(href).strip()
        if name and name.casefold() not in [t.casefold() for t in tags]:
            tags.append(name)

    description = _attr(page, r'<p[^>]*class="[^"]*album-description[^"]*"[^>]*>(.*?)</p>')

    items = []
    timestamp = None
    groups = page.split('<div class="media-group"')[1:]
    for index, group in enumerate(groups, 1):
        group = group.split('<div class="media-group"')[0]
        sources = []
        for src, attrs in re.findall(r'<source\s+src="([^"]+)"([^>]*)>', group):
            res = re.search(r"res=['\"]?(\d+)", attrs)
            sources.append((src, int(res.group(1)) if res else 0))
        if sources:
            sources.sort(key=lambda s: s[1], reverse=True)
            media = clean_text(sources[0][0])
            kind = "video"
            thumb = _attr(group, r'poster="([^"]+)"')
            ext = _ext(media, ".mp4")
        else:
            media = _attr(group, r'class="img"\s+data-src="([^"]+)"')
            if not media:
                continue
            kind = "image"
            # small preview (…/thumbs/ID.jpg); the full image is only fetched on import
            head, _, tail = media.rpartition("/")
            thumb = head + "/thumbs/" + tail if head else media
            ext = _ext(media, ".jpg")
        if timestamp is None:
            ts = re.search(r"\?v=(\d{9,})", media) or re.search(r"\?v=(\d{9,})", thumb or "")
            if ts:
                timestamp = int(ts.group(1))
        mid = _media_id(media)
        items.append({
            "key": "erome:%s:%s" % (album_id, mid),
            "kind": kind,
            "num": index,
            "url": media,
            "thumb": thumb,
            "page_url": url,
            "filename": "%02d_%s%s" % (index, mid, ext),
            "referer": ROOT + "/",
        })

    date = None
    if timestamp:
        date = datetime.datetime.fromtimestamp(
            timestamp, datetime.timezone.utc).strftime("%Y-%m-%d")
    return {
        "site": SITE,
        "id": album_id,
        "title": title or album_id,
        "user": user,
        "tags": tags,
        "description": description,
        "date": date,
        "page_url": url,
        "items": items,
        "images": sum(1 for i in items if i["kind"] == "image"),
        "videos": sum(1 for i in items if i["kind"] == "video"),
    }


def _parse_listing(page):
    albums = []
    blocks = re.split(r'<div class="[^"]*\balbum"\s+id="album-', page)[1:]
    for block in blocks:
        m = re.search(r'class="album-link"\s+href="https://www\.erome\.com/a/([A-Za-z0-9]+)"', block)
        if not m:
            continue
        album_id = m.group(1)
        thumb = _attr(block, r'class="album-thumbnail[^"]*"[^>]*?\s(?:data-src|src)="([^"]+)"') or \
            _attr(block, r'<img[^>]*?\s(?:data-src|src)="([^"]+)"')
        albums.append({
            "id": album_id,
            "url": album_url(album_id),
            "title": _attr(block, r'class="album-title"[^>]*>(.*?)</a>') or album_id,
            "user": _attr(block, r'class="album-user"[^>]*>(.*?)</'),
            "thumb": thumb,
            "images": int(_attr(block, r'class="album-images"[^>]*>.*?</svg>\s*([\d,.]+)').replace(",", "").replace(".", "") or 0),
            "videos": int(_attr(block, r'class="album-videos"[^>]*>.*?</svg>\s*([\d,.]+)').replace(",", "").replace(".", "") or 0),
        })
    return albums


def fetch_listing(client, parsed, page=1, reposts=False):
    """Albums of a user page, a search or explore. Returns dict."""
    params = {"page": str(max(1, int(page or 1)))}
    if parsed["type"] == "user":
        url = user_url(parsed["user"])
        if not reposts:
            params["t"] = "posts"
    elif parsed["type"] == "search":
        url = ROOT + "/search"
        params["q"] = parsed["query"]
    else:
        url = ROOT + "/explore" + ("/" + parsed["sort"] if parsed.get("sort") else "")
    full = url + "?" + urllib.parse.urlencode(params)
    try:
        html = _get(client, full)
    except NotFound:
        raise SiteError("erome page not found: %s" % full)
    albums = _parse_listing(html)
    return {
        "site": SITE,
        "type": parsed["type"],
        "label": parsed.get("user") or parsed.get("query") or "explore",
        "page": int(params["page"]),
        "albums": albums,
        "has_more": len(albums) >= PAGE_SIZE,
        "page_url": url,
    }


def iter_user_album_ids(client, user, max_pages=200):
    for page in range(1, max_pages + 1):
        listing = fetch_listing(client, {"type": "user", "user": user}, page)
        for album in listing["albums"]:
            yield album["id"]
        if not listing["has_more"]:
            return


def draft_metadata(album, uploader_as="studio"):
    performers = []
    studio = None
    if album.get("user"):
        if uploader_as == "performer":
            performers.append({"name": album["user"], "aliases": []})
        elif uploader_as == "studio":
            studio = {"name": album["user"]}
    return {
        "site": SITE,
        "title": album["title"],
        "urls": [album["page_url"]],
        "date": album.get("date"),
        "details": album.get("description") or "",
        "performers": performers,
        "studio": studio,
        "tags": [{"name": t} for t in album.get("tags") or []],
        "uploader": album.get("user") or "",
    }

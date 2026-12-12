"""Shared HTTP client (standard library only)."""

import html
import http.cookiejar
import os
import re
import time
import urllib.error
import urllib.request

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/138.0.0.0 Safari/537.36"
)


class SiteError(Exception):
    """A site could not be read (blocked, removed, changed layout ...)."""


class NotFound(SiteError):
    pass


class HttpClient:
    def __init__(self, delay_ms=300, timeout=60, retries=3):
        self.delay = max(0, int(delay_ms or 0)) / 1000.0
        self.timeout = timeout
        self.retries = retries
        self._last = 0.0
        self.cookies = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies)
        )

    def _throttle(self):
        wait = self._last + self.delay - time.time()
        if wait > 0:
            time.sleep(wait)
        self._last = time.time()

    def _request(self, url, referer=None, method="GET", accept=None):
        headers = {
            "User-Agent": USER_AGENT,
            "Accept": accept or "text/html,application/xhtml+xml,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.8",
        }
        if referer:
            headers["Referer"] = referer
        return urllib.request.Request(url, headers=headers, method=method)

    def open(self, url, referer=None, method="GET", accept=None):
        """Open a URL with retries. Raises NotFound for 404/410."""
        last_error = None
        for attempt in range(self.retries + 1):
            self._throttle()
            try:
                return self.opener.open(
                    self._request(url, referer, method, accept),
                    timeout=self.timeout,
                )
            except urllib.error.HTTPError as exc:
                if exc.code in (404, 410):
                    raise NotFound("%s returned %s" % (url, exc.code))
                last_error = exc
                if exc.code not in (403, 429, 500, 502, 503, 504, 520, 522):
                    break
            except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
                last_error = exc
            time.sleep(min(2 ** attempt, 10))
        raise SiteError("Could not load %s: %s" % (url, last_error))

    def get_text(self, url, referer=None):
        with self.open(url, referer) as response:
            raw = response.read()
            charset = response.headers.get_content_charset() or "utf-8"
        return raw.decode(charset, errors="replace")

    def exists(self, url, referer=None):
        """HEAD request; True if the URL serves an image/video."""
        try:
            with self.open(url, referer, method="HEAD", accept="*/*") as response:
                ctype = (response.headers.get("Content-Type") or "").lower()
                return ctype.startswith(("image/", "video/"))
        except NotFound:
            return False

    def download(self, url, destination, referer=None, min_size=512, progress=None):
        """Download to destination via a .part file. Returns dict.

        progress(bytes_written, total_bytes_or_None) is called after every chunk.
        """
        if os.path.exists(destination) and os.path.getsize(destination) >= min_size:
            return {"path": destination, "downloaded": False,
                    "size": os.path.getsize(destination)}
        os.makedirs(os.path.dirname(destination), exist_ok=True)
        temp = destination + ".part"
        try:
            with self.open(url, referer, accept="image/*,video/*,*/*;q=0.8") as response:
                ctype = (response.headers.get("Content-Type") or "").lower()
                if ctype.startswith("text/html"):
                    raise SiteError("%s returned an HTML page instead of media" % url)
                try:
                    total = int(response.headers.get("Content-Length") or 0) or None
                except ValueError:
                    total = None
                written = 0
                with open(temp, "wb") as output:
                    while True:
                        chunk = response.read(256 * 1024)
                        if not chunk:
                            break
                        output.write(chunk)
                        written += len(chunk)
                        if progress:
                            progress(written, total)
            size = os.path.getsize(temp)
            if size < min_size:
                raise SiteError("%s is too small (%d bytes)" % (url, size))
            os.replace(temp, destination)
            return {"path": destination, "downloaded": True, "size": size}
        finally:
            if os.path.exists(temp):
                try:
                    os.remove(temp)
                except OSError:
                    pass


TAG_RE = re.compile(r"<[^>]+>")


def clean_text(value):
    """Strip tags, unescape entities and collapse whitespace."""
    value = TAG_RE.sub(" ", value or "")
    value = html.unescape(value)
    return re.sub(r"\s+", " ", value).strip()


def safe_component(value, max_length=80, fallback="untitled"):
    """Make a string safe as a single path component (Linux + SMB)."""
    value = clean_text(value)
    value = re.sub(r'[<>:"/\\|?*\x00-\x1f]', " ", value)
    value = re.sub(r"\s+", " ", value).strip(" .")
    if len(value) > max_length:
        value = value[:max_length].rstrip(" .")
    return value or fallback

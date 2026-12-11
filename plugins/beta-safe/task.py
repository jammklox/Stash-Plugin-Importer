"""Stash task entry point (raw interface): forwards the task to the Beta Safe helper.

The real work runs inside the helper service; this only starts a helper job
and follows its progress so the Stash job list shows it.
"""

import json
import sys
import time
import urllib.error
import urllib.request

PLUGIN_ID = "beta-safe"


def _get(mapping, key, default=None):
    if not isinstance(mapping, dict):
        return default
    for k, v in mapping.items():
        if str(k).lower() == key.lower():
            return v
    return default


def log(level, msg):
    # Stash plugin log protocol: SOH + level char + STX + message
    sys.stderr.write("\x01%s\x02%s\n" % (level, msg))
    sys.stderr.flush()


def progress(p):
    log("p", str(max(0.0, min(1.0, p))))


class Conn:
    def __init__(self, server_connection):
        conn = dict(server_connection or {})
        scheme = str(_get(conn, "Scheme", "http") or "http").lower()
        port = int(_get(conn, "Port", 9999) or 9999)
        self.stash = "%s://127.0.0.1:%d" % (scheme, port)
        self.headers = {"Content-Type": "application/json", "User-Agent": "beta-safe-task"}
        cookie = _get(conn, "SessionCookie")
        value = _get(cookie, "Value") if isinstance(cookie, dict) else cookie
        if value:
            self.headers["Cookie"] = "session=" + str(value)
        api_key = _get(conn, "ApiKey")
        if api_key:
            self.headers["ApiKey"] = str(api_key)

    def request(self, url, body=None, method=None):
        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(url, data=data, headers=self.headers, method=method)
        import ssl
        ctx = ssl._create_unverified_context() if url.startswith("https") else None
        with urllib.request.urlopen(req, timeout=60, context=ctx) as resp:
            return json.loads(resp.read().decode("utf-8") or "null")

    def helper_port(self):
        try:
            data = self.request(self.stash + "/graphql", {
                "query": "query($ids: [ID!]) { configuration { plugins(include: $ids) } }",
                "variables": {"ids": [PLUGIN_ID]}})
            conf = (((data or {}).get("data") or {}).get("configuration") or {}).get("plugins") or {}
            port = int(float((conf.get(PLUGIN_ID) or {}).get("helperPort") or 0))
            return port or 9998
        except Exception:  # noqa: BLE001
            return 9998


def main():
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    args = payload.get("args") or {}
    mode = args.get("mode") or "detect_new"
    conn = Conn(payload.get("server_connection"))
    helper = "http://127.0.0.1:%d/beta-safe-api/" % conn.helper_port()

    try:
        started = conn.request(helper + "jobs/" + mode, {})
    except urllib.error.HTTPError as exc:
        return {"error": "Beta Safe helper refused the job: HTTP %d %s" % (exc.code, exc.read()[:200])}
    except (urllib.error.URLError, OSError) as exc:
        return {"error": "Beta Safe helper is not running (%s). Install it once with: "
                         "sudo bash <stash config dir>/plugins/beta-safe/setup.sh" % exc}
    log("i", "Beta Safe: %s %s" % (mode, started.get("state")))

    # follow the helper job so the Stash job list shows progress
    deadline = time.time() + 6 * 3600
    job = {}
    while time.time() < deadline:
        time.sleep(2)
        try:
            status = conn.request(helper + "status")
        except Exception:  # noqa: BLE001
            break
        job = (status.get("jobs") or {}).get(mode) or {}
        if job.get("total"):
            progress(job.get("done", 0) / float(job["total"]))
        if job.get("state") != "running":
            break
    if job.get("state") == "failed":
        return {"error": "Beta Safe %s failed: %s" % (mode, job.get("error"))}
    msg = "Beta Safe %s: %s (%s items)" % (mode, job.get("state", "started"), job.get("done", "?"))
    if mode in ("detect_new", "detect_all", "redetect_all"):
        msg += " - detection continues in the background of the helper, see the Beta Safe page."
    log("i", msg)
    return {"output": msg}


if __name__ == "__main__":
    try:
        result = main()
    except Exception as exc:  # noqa: BLE001
        result = {"error": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(result))

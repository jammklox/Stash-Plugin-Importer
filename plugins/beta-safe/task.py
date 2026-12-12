"""Stash task entry point (raw interface): forwards the task to the Beta Safe helper.

The real work runs inside the helper service; this only starts a helper job
and follows its progress so the Stash job list shows it.
"""

import json
import signal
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

    def plugin_settings(self):
        try:
            data = self.request(self.stash + "/graphql", {
                "query": "query($ids: [ID!]) { configuration { plugins(include: $ids) } }",
                "variables": {"ids": [PLUGIN_ID]}})
            conf = (((data or {}).get("data") or {}).get("configuration") or {}).get("plugins") or {}
            return conf.get(PLUGIN_ID) or {}
        except Exception:  # noqa: BLE001
            return {}


# jobs that work on a limited batch and stop when the Stash task is stopped
BATCH = ("detect_batch", "detect_candidates", "prerender")
STOP = {"flag": False}


def _on_stop(_signum, _frame):
    STOP["flag"] = True


def main():
    raw = sys.stdin.read()
    payload = json.loads(raw) if raw.strip() else {}
    args = payload.get("args") or {}
    mode = args.get("mode") or "detect_new"
    conn = Conn(payload.get("server_connection"))
    settings = conn.plugin_settings()
    port = int(float(settings.get("helperPort") or 0)) or 9998
    limit = int(float(settings.get("batchSize") or 0))
    helper = "http://127.0.0.1:%d/beta-safe-api/" % port

    for sig in (signal.SIGTERM, signal.SIGINT):
        try:
            signal.signal(sig, _on_stop)
        except (ValueError, OSError):
            pass

    try:
        started = conn.request(helper + "jobs/" + mode, {"limit": limit, "task": mode in BATCH})
    except urllib.error.HTTPError as exc:
        return {"error": "Beta Safe helper refused the job: HTTP %d %s" % (exc.code, exc.read()[:200])}
    except (urllib.error.URLError, OSError) as exc:
        return {"error": "Beta Safe helper is not running (%s). Install it once with: "
                         "sudo bash <stash config dir>/plugins/beta-safe/setup.sh" % exc}
    if mode == "stop":
        msg = "Beta Safe: stopped %s, %s item(s) back in the backlog" % (
            ", ".join(started.get("jobs") or []) or "nothing running", started.get("requeued", 0))
        log("i", msg)
        return {"output": msg}
    log("i", "Beta Safe: %s %s%s" % (mode, started.get("state"),
                                     " (batch size %d)" % limit if mode in BATCH and limit else ""))

    # follow the helper job so the Stash job list shows progress; batch jobs get a heartbeat,
    # and when Stash stops this task the heartbeat stops and the helper cancels the batch
    job = {}
    deadline = time.time() + (7 * 24 * 3600 if mode in BATCH else 6 * 3600)
    while time.time() < deadline and not STOP["flag"]:
        time.sleep(2)
        try:
            if mode in BATCH:
                job = conn.request(helper + "jobs/%s/ping" % mode, {}).get("job") or {}
            else:
                job = (conn.request(helper + "status").get("jobs") or {}).get(mode) or {}
        except Exception:  # noqa: BLE001
            break
        if job.get("total"):
            progress(job.get("done", 0) / float(job["total"]))
        if job.get("state") != "running":
            break
    if STOP["flag"] and mode in BATCH:
        try:
            conn.request(helper + "jobs/stop", {})
        except Exception:  # noqa: BLE001
            pass
        return {"output": "Beta Safe %s stopped" % mode}
    if job.get("state") == "failed":
        return {"error": "Beta Safe %s failed: %s" % (mode, job.get("error"))}
    if job.get("total"):
        count = "%s of %s items" % (job.get("done", "?"), job["total"])
    else:
        count = "%s items" % job.get("done", "?")
    msg = "Beta Safe %s: %s (%s)" % (mode, job.get("state", "started"), count)
    if job.get("rate"):
        msg += ", %.2f items/s" % job["rate"]
    if job.get("backlog") is not None:
        msg += ", %s still in the backlog" % job["backlog"]
    if mode in ("detect_new", "detect_all", "redetect_all"):
        msg += " - run 'Detect next batch' to work through the backlog."
    log("i", msg)
    return {"output": msg}


if __name__ == "__main__":
    try:
        result = main()
    except Exception as exc:  # noqa: BLE001
        result = {"error": "%s: %s" % (type(exc).__name__, exc)}
    print(json.dumps(result))

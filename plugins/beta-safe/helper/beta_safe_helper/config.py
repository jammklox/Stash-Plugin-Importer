"""Bootstrap configuration from environment + the Stash config.yml.

Everything the user can change at runtime lives in the database (settings
table, edited through the plugin UI). This module only answers: where is the
data, which port do we listen on, how do we reach Stash.
"""

import os
import re

PLUGIN_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MANIFEST = os.path.join(PLUGIN_DIR, "beta-safe.yml")


def read_version(path=MANIFEST):
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"^version:\s*['\"]?([^'\"\s]+)", line)
                if m:
                    return m.group(1)
    except OSError:
        pass
    return "0"


def _top_level_yaml(path):
    """Very small reader for the top-level scalar keys of Stash's config.yml."""
    values = {}
    try:
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                m = re.match(r"^([A-Za-z0-9_]+):\s*(.*?)\s*$", line)
                if not m:
                    continue
                value = m.group(2)
                if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
                    value = value[1:-1]
                values[m.group(1)] = value
    except OSError:
        pass
    return values


class Config:
    def __init__(self):
        env = os.environ
        self.data_dir = env.get("BETA_SAFE_DATA") or os.path.expanduser("~/.local/share/beta-safe")
        self.port = int(env.get("BETA_SAFE_PORT") or 9998)
        self.bind = env.get("BETA_SAFE_BIND") or "0.0.0.0"
        self.stash_config = env.get("BETA_SAFE_STASH_CONFIG") or self._guess_stash_config()
        yml = _top_level_yaml(self.stash_config) if self.stash_config else {}

        url = env.get("BETA_SAFE_STASH_URL")
        if not url:
            host = yml.get("host") or "127.0.0.1"
            if host in ("0.0.0.0", "::", "[::]", ""):
                host = "127.0.0.1"
            port = yml.get("port") or "9999"
            conf_dir = os.path.dirname(self.stash_config) if self.stash_config else ""
            tls = bool(conf_dir) and os.path.exists(os.path.join(conf_dir, "stash.crt")) \
                and os.path.exists(os.path.join(conf_dir, "stash.key"))
            url = "%s://%s:%s" % ("https" if tls else "http", host, port)
        self.stash_url = url.rstrip("/")
        self.api_key = env.get("BETA_SAFE_API_KEY") or yml.get("api_key") or ""

        self.cache_dir = os.path.join(self.data_dir, "cache")
        self.model_dir = os.path.join(self.data_dir, "models")
        self.db_path = os.path.join(self.data_dir, "beta-safe.db")
        for d in (self.data_dir, self.cache_dir, self.model_dir):
            os.makedirs(d, exist_ok=True)

    @staticmethod
    def _guess_stash_config():
        # plugins live in <config dir>/plugins/<id>/
        candidates = [
            os.path.join(os.path.dirname(os.path.dirname(PLUGIN_DIR)), "config.yml"),
            os.path.expanduser("~/.stash/config.yml"),
        ]
        for c in candidates:
            if os.path.exists(c):
                return c
        return ""

    def reload_api_key(self):
        """The user may create an API key after the helper started."""
        if os.environ.get("BETA_SAFE_API_KEY") or not self.stash_config:
            return
        key = _top_level_yaml(self.stash_config).get("api_key") or ""
        self.api_key = key

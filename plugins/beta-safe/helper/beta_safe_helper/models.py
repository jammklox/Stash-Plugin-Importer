"""Get the NudeNet v3 ONNX models (MIT licensed) on first use.

320n comes from the `nudenet` wheel on PyPI (bundled there). 640m is only
published as a GitHub release asset; if that download is not possible, put
640m.onnx into <data>/models/ by hand.
"""

import glob
import logging
import os
import subprocess
import sys
import tempfile
import urllib.request
import zipfile

log = logging.getLogger("beta-safe")

RELEASE = "https://github.com/notAI-tech/NudeNet/releases/download/v3.4-weights/%s.onnx"
WHEEL = "nudenet==3.4.2"
MODELS = ("320n", "640m")


def model_path(model_dir, name):
    return os.path.join(model_dir, "%s.onnx" % name)


def _valid(path):
    try:
        if os.path.getsize(path) < 1_000_000:
            return False
        with open(path, "rb") as fh:
            head = fh.read(64).lstrip()
        return not head.startswith(b"<")          # an HTML login/error page is not a model
    except OSError:
        return False


def _from_wheel(tmp):
    with tempfile.TemporaryDirectory() as td:
        subprocess.run([sys.executable, "-m", "pip", "download", "--no-deps", "-q",
                        "--disable-pip-version-check", "-d", td, WHEEL], check=True, timeout=600)
        wheel = glob.glob(os.path.join(td, "*.whl"))[0]
        with zipfile.ZipFile(wheel) as z, open(tmp, "wb") as fh:
            fh.write(z.read("nudenet/320n.onnx"))


def _from_release(name, tmp):
    req = urllib.request.Request(RELEASE % name, headers={"User-Agent": "beta-safe"})
    with urllib.request.urlopen(req, timeout=300) as resp, open(tmp, "wb") as fh:
        while True:
            chunk = resp.read(1 << 20)
            if not chunk:
                break
            fh.write(chunk)


def ensure_model(model_dir, name):
    if name not in MODELS:
        name = "320n"
    path = model_path(model_dir, name)
    if _valid(path):
        return path
    tmp = path + ".part"
    sources = [_from_wheel] if name == "320n" else []
    sources.append(lambda t: _from_release(name, t))
    errors = []
    for source in sources:
        try:
            log.info("getting NudeNet model %s", name)
            source(tmp)
            if _valid(tmp):
                os.replace(tmp, path)
                return path
            errors.append("downloaded file is not a model")
        except Exception as exc:  # noqa: BLE001
            errors.append(str(exc))
        finally:
            if os.path.exists(tmp):
                os.remove(tmp)
    raise RuntimeError("NudeNet model %s not available (%s). Put %s.onnx into %s by hand."
                       % (name, "; ".join(errors), name, model_dir))

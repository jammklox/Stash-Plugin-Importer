"""python -m beta_safe_helper [--prepare]"""

import argparse
import logging
import sys

from aiohttp import web

from . import models
from .config import Config, read_version
from .db import DB
from .engine import Engine
from .game import GameManager
from .quiz_index import QuizIndex
from .server import Server
from .stash import Stash
from .story import StoryManager


def main():
    parser = argparse.ArgumentParser(prog="beta_safe_helper")
    parser.add_argument("--prepare", action="store_true", help="download the model and exit")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, stream=sys.stderr,
                        format="%(levelname)s %(name)s: %(message)s")
    log = logging.getLogger("beta-safe")
    config = Config()
    db = DB(config.db_path)
    if args.prepare:
        # 320n always works (PyPI wheel); 640m only if it can be fetched or was copied by hand
        path = models.ensure_model(config.model_dir, "320n")
        log.info("model ready: %s", path)
        want = db.settings()["model"]
        if want != "320n":
            try:
                log.info("model ready: %s", models.ensure_model(config.model_dir, want))
            except Exception as exc:  # noqa: BLE001
                log.warning("%s - Beta Safe uses 320n until %s.onnx is in %s", exc, want, config.model_dir)
        return
    log.info("Beta Safe helper %s on %s:%d -> Stash %s (api key: %s)", read_version(), config.bind,
             config.port, config.stash_url, "yes" if config.api_key else "no")
    stash = Stash(config)
    engine = Engine(config, db, stash)
    index = QuizIndex(db, stash)
    engine.index = index
    game = GameManager(config, db, stash, engine, index)
    StoryManager(db, stash, engine, game)
    server = Server(config, db, stash, engine, game)
    web.run_app(server.app(), host=config.bind, port=config.port, print=None, access_log=None,
                handle_signals=True, shutdown_timeout=5)


if __name__ == "__main__":
    main()

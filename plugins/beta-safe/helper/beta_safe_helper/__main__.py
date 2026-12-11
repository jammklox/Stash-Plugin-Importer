"""python -m beta_safe_helper [--prepare]"""

import argparse
import logging
import sys

from aiohttp import web

from . import models
from .config import Config, read_version
from .db import DB
from .engine import Engine
from .server import Server
from .stash import Stash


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
        path = models.ensure_model(config.model_dir, db.settings()["model"])
        log.info("model ready: %s", path)
        return
    log.info("Beta Safe helper %s on %s:%d -> Stash %s (api key: %s)", read_version(), config.bind,
             config.port, config.stash_url, "yes" if config.api_key else "no")
    stash = Stash(config)
    engine = Engine(config, db, stash)
    server = Server(config, db, stash, engine)
    web.run_app(server.app(), host=config.bind, port=config.port, print=None, access_log=None,
                handle_signals=True, shutdown_timeout=5)


if __name__ == "__main__":
    main()

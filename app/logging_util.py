# -*- coding: utf-8 -*-
"""日志：按天切割，保留30天。"""
import logging
from logging.handlers import TimedRotatingFileHandler

import config

_logger = logging.getLogger("decision")
if not _logger.handlers:
    _logger.setLevel(logging.INFO)
    fmt = logging.Formatter("%(asctime)s [%(levelname)s] %(message)s")
    fh = TimedRotatingFileHandler(
        config.LOG_DIR / "app.log", when="midnight", backupCount=30, encoding="utf-8"
    )
    fh.setFormatter(fmt)
    _logger.addHandler(fh)
    sh = logging.StreamHandler()
    sh.setFormatter(fmt)
    _logger.addHandler(sh)


def get_logger():
    return _logger

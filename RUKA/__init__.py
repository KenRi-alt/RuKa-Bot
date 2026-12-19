# Ruka-Bot - Telegram Group Management Bot
# Copyright (C) 2023-2025 Ishikki Akabane <https://github.com/ishikki-akabane>
# Modified & Upgraded by Kenny (https://t.me/Nocis_creed) & Raven (https://t.me/dont_try_to_copy_mee)
#
# This file is part of Ruka-Bot (GNU AGPL v3.0 - https://www.gnu.org/licenses/).

import os
import time
import logging
from logging.handlers import RotatingFileHandler

LOG_FILE = "/tmp/ruka_logs.txt"
try:
    os.remove(LOG_FILE)
except OSError:
    pass

FORMAT = "[RUKA] %(message)s"
logging.basicConfig(
    handlers=[
        RotatingFileHandler(LOG_FILE, maxBytes=2 * 1024 * 1024, backupCount=1, encoding="utf-8"),
        logging.StreamHandler(),
    ],
    level=logging.INFO,
    format=FORMAT,
    datefmt="[%X]",
)

LOGGER = logging.getLogger("RUKA")
START_TIME = time.time()

from .config import CONFIG_CLASS

CONFIG = CONFIG_CLASS()

LOGGER.info("====================X======================")
LOGGER.info("|             MADE BY KENNY               |")
LOGGER.info("|           CO-CREATOR: RAVEN             |")
LOGGER.info("====================X======================")
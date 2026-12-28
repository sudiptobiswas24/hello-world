import os

from config.settings import *  # noqa: F401,F403

DATABASES["default"]["NAME"] = os.environ["SQ_SQLITE"]  # noqa: F405

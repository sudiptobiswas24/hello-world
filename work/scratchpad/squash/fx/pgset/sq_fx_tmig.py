from config.settings import *  # noqa: F401,F403
from config.settings import DATABASES

DATABASES["default"]["TEST"] = {"NAME": "sq_fx_tmig"}

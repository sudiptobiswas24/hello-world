# Scratch settings: the project's, with every app's migrations switched off, so `migrate --run-syncdb`
# builds each table straight from the models (what a fresh makemigrations would describe).
from config.settings import *  # noqa: F401,F403
from config.settings import INSTALLED_APPS

MIGRATION_MODULES = {label.split(".")[-1]: None for label in INSTALLED_APPS}

"""Run tests_fresh_build's checks against an already-built database (sq_fb, a copy of sq_new), to prove the
test's own logic before the long run. Usage (from the tree): DATABASE_URL=postgres://erp:erp@localhost:5432/sq_fb
.venv/bin/python fb_harness.py"""
import os, sys, unittest
sys.path.insert(0, os.getcwd())
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.db import connection
from django.db.backends.postgresql.base import DatabaseWrapper
from apps.web import tests_fresh_build as t


class OnTheCopy(t.AFreshDatabaseIsTheModelsAndWhatOnlyTheHistoryMakesTests):
    def setUp(self):
        self.owner = connection.settings_dict
        self.name, self.role, self.password = "sq_fb", "sq_app", "sq_app_pw"
        self.fresh = DatabaseWrapper({**self.owner, "NAME": self.name}, alias="fresh_build")
        self.addCleanup(self.fresh.close)
        self.calls = []

    def manage(self, *args):
        if args == ("migrate", "--noinput"):
            return 0, "built already (sq_new's copy)"
        return super().manage(*args)


suite = unittest.TestSuite([OnTheCopy("test_built_as_the_plant_builds_it")])
result = unittest.TextTestRunner(verbosity=2).run(suite)
sys.exit(not result.wasSuccessful())

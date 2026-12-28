import os, sys
sys.path.insert(0, os.getcwd())
os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
import django
django.setup()
from django.test.runner import DiscoverRunner
suite = DiscoverRunner(verbosity=0).build_suite(["apps"])
failed = [t for t in suite if type(t).__name__ in ("_FailedTest", "ModuleImportFailure")]
print("tests discovered:", suite.countTestCases(), "import failures:", len(failed))
for t in failed:
    print(" ", t.id(), str(getattr(t, "_exception", ""))[:300])

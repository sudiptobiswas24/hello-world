import os, sys, collections
sys.path.insert(0, ".")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.test.runner import DiscoverRunner
suite = DiscoverRunner(tags=["migration"], verbosity=0).build_suite(["apps"])
by = collections.Counter()
for t in suite:
    by[t.id().rsplit(".", 1)[0]] += 1
for k in sorted(by):
    print(by[k], k)
print("classes", len(by), "tests", sum(by.values()))

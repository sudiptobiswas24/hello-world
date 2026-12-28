import os, importlib
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.apps import apps
from django.contrib.auth.management import _get_all_permissions
g38 = importlib.import_module("apps.core.migrations.0038_guarded_rights_seeded").GUARDED
g55 = importlib.import_module("apps.core.migrations.0055_guarded_rights_added").GUARDED
from apps.core.management.commands.setup_roles import SECOND_FACTOR
union = g38 + g55
print("0038:", len(g38), "0055:", len(g55), "union:", len(union), "SECOND_FACTOR:", len(SECOND_FACTOR))
seeded = {f"{a}.{c}" for a, _m, c, _n in union}
print("SECOND_FACTOR - seeded:", sorted(set(SECOND_FACTOR) - seeded), " seeded - SECOND_FACTOR:", sorted(seeded - set(SECOND_FACTOR)))
for a, m, c, n in union:
    model = apps.get_model(a, m)
    current = dict(_get_all_permissions(model._meta)).get(c)
    flag = "same" if current == n else f"DIFFERS: model says {current!r}"
    print(f"  {a}.{m}.{c}: {flag}")
from apps.core.models import DocumentNumbering
print("DocumentNumbering.ROW =", DocumentNumbering.ROW)
from apps.purchasing.imports import CustomsValuationDefault as C
for f in ("freight_percent", "insurance_percent", "citation", "valid_from", "confirmed"):
    fld = C._meta.get_field(f)
    print(" ", f, type(fld).__name__, getattr(fld, "max_digits", None), getattr(fld, "decimal_places", None), getattr(fld, "max_length", None))
cit = importlib.import_module("apps.purchasing.migrations.0087_customs_valuation_defaults").CITATION
print("CITATION length", len(cit))

"""Read-only: Company fields and statutory FigureKinds that audit_invariants counts as read only because a
migration file mentions them (all_code includes migrations)."""
import os, re, sys
sys.path.insert(0, ".")
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from pathlib import Path
from django.apps import apps
from django.db import models
OUR_APPS = ("core", "accounting", "inventory", "sales", "purchasing", "hr", "assets", "manufacturing", "quality", "planning", "gst")
def text(with_mig):
    out = []
    for label in OUR_APPS:
        for p in (Path("apps") / label).rglob("*.py"):
            if "test" in p.name or (not with_mig and "migrations" in p.parts):
                continue
            out.append(p.read_text(encoding="utf-8"))
    return "\n".join(out)
w, wo = text(True), text(False)
company = apps.get_model("core", "Company")
for f in company._meta.get_fields():
    if not isinstance(f, models.Field) or f.auto_created or f.name in ("id", "name", "created_at", "updated_at"):
        continue
    pat = rf"\.{re.escape(f.name)}(_id)?\b"
    a, b = len(re.findall(pat, w)), len(re.findall(pat, wo))
    if a and not b:
        print("Company field read only in migrations:", f.name, a)
from apps.hr.statutory import FigureKind
for kind in FigureKind:
    pat = rf"FigureKind\.{kind.name}\b"
    a, b = len(re.findall(pat, w)), len(re.findall(pat, wo))
    if a != b:
        print("FigureKind mentioned in migrations:", kind.name, a, b)
print("done")

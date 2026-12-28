"""Enumerate every operation in every project migration that the autodetector would not regenerate as-is.
Prints JSON lines: app, migration, op index, op class, detail. Read-only: MigrationLoader with no connection."""
import os, sys, json, inspect
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.db import migrations, models
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.operations.base import Operation
from django.conf import settings

loader = MigrationLoader(None, ignore_no_migrations=True)
PROJECT = {a.split(".")[-1] for a in settings.INSTALLED_APPS if a.startswith("apps.")}
STANDARD = {
    "CreateModel", "DeleteModel", "AddField", "RemoveField", "AlterField", "RenameField", "RenameModel",
    "AlterModelOptions", "AlterUniqueTogether", "AlterIndexTogether", "AlterModelManagers", "AddIndex", "RemoveIndex",
    "RenameIndex", "AddConstraint", "RemoveConstraint", "AlterOrderWithRespectTo", "AlterModelTable",
    "AlterModelTableComment", "AlterConstraint",
}
rows = []
for (app, name), mig in sorted(loader.disk_migrations.items()):
    if app not in PROJECT:
        continue
    for i, op in enumerate(mig.operations):
        cls = type(op).__name__
        detail = None
        if isinstance(op, migrations.RunPython):
            f = op.code
            detail = {"code": f"{f.__module__}.{f.__qualname__}",
                      "reverse": (f"{op.reverse_code.__module__}.{op.reverse_code.__qualname__}" if op.reverse_code else None),
                      "elidable": op.elidable, "hints": op.hints}
        elif isinstance(op, migrations.RunSQL):
            detail = {"sql": str(op.sql)[:200]}
        elif cls not in STANDARD:
            detail = {"custom": cls, "module": type(op).__module__}
        elif isinstance(op, migrations.AddIndex):
            ix = op.index
            if type(ix) is not models.Index or ix.expressions or ix.opclasses or ix.condition or ix.include \
                    or getattr(ix, "db_tablespace", None):
                detail = {"index": repr(ix)}
        elif isinstance(op, migrations.CreateModel):
            o = op.options
            special = {k: o[k] for k in ("managed", "db_table", "db_table_comment", "proxy", "db_tablespace") if k in o}
            if special:
                detail = {"options": special}
            for fname, field in op.fields:
                for attr in ("db_comment", "db_collation", "db_tablespace"):
                    if getattr(field, attr, None):
                        detail = (detail or {}); detail.setdefault("fields", []).append((fname, attr, getattr(field, attr)))
        elif isinstance(op, (migrations.AddField, migrations.AlterField)):
            field = op.field
            for attr in ("db_comment", "db_collation", "db_tablespace"):
                if getattr(field, attr, None):
                    detail = {"field": (op.name, attr, getattr(field, attr))}
        elif isinstance(op, (migrations.AlterModelTable, migrations.AlterModelTableComment)):
            detail = {"table": repr(op)}
        elif isinstance(op, migrations.AlterModelOptions):
            pass
        if detail is not None:
            rows.append({"app": app, "migration": name, "op": i, "class": cls, **detail})
for r in rows:
    print(json.dumps(r))
print("TOTAL", len(rows), file=sys.stderr)

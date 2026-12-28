"""Does the old history's final state equal the models? (makemigrations --check, no database.)"""
import os
os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")
import django
django.setup()
from django.apps import apps
from django.db.migrations.autodetector import MigrationAutodetector
from django.db.migrations.loader import MigrationLoader
from django.db.migrations.questioner import NonInteractiveMigrationQuestioner
from django.db.migrations.state import ProjectState
loader = MigrationLoader(None, ignore_no_migrations=True)
changes = MigrationAutodetector(loader.project_state(), ProjectState.from_apps(apps),
                                NonInteractiveMigrationQuestioner(specified_apps=None, dry_run=True)).changes(graph=loader.graph)
print("changes:", {app: [str(op) for m in ms for op in m.operations] for app, ms in changes.items()} or "none")
# Unmanaged / custom-table / comment models in the current models
for m in apps.get_models():
    o = m._meta
    if o.app_label not in {"accounting","assets","core","gst","hr","inventory","manufacturing","planning","purchasing","quality","sales","web"}:
        continue
    default_table = f"{o.app_label}_{o.model_name}"
    notes = []
    if not o.managed: notes.append("managed=False")
    if o.proxy: notes.append("proxy")
    if o.db_table != default_table: notes.append(f"db_table={o.db_table}")
    if getattr(o, "db_table_comment", None): notes.append("db_table_comment")
    if o.db_tablespace: notes.append("db_tablespace")
    for f in o.local_fields:
        for a in ("db_comment", "db_collation", "db_tablespace"):
            if getattr(f, a, None): notes.append(f"{f.name}.{a}={getattr(f, a)}")
        if getattr(f, "db_default", None) is not None and type(f.db_default).__name__ != "NOT_PROVIDED":
            pass
    if notes:
        print(o.label, notes)
# Expression-based or conditional indexes/constraints in Meta (regenerated, listed for completeness)
n_expr_c = n_cond_c = n_expr_i = n_cond_i = 0
for m in apps.get_models():
    for c in m._meta.constraints:
        if getattr(c, "expressions", None): n_expr_c += 1
        if getattr(c, "condition", None) is not None: n_cond_c += 1
    for i in m._meta.indexes:
        if i.expressions: n_expr_i += 1
        if i.condition is not None: n_cond_i += 1
print("Meta: expression constraints", n_expr_c, "conditional constraints", n_cond_c, "expression indexes", n_expr_i, "conditional indexes", n_cond_i)

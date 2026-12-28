"""
Survey of every special operation in the project's migration history, checked against a classification.

Re-runnable, read-only: loads the migration graph from disk with no database connection (MigrationLoader(None)),
reads source files, writes nothing unless --markdown is given. Run from a worktree root:

    PYTHONPATH=. .venv/bin/python /path/to/survey_ops.py /path/to/classification.json [--markdown OUT.md]

Exit status 0 only when every special operation found is classified and every classified migration file is
byte-for-byte the file that was classified (sha256). Anything else is printed and the exit status is 1:
  - UNCLASSIFIED  a special operation with no entry (a new wave's migration, or an op added to an old file);
  - CHANGED       a classified migration file whose content changed since it was read: read it again;
  - STALE         a classified entry whose operation no longer exists at that index;
  - HELPER        a non-migration module inside a migrations package with no entry;
  - HOOK          a post_migrate receiver of a project app with no entry (a seed or schema path outside migrations);
  - NAMEREADER    project code (not tests, not migrations) that reads django_migrations, with no entry.

Special, for this survey: RunPython, RunSQL, SeparateDatabaseAndState, any operation class the autodetector does
not emit, AddIndex of anything but a plain Index on fields (opclasses, expressions, condition, include,
tablespace, a subclass such as GinIndex), CreateModel/AddField/AlterField carrying db_comment, db_collation,
db_tablespace, db_table_comment, managed=False or proxy, AlterModelTable(Comment), and any operation whose
deconstruction refers to project code outside a migrations package (a model base, an upload_to, a field class,
a JSON decoder): the last are listed as REGENERATED, since makemigrations writes them again from the models.
"""

import ast
import hashlib
import json
import os
import pathlib
import re
import sys
import weakref

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "config.settings")

import django  # noqa: E402

django.setup()

from django.conf import settings  # noqa: E402
from django.db import migrations, models  # noqa: E402
from django.db.migrations.loader import MigrationLoader  # noqa: E402
from django.db.models.signals import post_migrate  # noqa: E402

CLASSES = {"CARRY-SCHEMA", "CARRY-SEED", "DROP-ROWFIX", "CHECK", "REGENERATED"}
STANDARD = {
    "CreateModel", "DeleteModel", "AddField", "RemoveField", "AlterField", "RenameField", "RenameModel",
    "AlterModelOptions", "AlterUniqueTogether", "AlterIndexTogether", "AlterModelManagers", "AddIndex", "RemoveIndex",
    "RenameIndex", "AddConstraint", "RemoveConstraint", "AlterOrderWithRespectTo", "AlterConstraint",
}
ROOT = pathlib.Path.cwd()
PROJECT = [a for a in settings.INSTALLED_APPS if a.startswith("apps.")]
LABELS = {a.split(".")[-1] for a in PROJECT}


def project_refs(value, seen=None):
    """Dotted names of project objects (apps.*, not in a migrations package) reachable from a deconstruction."""
    # Keyed by id() but holding the object itself: deconstruct() builds temporaries, and an id freed by the
    # garbage collector is reused by the next one, which a set of ids would then skip.
    seen = seen if seen is not None else {}
    found = set()
    if id(value) in seen:
        return found
    seen[id(value)] = value
    if isinstance(value, (list, tuple, set, frozenset)):
        for item in value:
            found |= project_refs(item, seen)
        return found
    if isinstance(value, dict):
        for key, item in value.items():
            found |= project_refs(key, seen) | project_refs(item, seen)
        return found
    if isinstance(value, (str, bytes, int, float, bool, type(None))):
        return found
    module = getattr(value, "__module__", None) or getattr(type(value), "__module__", None) or ""
    target = value if isinstance(value, type) or callable(value) else type(value)
    if module.startswith("apps.") and ".migrations" not in module:
        found.add(f"{module}.{getattr(target, '__qualname__', getattr(target, '__name__', '?'))}")
    if hasattr(value, "deconstruct") and not isinstance(value, type):
        try:
            parts = value.deconstruct()  # (name, args, kwargs), (path, args, kwargs) or (name, path, args, kwargs)
        except TypeError:
            return found
        for part in parts:
            if isinstance(part, str) and part.startswith("apps.") and ".migrations" not in part:
                found.add(part)
        found |= project_refs(list(parts), seen)
    return found


def special(op):
    """(class name, detail) when `op` is special, else None."""
    name = type(op).__name__
    if isinstance(op, migrations.RunPython):
        def dotted(f):
            return f"{f.__module__}.{f.__qualname__}" if f else None
        return name, {"code": dotted(op.code), "reverse": dotted(op.reverse_code), "elidable": op.elidable}
    if isinstance(op, migrations.RunSQL):
        return name, {"sql": str(op.sql)[:300], "reverse_sql": str(op.reverse_sql)[:300]}
    if isinstance(op, migrations.SeparateDatabaseAndState):
        return name, {"database_operations": len(op.database_operations), "state_operations": len(op.state_operations)}
    if name not in STANDARD:
        return name, {"module": type(op).__module__, "note": "not an operation the autodetector emits"}
    if isinstance(op, migrations.AddIndex):
        ix = op.index
        if type(ix) is not models.Index or ix.expressions or ix.opclasses or ix.condition is not None or ix.include \
                or ix.db_tablespace:
            return name, {"index": repr(ix)}
    if isinstance(op, migrations.CreateModel):
        o = op.options
        odd = {k: o[k] for k in ("managed", "db_table_comment", "proxy", "db_tablespace") if k in o}
        if o.get("managed", True) is False or o.get("proxy") or "db_table_comment" in o or "db_tablespace" in o:
            return name, {"options": odd}
        for fname, field in op.fields:
            for attr in ("db_comment", "db_collation", "db_tablespace"):
                if getattr(field, attr, None):
                    return name, {"field": [fname, attr, getattr(field, attr)]}
    if isinstance(op, (migrations.AddField, migrations.AlterField)):
        for attr in ("db_comment", "db_collation", "db_tablespace"):
            if getattr(op.field, attr, None):
                return name, {"field": [op.name, attr, getattr(op.field, attr)]}
    if name in ("AlterModelTable", "AlterModelTableComment"):
        return name, {"op": repr(op)}
    refs = project_refs(op.deconstruct())
    if refs:
        return name, {"refers_to": sorted(refs)}
    return None


def source_signals(path):
    text = path.read_text()
    signals = []
    for label, pattern in (("cursor", r"\bcursor\b"), ("execute", r"\.execute\("), ("vendor", r"connection\.vendor"),
                           ("schema_editor_private", r"schema_editor\._"), ("print", r"\bprint\("),
                           ("raise", r"\braise\b"), ("migration_recorder", r"MigrationRecorder")):
        if re.search(pattern, text):
            signals.append(label)
    imports = []
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ImportFrom) and node.module and (node.level or node.module.startswith("apps.")):
            imports.append(("." * node.level) + node.module)
        elif isinstance(node, ast.Import):
            imports += [a.name for a in node.names if a.name.startswith("apps.")]
    return signals, sorted(set(imports))


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    args = sys.argv[1:]
    if not args:
        sys.exit(__doc__)
    classification = json.loads(pathlib.Path(args[0]).read_text())
    markdown = args[args.index("--markdown") + 1] if "--markdown" in args else None
    ops = classification["operations"]
    problems = []

    loader = MigrationLoader(None, ignore_no_migrations=True)
    found = {}
    files = {}
    for (app, name), mig in sorted(loader.disk_migrations.items()):
        if app not in LABELS:
            continue
        path = pathlib.Path(sys.modules[mig.__module__].__file__)
        files[(app, name)] = path
        for index, op in enumerate(mig.operations):
            hit = special(op)
            if hit:
                found[f"{app}/{name}#{index}"] = (hit[0], hit[1], path)

    for key, (cls, detail, path) in found.items():
        entry = ops.get(key)
        if entry is None:
            signals, imports = source_signals(path)
            problems.append(f"UNCLASSIFIED {key} {cls} {json.dumps(detail, default=str)[:400]} "
                            f"signals={signals} imports={imports}")
            continue
        if entry["class"] not in CLASSES:
            problems.append(f"BADCLASS {key}: {entry['class']!r} is not one of {sorted(CLASSES)}")
        if entry.get("op_class") != cls:
            problems.append(f"STALE {key}: classified as {entry.get('op_class')}, found {cls}")
        if entry.get("sha256") != sha(path):
            problems.append(f"CHANGED {key}: {path.relative_to(ROOT)} differs from the file classified; read it again")
    for key in ops:
        if key not in found:
            problems.append(f"STALE {key}: no such special operation now (renumbered, removed, or squashed away)")

    # Files the source scan flags but no special operation covers (a raw cursor outside any RunPython, say).
    covered = {k.split("#")[0] for k in found}
    for (app, name), path in files.items():
        signals, imports = source_signals(path)
        heavy = [s for s in signals if s in ("cursor", "execute", "vendor", "schema_editor_private", "migration_recorder")]
        if (heavy or imports) and f"{app}/{name}" not in covered:
            problems.append(f"UNCLASSIFIED {app}/{name}: source shows {heavy} imports={imports} with no special op")

    # Non-migration modules inside migrations packages.
    helpers = classification.get("helpers", {})
    for label in sorted(LABELS):
        package = ROOT / "apps" / label / "migrations"
        for path in sorted(package.glob("*.py")):
            if path.name == "__init__.py" or (label, path.stem) in loader.disk_migrations:
                continue
            key = str(path.relative_to(ROOT))
            if key not in helpers:
                problems.append(f"HELPER {key}: a module in a migrations package that is not a migration, unclassified")
            elif helpers[key].get("sha256") != sha(path):
                problems.append(f"CHANGED {key}: helper differs from the one classified")
    for key in helpers:
        if not (ROOT / key).exists():
            problems.append(f"STALE helper {key}: gone")

    # post_migrate receivers that belong to project apps: seed and schema paths outside the migrations.
    hooks = classification.get("post_migrate", {})
    seen_hooks = set()
    for entry in list(post_migrate.receivers):
        func = entry[1]
        if isinstance(func, weakref.ReferenceType):  # weak=True receivers (WeakMethod is a ReferenceType too)
            func = func()
        module = getattr(func, "__module__", "") or ""
        if module.startswith("apps."):
            dotted = f"{module}.{getattr(func, '__qualname__', '?')}"
            seen_hooks.add(dotted)
            if dotted not in hooks:
                problems.append(f"HOOK {dotted}: a post_migrate receiver of the project, unclassified")
    for key in hooks:
        if key not in seen_hooks:
            problems.append(f"STALE hook {key}: no longer connected")

    # Project code that reads migration names at run time.
    readers = classification.get("migration_name_readers", {})
    seen_readers = set()
    for path in sorted((ROOT / "apps").rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        if "/migrations/" in rel or "/tests" in rel or path.name.startswith("tests"):
            continue
        text = path.read_text()
        if re.search(r"MigrationRecorder|django_migrations", text):
            seen_readers.add(rel)
            if rel not in readers:
                problems.append(f"NAMEREADER {rel}: reads the migrations table at run time, unclassified")

    counts = {}
    for key in found:
        if key in ops:
            counts[ops[key]["class"]] = counts.get(ops[key]["class"], 0) + 1
    print(f"migration files: {len(files)}; special operations found: {len(found)}; by class: "
          f"{json.dumps(dict(sorted(counts.items())))}")
    print(f"RunPython ops: {sum(1 for v in found.values() if v[0] == 'RunPython')}; "
          f"files with RunPython: {len({k.split('#')[0] for k, v in found.items() if v[0] == 'RunPython'})}")

    if markdown:
        lines = ["| app | migration | op | op class | class | reason | carry source or literal |",
                 "|---|---|---|---|---|---|---|"]
        for key in sorted(found, key=lambda k: (k.split("/")[0], k.split("/")[1].split("#")[0], int(k.split("#")[1]))):
            app, rest = key.split("/")
            name, index = rest.split("#")
            entry = ops.get(key, {"class": "UNCLASSIFIED", "reason": "", "carry": ""})
            cell = lambda s: str(s).replace("|", "\\|").replace("\n", " ")  # noqa: E731
            lines.append(f"| {app} | {name} | {index} | {found[key][0]} | {entry['class']} | {cell(entry['reason'])} "
                         f"| {cell(entry.get('carry', ''))} |")
        pathlib.Path(markdown).write_text("\n".join(lines) + "\n")
        print(f"table written: {markdown} ({len(lines) - 2} rows)")

    if problems:
        print(f"\n{len(problems)} PROBLEM(S): the classification does not cover this history.", file=sys.stderr)
        for problem in problems:
            print("  " + problem, file=sys.stderr)
        sys.exit(1)
    print("OK: every special operation is classified and every classified file is the one read.")


if __name__ == "__main__":
    main()

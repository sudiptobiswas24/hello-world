"""
Squash every project app's migration history into fresh migrations written from the models (O879).

    .venv/bin/python scripts/squash_migrations.py --check   # read the history against the classification only
    .venv/bin/python scripts/squash_migrations.py           # the squash, on a clean checkout

Re-runnable on a clean checkout of any later tip. In order, stopping at the first refusal with nothing changed:

1. Refuses while the models have a change no migration describes (`makemigrations --check`): the fresh history
   would take it in unseen.
2. Reads the old history from disk (no database) and every special operation in it: RunPython, RunSQL,
   SeparateDatabaseAndState, an operation class the autodetector does not write, a special AddIndex, db_comment /
   db_collation / db_tablespace, managed=False or proxy, AlterModelTable(Comment), and any operation that names
   project code outside a migrations package. Refuses, naming each, anything scripts/squash_classified.py does not
   classify: UNCLASSIFIED (a new wave's operation), CHANGED (a classified file edited since it was read), STALE (a
   classified operation that is no longer there), HELPER (a module in a migrations package), HOOK (a pre- or
   post_migrate receiver of the project), NAMEREADER (project code reading django_migrations), CARRY (a carry-*
   operation the frozen carries do not stand for, or one they stand for twice), FROZEN (a frozen carry that no
   longer says what the history says: the guarded rights, the trigram columns). With --check it stops here.
3. Deletes every old migration file, its __pycache__, and each helper the classification says goes.
4. Runs `makemigrations --name squashed_2026` for every app with a migrations package: 0001_squashed_2026, and
   0002_squashed_2026_links and on where foreign keys between apps force the autodetector to split.
5. Gives each fresh migration `replaces`: the old history of its app split between them, every old name once, so
   a database at the last commit before the squash finds every fresh migration applied and runs nothing (Django
   marks a replacing migration applied when every name it replaces is recorded, and records those names when it
   applies one). The `_special` migration replaces the old files whose operations it carries; the first fresh
   migration the rest but one for each later schema migration, which takes one each.
6. Writes, per app with something carried, 00NN_squashed_2026_special after its last fresh migration, from the
   frozen source in the classification; web's depends on the last fresh migration of every other app.
7. Checks what it wrote: every fresh migration replaces something, the old names exactly once, no fresh name an old
   one, one leaf an app, and `makemigrations --check` clean. Then prints what it did, and the files outside the
   migrations that still name the old history (tests to delete or rewrite in the same change).

A database that stopped part-way through the old history is refused at migrate (apps/core/squash_guard.py): it
first reaches the last commit before the squash (RUNBOOK.md).
"""

import ast
import hashlib
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys
import weakref

ROOT = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

import squash_classified as classified  # noqa: E402

NAME = classified.SQUASH_NAME
STANDARD = {
    "CreateModel", "DeleteModel", "AddField", "RemoveField", "AlterField", "RenameField", "RenameModel",
    "AlterModelOptions", "AlterUniqueTogether", "AlterIndexTogether", "AlterModelManagers", "AddIndex", "RemoveIndex",
    "RenameIndex", "AddConstraint", "RemoveConstraint", "AlterOrderWithRespectTo", "AlterConstraint",
}


def setup_django():
    """Django set up against no database at all: nothing here reads or writes one."""
    os.environ["DJANGO_SETTINGS_MODULE"] = "config.settings"
    for name in ("DATABASE_URL", "DATABASE_OWNER_URL", "ERP_DATABASE_AS_OWNER"):
        os.environ.pop(name, None)
    os.chdir(ROOT)
    from django.conf import settings

    settings.DATABASES = {"default": {"ENGINE": "django.db.backends.dummy"}}
    import django

    django.setup()


def child(*args):
    """This script again in a fresh interpreter (so no migration module read before a deletion is cached)."""
    done = subprocess.run([sys.executable, __file__, "--child", *args], cwd=ROOT, text=True, capture_output=True)
    return done.returncode, done.stdout + done.stderr


def project_labels():
    from django.conf import settings

    return sorted(app.split(".")[-1] for app in settings.INSTALLED_APPS if app.startswith("apps."))


def migrated_labels():
    """The project apps with a migrations package."""
    return [label for label in project_labels() if (ROOT / "apps" / label / "migrations" / "__init__.py").exists()]


# -- 2. the old history, read ----------------------------------------------------------------------------------

def project_refs(value, seen=None):
    """Dotted names of project objects (apps.*, not in a migrations package) reachable from a deconstruction."""
    seen = seen if seen is not None else {}
    found = set()
    if id(value) in seen:
        return found
    seen[id(value)] = value  # held, so an id freed by the collector is not reused under us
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
            parts = value.deconstruct()
        except TypeError:
            return found
        for part in parts:
            if isinstance(part, str) and part.startswith("apps.") and ".migrations" not in part:
                found.add(part)
        found |= project_refs(list(parts), seen)
    return found


def special(op):
    """The operation's class name when it is special (see the docstring), else None."""
    from django.db import migrations, models

    name = type(op).__name__
    if isinstance(op, (migrations.RunPython, migrations.RunSQL, migrations.SeparateDatabaseAndState)):
        return name
    if name not in STANDARD:
        return name
    if isinstance(op, migrations.AddIndex):
        index = op.index
        if type(index) is not models.Index or index.expressions or index.opclasses or index.condition is not None \
                or index.include or index.db_tablespace:
            return name
    if isinstance(op, migrations.CreateModel):
        options = op.options
        if options.get("managed", True) is False or options.get("proxy") or "db_table_comment" in options \
                or "db_tablespace" in options:
            return name
        for _field_name, field in op.fields:
            if any(getattr(field, attr, None) for attr in ("db_comment", "db_collation", "db_tablespace")):
                return name
    if isinstance(op, (migrations.AddField, migrations.AlterField)):
        if any(getattr(op.field, attr, None) for attr in ("db_comment", "db_collation", "db_tablespace")):
            return name
    if name in ("AlterModelTable", "AlterModelTableComment"):
        return name
    if project_refs(op.deconstruct()):
        return name
    return None


HEAVY = {"cursor": r"\bcursor\b", "execute": r"\.execute\(", "vendor": r"connection\.vendor",
         "private schema_editor": r"schema_editor\._", "recorder": r"MigrationRecorder"}


def heavy_signals(text):
    """What a migration's source does around the operations: raw SQL, vendor checks, the recorder, project imports."""
    found = [label for label, pattern in HEAVY.items() if re.search(pattern, text)]
    for node in ast.walk(ast.parse(text)):
        if isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("apps."):
            found.append(f"import {node.module}")
        elif isinstance(node, ast.Import):
            found += [f"import {alias.name}" for alias in node.names if alias.name.startswith("apps.")]
    return found


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def receivers(signal):
    found = set()
    for entry in list(signal.receivers):
        func = entry[1]
        if isinstance(func, weakref.ReferenceType):
            func = func()
        module = getattr(func, "__module__", "") or ""
        if module.startswith("apps."):
            found.add(f"{module}.{getattr(func, '__qualname__', '?')}")
    return found


def trigram_columns(op):
    """The (table, column) pairs a trigram_indexes() operation indexes, read off its closure."""
    for cell in op.code.__closure__ or ():
        value = cell.cell_contents
        if isinstance(value, tuple) and all(isinstance(pair, tuple) and len(pair) == 2 for pair in value):
            return list(value)
    return None


def read_history():
    """Everything the squash needs to know of the old history, and the problems that stop it."""
    from django.db.migrations.loader import MigrationLoader
    from django.db.models.signals import post_migrate, pre_migrate

    labels = migrated_labels()
    loader = MigrationLoader(None, ignore_no_migrations=True)
    problems, found, files, old = [], {}, {}, {}
    for (app, name), migration in sorted(loader.disk_migrations.items()):
        if app not in labels:
            continue
        old.setdefault(app, []).append(name)
        path = pathlib.Path(sys.modules[migration.__module__].__file__)
        files[(app, name)] = path
        for index, op in enumerate(migration.operations):
            kind = special(op)
            if kind:
                found[f"{app}/{name}#{index}"] = (kind, op, path)
    for key, (kind, op, path) in found.items():
        entry = classified.OPERATIONS.get(key)
        if entry is None:
            problems.append(f"UNCLASSIFIED {key}: {kind} {path.relative_to(ROOT)} {heavy_signals(path.read_text())}")
            continue
        if entry[0] not in classified.VERDICTS:
            problems.append(f"BADVERDICT {key}: {entry[0]!r} is not one of {classified.VERDICTS}")
        if classified.FILES.get(key.split("#")[0]) != sha(path):
            problems.append(f"CHANGED {key}: {path.relative_to(ROOT)} is not the file classified; read it again")
    for key in classified.OPERATIONS:
        if key not in found:
            problems.append(f"STALE {key}: no such special operation now (renumbered, removed or squashed away)")
    covered = {key.split("#")[0] for key in found}
    for (app, name), path in files.items():
        signals = heavy_signals(path.read_text())
        if signals and f"{app}/{name}" not in covered:
            problems.append(f"UNCLASSIFIED {app}/{name}: the source shows {signals} and no special operation")
    for label in labels:
        for path in sorted((ROOT / "apps" / label / "migrations").glob("*.py")):
            if path.name == "__init__.py" or (label, path.stem) in loader.disk_migrations:
                continue
            key = str(path.relative_to(ROOT))
            if key not in classified.HELPERS:
                problems.append(f"HELPER {key}: a module in a migrations package that is not a migration")
            elif classified.HELPERS[key][2] != sha(path):
                problems.append(f"CHANGED {key}: the helper is not the one classified; read it again")
    hooks = receivers(post_migrate) | receivers(pre_migrate)
    for hook in sorted(hooks - set(classified.HOOKS)):
        problems.append(f"HOOK {hook}: a pre- or post_migrate receiver of the project, unclassified")
    for path in sorted((ROOT / "apps").rglob("*.py")):
        rel = str(path.relative_to(ROOT))
        if "/migrations/" in rel or path.name.startswith("tests") or "/tests" in rel:
            continue
        if re.search(r"MigrationRecorder|django_migrations", path.read_text()) and rel not in classified.NAME_READERS:
            problems.append(f"NAMEREADER {rel}: reads the migrations table at run time, unclassified")
    problems += carried_problems(found, loader)
    return {"loader": loader, "found": found, "old": old, "labels": labels, "problems": problems}


def carried_problems(found, loader):
    """Each carry-* operation stood for once by the frozen carries, and the frozen carries saying what it says."""
    problems = []
    stood_for = {}
    for app, carry in classified.CARRIED.items():
        for key in carry["carries"]:
            stood_for.setdefault(key, []).append(app)
            if not key.startswith(f"{app}/"):
                problems.append(f"CARRY {key}: carried by {app}'s special migration, not its own app's")
    for key, (verdict, _reason) in classified.OPERATIONS.items():
        carried = verdict in (classified.CARRY_SCHEMA, classified.CARRY_SEED)
        if carried and len(stood_for.get(key, [])) != 1:
            problems.append(f"CARRY {key}: a {verdict} operation the carries stand for {len(stood_for.get(key, []))} "
                            "times, not once")
        if not carried and key in stood_for:
            problems.append(f"CARRY {key}: carried, but classified {verdict}")
    # The frozen guarded rights: every GUARDED of the old core history, once.
    frozen = {}
    exec(compile(classified.CARRIED["core"]["body"], "frozen core carry", "exec"), frozen)  # noqa: S102
    old_guarded = []
    for (app, name), migration in sorted(loader.disk_migrations.items()):
        if app == "core":
            old_guarded += list(getattr(sys.modules[migration.__module__], "GUARDED", ()))
    if sorted(frozen["GUARDED"]) != sorted(old_guarded) or len(set(frozen["GUARDED"])) != len(frozen["GUARDED"]):
        problems.append(f"FROZEN core GUARDED: the carry holds {len(frozen['GUARDED'])} rights, the history's "
                        f"GUARDED lists {len(old_guarded)}; they must be the same rights")
    # The frozen trigram columns: those the history's trigram_indexes() calls index.
    for key, (kind, op, _path) in found.items():
        if kind == "RunPython" and getattr(op.code, "__qualname__", "").startswith("trigram_indexes."):
            app = key.split("/")[0]
            if key not in classified.CARRIED.get(app, {}).get("carries", []):
                continue
            pairs = trigram_columns(op)
            text = classified.CARRIED[app]["operations"]
            for table, column in pairs or [("?", "?")]:
                if f'("{table}", "{column}")' not in text:
                    problems.append(f"FROZEN {key}: the carry does not index {table}.{column}")
    return problems


# -- 3 to 7. the squash ----------------------------------------------------------------------------------------

def git_dirty():
    done = subprocess.run(["git", "-C", str(ROOT), "status", "--porcelain", "--", "apps", "scripts"],
                          capture_output=True, text=True)
    if done.returncode:
        return f"not a git checkout ({done.stderr.strip()})"
    return done.stdout.strip()


def partition(old_names, carried_files, schema_count):
    """
    The old names split between an app's fresh migrations: [one list per schema migration, then the special's].
    Every name once, none empty, so each fresh migration is applied exactly when its names all are.
    """
    special = [name for name in old_names if name in carried_files]
    rest = [name for name in old_names if name not in carried_files]
    if schema_count and len(rest) < schema_count:
        raise SystemExit(f"cannot split {len(rest)} old migrations between {schema_count} fresh ones")
    later = schema_count - 1
    split = [rest[:len(rest) - later]] + [[name] for name in rest[len(rest) - later:]] if schema_count else []
    if not schema_count and rest:
        special += rest
    return split, sorted(special)


TUPLE = re.compile(r"""\(\s*["'](?P<app>[a-z_0-9]+)["'],\s*["'](?P<name>\d{4}_[A-Za-z0-9_]+)["']\s*\)""")


def replaces_block(app, names):
    lines = "".join(f'        ("{app}", "{name}"),\n' for name in names)
    return f"    replaces = [\n{lines}    ]\n\n"


def squash(history):
    labels, old = history["labels"], history["old"]
    deleted_files, deleted_helpers = 0, []
    for label in labels:
        package = ROOT / "apps" / label / "migrations"
        for name in old.get(label, []):
            (package / f"{name}.py").unlink()
            deleted_files += 1
        shutil.rmtree(package / "__pycache__", ignore_errors=True)
    for helper, (action, _reason, _sha) in classified.HELPERS.items():
        if action == "delete" and (ROOT / helper).exists():
            (ROOT / helper).unlink()
            deleted_helpers.append(helper)
    code, out = child("makemigrations", *labels)
    print(out.rstrip())
    if code:
        raise SystemExit(f"makemigrations failed (exit {code}): the old files are deleted, restore them with git")

    fresh = {}
    for label in labels:
        names = sorted(path.stem for path in (ROOT / "apps" / label / "migrations").glob("[0-9]*.py"))
        for name in names:
            if not re.fullmatch(rf"\d{{4}}_{NAME}", name):
                raise SystemExit(f"makemigrations wrote {label}/{name}, not a {NAME} name")
        fresh[label] = names
    renamed = {}
    for label, names in fresh.items():
        for name in names[1:]:
            renamed[(label, name)] = f"{name}_links"
    for label, names in fresh.items():
        for name in names:
            path = ROOT / "apps" / label / "migrations" / f"{name}.py"
            text = TUPLE.sub(lambda m: f'("{m["app"]}", "{renamed.get((m["app"], m["name"]), m["name"])}")',
                             path.read_text())
            new = renamed.get((label, name), name)
            path.unlink()
            (path.parent / f"{new}.py").write_text(text)
        fresh[label] = [renamed.get((label, name), name) for name in names]

    plan = {}
    for label in labels:
        carry = classified.CARRIED.get(label)
        carried_files = {key.split("/")[1].split("#")[0] for key in carry["carries"]} if carry else set()
        split, special = partition(old.get(label, []), carried_files, len(fresh[label]))
        if special and not carry:
            raise SystemExit(f"{label}: old migrations left for a special migration it does not have")
        plan[label] = (split, special)
        for name, names in zip(fresh[label], split):
            path = ROOT / "apps" / label / "migrations" / f"{name}.py"
            text = path.read_text()
            at = text.index("    dependencies = [")
            path.write_text(text[:at] + replaces_block(label, names) + text[at:])
    last = {label: (fresh[label][-1] if fresh[label] else None) for label in labels}
    specials = {}
    # The carry that depends on every app goes last, so it depends on the others' special migrations too.
    order = sorted(classified.CARRIED, key=lambda label: classified.CARRIED[label]["needs"] == classified.EVERY_APP)
    for label in order:
        carry = classified.CARRIED[label]
        number = len(fresh[label]) + 1
        name = f"{number:04d}_{NAME}_special"
        needs = [(label, last[label])] if last[label] else []
        if carry["needs"] == classified.EVERY_APP:
            for other in labels:
                if other != label and last.get(other):
                    needs.append((other, last[other]))
        else:
            needs += list(carry["needs"])
        dependencies = "".join(f'        ("{app}", "{dep}"),\n' for app, dep in needs if dep)
        text = (f'"""{carry["doc"]}"""\n\n{carry["body"].strip()}\n\n\n'
                f"class Migration(migrations.Migration):\n"
                f"{replaces_block(label, plan[label][1])}"
                f"    dependencies = [\n{dependencies}    ]\n\n"
                f"    operations = {carry['operations']}\n")
        (ROOT / "apps" / label / "migrations" / f"{name}.py").write_text(text)
        specials[label] = name
        last[label] = name
    return deleted_files, deleted_helpers, fresh, specials, plan


def verify(old):
    code, out = child("verify", json.dumps(old))
    print(out.rstrip())
    if code:
        raise SystemExit("the fresh history does not check: see above")


def child_verify(old):
    """In a fresh interpreter: the fresh history read from disk, and what it must be."""
    from django.core.management import call_command
    from django.db.migrations.loader import MigrationLoader

    loader = MigrationLoader(None, ignore_no_migrations=True)
    problems = []
    every_old = {(app, name) for app, names in old.items() for name in names}
    seen = {}
    for (app, name), migration in sorted(loader.disk_migrations.items()):
        if app not in old:
            continue
        if (app, name) in every_old:
            problems.append(f"{app}.{name}: a fresh name that is an old one")
        if not re.fullmatch(rf"\d{{4}}_{NAME}(_links|_special)?", name):
            problems.append(f"{app}.{name}: not a {NAME} name")
        if not migration.replaces:
            problems.append(f"{app}.{name}: replaces nothing")
        for replaced in migration.replaces:
            if replaced[0] != app or replaced not in every_old:
                problems.append(f"{app}.{name}: replaces {replaced}, not an old migration of {app}")
            if replaced in seen:
                problems.append(f"{replaced} replaced by both {seen[replaced]} and {app}.{name}")
            seen[replaced] = f"{app}.{name}"
    for missing in sorted(every_old - set(seen)):
        problems.append(f"{missing} is replaced by no fresh migration")
    for app in old:
        leaves = loader.graph.leaf_nodes(app)
        if len(leaves) != 1:
            problems.append(f"{app}: {len(leaves)} leaves {leaves}")
    loader.project_state()  # the state renders
    if problems:
        print("\n".join(problems))
        raise SystemExit(1)
    call_command("makemigrations", "--check", "--dry-run", verbosity=1)
    count = len([key for key in loader.disk_migrations if key[0] in old])
    print(f"verified: {len(seen)} old names each replaced once by {count} fresh migrations; one leaf an app; "
          "makemigrations --check clean")


def still_naming(old):
    """Files outside the migrations that name an old migration: tests to delete or rewrite in the same change."""
    names = {(app, name) for app, names in old.items() for name in names}
    hits = []
    for path in sorted((ROOT / "apps").rglob("*.py")):
        rel = path.relative_to(ROOT)
        if "migrations" in rel.parts:
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            named = [m.group(0) for m in TUPLE.finditer(line) if (m["app"], m["name"]) in names]
            named += [m.group(0) for m in re.finditer(r"apps\.(\w+)\.migrations\.(\d{4}_\w+)", line)
                      if (m.group(1), m.group(2)) in names]
            if named:
                hits.append(f"  {rel}:{number}: {', '.join(sorted(set(named)))}")
    return hits


def main(args):
    if args[:1] == ["--child"]:
        setup_django()
        if args[1] == "makemigrations":
            from django.core.management import call_command

            call_command("makemigrations", *args[2:], name=NAME, interactive=False, verbosity=1)
        elif args[1] == "check-models":
            from django.core.management import call_command

            call_command("makemigrations", "--check", "--dry-run", verbosity=1)
        elif args[1] == "verify":
            child_verify(json.loads(args[2]))
        return
    check_only = "--check" in args
    if not check_only and "--allow-dirty" not in args:
        dirty = git_dirty()
        if dirty:
            raise SystemExit(f"refused: the checkout is not clean under apps/ and scripts/; the squash must be "
                             f"exactly what it writes:\n{dirty}")
    setup_django()
    code, out = child("check-models")
    if code:
        raise SystemExit("refused: makemigrations --check failed on the old history. Either the models have changes "
                         "no migration describes, which the squash would take in unseen (write that migration first), "
                         f"or the history does not load. Nothing was changed.\n{out}")
    history = read_history()
    found = history["found"]
    counts = {}
    for key in found:
        if key in classified.OPERATIONS:
            counts[classified.OPERATIONS[key][0]] = counts.get(classified.OPERATIONS[key][0], 0) + 1
    files = sum(len(names) for names in history["old"].values())
    run_python = sum(1 for value in found.values() if value[0] == "RunPython")
    print(f"old history: {files} migration files in {len(history['old'])} apps; special operations: {len(found)} "
          f"{json.dumps(dict(sorted(counts.items())))}; RunPython {run_python}")
    if history["problems"]:
        print(f"\nREFUSED: {len(history['problems'])} problem(s); the classification (scripts/squash_classified.py) "
              "does not cover this history. Nothing was changed.", file=sys.stderr)
        for problem in history["problems"]:
            print("  " + problem, file=sys.stderr)
        raise SystemExit(1)
    print("every special operation is classified and every classified file is the one read")
    if check_only:
        return
    old = history["old"]
    deleted_files, deleted_helpers, fresh, specials, plan = squash(history)
    verify(old)
    print("\nsummary")
    print(f"  deleted: {deleted_files} old migration files; helpers: {', '.join(deleted_helpers) or 'none'}")
    for label in history["labels"]:
        split, special = plan[label]
        parts = [f"{name} (replaces {len(names)})" for name, names in zip(fresh[label], split)]
        if label in specials:
            carried = ", ".join(classified.CARRIED[label]["carries"])
            parts.append(f"{specials[label]} (replaces {len(special)}; carries {carried})")
        print(f"  {label}: {len(old.get(label, []))} old -> {'; '.join(parts)}")
    print(f"  operations: {json.dumps(dict(sorted(counts.items())))}: carried "
          f"{counts.get(classified.CARRY_SCHEMA, 0) + counts.get(classified.CARRY_SEED, 0)}, written again by "
          f"makemigrations {counts.get(classified.REGENERATED, 0)}, dropped {counts.get(classified.DROP, 0)}")
    hits = still_naming(old)
    print(f"\nfiles outside the migrations that still name the replaced history: {len(hits)} line(s)")
    print("\n".join(hits))


if __name__ == "__main__":
    main(sys.argv[1:])

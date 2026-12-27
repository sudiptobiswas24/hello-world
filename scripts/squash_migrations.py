"""
Squash every project app's migration history into fresh migrations written from the models (O879).

    .venv/bin/python scripts/squash_migrations.py --check   # read the history against the classification only
    git tag -a pre-squash-2026 -m "..." HEAD                # the last commit with the old history (step 0)
    .venv/bin/python scripts/squash_migrations.py           # the squash, on a clean checkout at that tag

Re-runnable on a clean checkout of any later tip. In order, stopping at the first refusal with nothing changed:

0. Refuses (but with --check) unless classified.SQUASH_TAG names HEAD: a database stopped part-way through the
   old history is sent to that tag (apps/core/squash_guard.py, RUNBOOK.md), so it must exist and be pushed with
   the squash. --rehearsal skips this for a rehearsal on a branch that is never merged, and says so.
1. Refuses while the models have a change no migration describes (`makemigrations --check`): the fresh history
   would take it in unseen.
2. Reads the old history from disk (no database) and every special operation in it: RunPython, RunSQL,
   SeparateDatabaseAndState, any operation whose class is not Django's own (one defined in a migration or in
   project code, a subclass of a standard one, a contrib operation), a special AddIndex, db_comment / db_collation
   / db_tablespace, managed=False or proxy, AlterModelTable(Comment), and any operation that names project code
   outside a migrations package. And every migration shaped beyond a plain one (shape_problems): a class of its
   own in the module, a Migration not based on migrations.Migration or with more than initial, dependencies and
   operations in its body, run_before, atomic=False, replaces. Refuses, naming each, anything
   scripts/squash_classified.py does not classify: UNCLASSIFIED (a new wave's operation or shape), CHANGED (a
   classified file edited since it was read), STALE (a classified operation or shape that is no longer there),
   HELPER (a module in a migrations package), HOOK (a pre- or post_migrate receiver of the project), NAMEREADER
   (project code reading django_migrations), CARRY (a carry-* operation the frozen carries do not stand for, or
   one they stand for twice), FROZEN (a frozen carry that no longer says what the history says: the guarded
   rights, the trigram columns), FRESHREF (project code the fresh history would name that FRESH_REFS does not
   list, or one it lists that nothing would name). With --check it stops here.
3. Deletes every old migration file, its __pycache__, and each helper the classification says goes.
4. Runs `makemigrations --name squashed_2026` for every app with a migrations package: 0001_squashed_2026, and
   0002_squashed_2026_links and on where foreign keys between apps force the autodetector to split. The models
   are written without their project mixins among their bases (leave_out_mixins): plain classes with no field,
   which would otherwise tie every build from nothing to their names.
5. Gives each fresh migration `replaces`: the old history of its app split between them, every old name once, so
   a database at the last commit before the squash finds every fresh migration applied and runs nothing (Django
   marks a replacing migration applied when every name it replaces is recorded, and records those names when it
   applies one). The `_special` migration replaces the old files whose operations it carries; the first fresh
   migration the rest but one for each later schema migration, which takes one each.
6. Writes, per app with something carried, 00NN_squashed_2026_special after its last fresh migration, from the
   frozen source in the classification; web's depends on the last fresh migration of every other app.
7. Checks what it wrote: every fresh migration replaces something, the old names exactly once, no fresh name an old
   one, one leaf an app, the next number makemigrations gives past every replaced one (Django reads
   "squashed_2026" as the last number squashed, so the next is 2027), the project code the fresh files name
   exactly classified.FRESH_REFS, and `makemigrations --check` clean. Then prints what it did, and the lines in
   apps/, scripts/ and docs/ that still name the old history (tests to delete or rewrite in the same change).

A database that stopped part-way through the old history is refused at migrate (apps/core/squash_guard.py): it
first reaches the tag, and migrates there (RUNBOOK.md, "A database built before the squash").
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


def is_project_mixin(base):
    """A plain project class among a model's bases: no model, so no field, manager or Meta of its own to carry."""
    from django.db import models

    return isinstance(base, type) and not issubclass(base, models.Model) and base.__module__.startswith("apps.") \
        and ".migrations" not in base.__module__


def leave_out_mixins(state):
    """
    A ModelState without its project mixins among its bases. makemigrations writes a model's bases as they are
    today (Django never records a change of them), so the fresh history would import every plain mixin the
    models use, and renaming or moving one would break every build from nothing. Such a class carries no field
    (CreateModel lists every field the model has) and no Meta (the options are written out), so the schema is
    the same without it; what goes is only its methods on the historical model, which the fresh history's own
    RunPython does not call (classified.FRESH_REFS).
    """
    from django.db import models

    kept = tuple(base for base in state.bases if not is_project_mixin(base))
    if not any(isinstance(base, str) or issubclass(base, models.Model) for base in kept):
        kept = (models.Model,)
    state.bases = kept
    return state


def mixins_left_out():
    """makemigrations, in this interpreter, writing every model without its project mixins."""
    from django.db.migrations.state import ModelState

    from_model = ModelState.from_model.__func__

    def without_mixins(cls, model, exclude_rels=False):
        return leave_out_mixins(from_model(cls, model, exclude_rels))

    ModelState.from_model = classmethod(without_mixins)


def fresh_refs_expected(labels):
    """
    The project code the fresh history will name: what the models' states deconstruct to with their mixins left
    out (field classes, upload_to and default callables, managers kept for migrations), and what the carries'
    frozen source imports. Compared with classified.FRESH_REFS before anything changes, and the files written
    are read again for it after (child_verify).
    """
    from django.apps import apps as registry
    from django.db.migrations.state import ModelState

    refs = set()
    for label in labels:
        for model in registry.get_app_config(label).get_models(include_auto_created=False):
            state = leave_out_mixins(ModelState.from_model(model))
            refs |= project_refs(list(state.fields.values()))
            refs |= project_refs([manager for _name, manager in state.managers])
            refs |= project_refs(list(state.bases)) | project_refs(dict(state.options))
    for carry in classified.CARRIED.values():
        refs |= source_refs(f"{carry['body']}\n\noperations = {carry['operations']}\n")
    return refs


def source_refs(text):
    """
    The project names a migration's source uses: `from apps.x import y` (at any depth, so inside a function too)
    gives apps.x.y, and a dotted use of a module imported with `import apps.x` gives its full name. A parameter
    called `apps` (RunPython's) is not a module and is not counted.
    """
    tree = ast.parse(text)
    modules, refs, inner = set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            modules |= {alias.name for alias in node.names if alias.name.startswith("apps.")}
        elif isinstance(node, ast.ImportFrom) and node.module and node.module.startswith("apps."):
            refs |= {f"{node.module}.{alias.name}" for alias in node.names}
        elif isinstance(node, ast.Attribute):
            inner.add(id(node.value))
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and id(node) not in inner:
            parts, value = [node.attr], node.value
            while isinstance(value, ast.Attribute):
                parts.append(value.attr)
                value = value.value
            if isinstance(value, ast.Name):
                dotted = ".".join([value.id, *reversed(parts)])
                if any(dotted.startswith(f"{module}.") for module in modules):
                    refs.add(dotted)
    return refs


def special(op):
    """
    The operation's class name when it is special (see the docstring), else None. Standard means Django's own
    class, not one of the same name: a class defined elsewhere (in the migration, in project code, in a contrib
    package) is special whatever it is called, and so is a subclass of a standard one.
    """
    from django.db import migrations, models

    kind = type(op)
    name = kind.__name__
    if not kind.__module__.startswith("django.db.migrations.operations."):
        return f"{name} (a class of {kind.__module__}, not Django's own)"
    if isinstance(op, (migrations.RunPython, migrations.RunSQL, migrations.SeparateDatabaseAndState)):
        return name
    if name not in STANDARD or kind is not getattr(migrations, name, None):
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


MIGRATION_BODY = {"initial", "dependencies", "operations"}
READ_OFF_THE_OBJECT = {"atomic", "run_before", "replaces"}


def shape_problems(app, name, migration, path):
    """
    What a migration module holds beyond a plain Migration, keyed for classified.SHAPES: a class of its own
    anywhere in the module (an operation that keeps a standard name, a base), a Migration not based directly on
    migrations.Migration, a Migration body with more than initial, dependencies and operations (atomic, run_before,
    replaces, an apply() of its own), and what Django reads off the loaded migration: run_before, atomic=False,
    replaces. Read from the source and from the object, so neither a base class nor a module trick hides one.
    """
    from django.db import migrations

    found = {}
    tree = ast.parse(path.read_text())
    top = [node for node in tree.body if isinstance(node, ast.ClassDef) and node.name == "Migration"]
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node not in top:
            found[f"class {node.name}"] = f"defines class {node.name} (line {node.lineno}); only Migration belongs here"
    for node in top:
        bases = [ast.unparse(base) for base in node.bases]
        if bases != ["migrations.Migration"] or node.keywords or node.decorator_list:
            found["Migration base"] = f"class Migration({', '.join(bases)}), not migrations.Migration"
        for item in node.body:
            if isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant) and isinstance(item.value.value, str):
                continue
            targets = item.targets if isinstance(item, ast.Assign) else [item.target] \
                if isinstance(item, ast.AnnAssign) else []
            names = [target.id for target in targets if isinstance(target, ast.Name)]
            if names and len(names) == len(targets) and not set(names) - MIGRATION_BODY - READ_OFF_THE_OBJECT:
                continue  # atomic, run_before and replaces are read off the loaded object below, base classes too
            if not names or len(names) != len(targets) or set(names) - MIGRATION_BODY:
                label = ", ".join(names) or getattr(item, "name", type(item).__name__)
                found[f"Migration.{label}"] = f"Migration body has {label} (line {item.lineno})"
    if type(migration).__bases__ != (migrations.Migration,):
        found["Migration base"] = f"Migration based on {type(migration).__bases__}"
    if migration.run_before:
        found["run_before"] = f"run_before {migration.run_before}"
    if migration.atomic is not True:
        found["atomic"] = f"atomic = {migration.atomic!r}"
    if migration.replaces:
        found["replaces"] = f"replaces {len(migration.replaces)} migrations of its own"
    return {f"{app}/{name}:{what}": said for what, said in found.items()}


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
    problems, found, files, old, shapes = [], {}, {}, {}, {}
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
        shapes.update({key: (said, path) for key, said in shape_problems(app, name, migration, path).items()})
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
    for key, (said, path) in shapes.items():
        if key not in classified.SHAPES:
            problems.append(f"UNCLASSIFIED {key}: {said} {path.relative_to(ROOT)}")
        elif classified.FILES.get(key.split(":")[0]) != sha(path):
            problems.append(f"CHANGED {key}: {path.relative_to(ROOT)} is not the file classified; read it again")
    for key in classified.SHAPES:
        if key not in shapes:
            problems.append(f"STALE {key}: the migration no longer has this shape")
    covered = {key.split("#")[0] for key in found} | {key.split(":")[0] for key in shapes}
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
    problems += [f"FRESHREF {ref}: the fresh history would name this project code, and classified.FRESH_REFS does "
                 "not list it (a base or field class, an upload_to, a default; say why it may stay, or leave it out)"
                 for ref in sorted(fresh_refs_expected(labels) - set(classified.FRESH_REFS))]
    problems += [f"FRESHREF {ref}: listed in classified.FRESH_REFS, and the fresh history would not name it"
                 for ref in sorted(set(classified.FRESH_REFS) - fresh_refs_expected(labels))]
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


def tag_refusal():
    """
    The squash runs on the last commit with the old history, and that commit carries classified.SQUASH_TAG: a
    database stopped part-way through the old history is told to check it out (apps/core/squash_guard.py,
    RUNBOOK.md "A database built before the squash"), and a tag found by describing the parent can be older than
    the last old migration. Refused, nothing changed, until the tag names HEAD.
    """
    tag = classified.SQUASH_TAG
    run = lambda *args: subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)  # noqa: E731
    head, tagged = run("rev-parse", "HEAD"), run("rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    if head.returncode:
        return f"refused: no HEAD ({head.stderr.strip()})"
    if tagged.returncode or tagged.stdout.strip() != head.stdout.strip():
        return (f"refused: the tag {tag} must name this commit, the last with the old history, before the squash "
                f"runs ({'it names ' + tagged.stdout.strip()[:12] if not tagged.returncode else 'there is none'}). "
                f"git tag -a {tag} -m \"the last commit with the migration history before the squash of 2026\" HEAD; "
                f"push the tag with the squash. Nothing was changed.")
    return ""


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
            continue
        # What makemigrations numbers the app's next migration: past every name replaced, so no later migration
        # can take one (a fresh database records them all, and a clash breaks the graph).
        from django.db.migrations.autodetector import MigrationAutodetector

        upto = max(MigrationAutodetector.parse_number(name) or 0 for name in old[app])
        if (MigrationAutodetector.parse_number(leaves[0][1]) or 0) <= upto:
            problems.append(f"{app}: makemigrations would number the next migration "
                            f"{(MigrationAutodetector.parse_number(leaves[0][1]) or 0) + 1}, inside the replaced "
                            f"history (up to {upto})")
    named = set()
    for (app, name), migration in loader.disk_migrations.items():
        if app in old:
            named |= source_refs(pathlib.Path(sys.modules[migration.__module__].__file__).read_text())
    for ref in sorted(named - set(classified.FRESH_REFS)):
        problems.append(f"{ref}: named by a fresh migration and not in classified.FRESH_REFS")
    for ref in sorted(set(classified.FRESH_REFS) - named):
        problems.append(f"{ref}: in classified.FRESH_REFS and named by no fresh migration")
    loader.project_state()  # the state renders
    if problems:
        print("\n".join(problems))
        raise SystemExit(1)
    call_command("makemigrations", "--check", "--dry-run", verbosity=1)
    count = len([key for key in loader.disk_migrations if key[0] in old])
    print(f"verified: {len(seen)} old names each replaced once by {count} fresh migrations; one leaf an app; "
          f"the next makemigrations past the replaced numbers; project code named: {len(named)}, each in "
          "FRESH_REFS; makemigrations --check clean")


def still_naming(old):
    """
    Lines outside the migrations that name an old migration, as a tuple, a dotted module, a path, or "app 0042"
    / "app.0042_name" in prose: tests to delete or rewrite in the same change, and comments and docs to read.
    apps/, scripts/ and docs/ (but docs/handoff, the archived briefs, and the squash's own two files, which name
    the old history by design).
    """
    names = {(app, name) for app, names in old.items() for name in names}
    numbers = {(app, name[:4]) for app, name in names}
    left_out = {"scripts/squash_migrations.py", "scripts/squash_classified.py"}
    hits = []
    paths = [*(ROOT / "apps").rglob("*.py"), *(ROOT / "scripts").rglob("*.py"), *(ROOT / "scripts").rglob("*.sh"),
             *(ROOT / "docs").glob("*.md"), *ROOT.glob("*.md")]
    for path in sorted(set(paths)):
        rel = path.relative_to(ROOT)
        if "migrations" in rel.parts or str(rel) in left_out or "node_modules" in rel.parts:
            continue
        for number, line in enumerate(path.read_text().splitlines(), 1):
            named = [m.group(0) for m in TUPLE.finditer(line) if (m["app"], m["name"]) in names]
            named += [m.group(0) for m in re.finditer(r"apps[./](\w+)[./]migrations[./](\d{4}_\w+)", line)
                      if (m.group(1), m.group(2)) in names]
            named += [m.group(0) for m in re.finditer(r"\b([a-z]+)[ .](\d{4})(?:_\w+)?\b", line)
                      if (m.group(1), m.group(2)) in numbers and NAME not in m.group(0)]
            if named:
                hits.append(f"  {rel}:{number}: {', '.join(sorted(set(named)))}")
    return hits


def main(args):
    if args[:1] == ["--child"]:
        setup_django()
        if args[1] == "makemigrations":
            from django.core.management import call_command

            mixins_left_out()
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
    if not check_only and "--rehearsal" in args:
        print(f"rehearsal: the tag {classified.SQUASH_TAG} is not asked for")
    elif not check_only:
        refusal = tag_refusal()
        if refusal:
            raise SystemExit(refusal)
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

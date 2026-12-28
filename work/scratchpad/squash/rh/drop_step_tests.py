"""Delete the step tests (O879 rehearsal): whole files, then tagged classes, then the module-level names only they used."""
import ast, pathlib, re, subprocess, sys

ROOT = pathlib.Path(sys.argv[1])
WHOLE = """accounting/tests_waiting_account_migration.py core/tests_probe_review_sec_migrations.py
inventory/tests_migrations.py inventory/tests_audit2_stores_migration.py purchasing/tests_discount_rows_migration.py
purchasing/tests_note_undo_migration.py purchasing/tests_receiving_tolerance_migration.py
purchasing/tests_review_purch_migrations.py sales/tests_b2cl_migration.py sales/tests_discount_rows_migration.py
sales/tests_note_undo_migration.py sales/tests_review_core_migration.py sales/tests_seed_approved_figures.py
sales/tests_taxes_taken_under_migration.py""".split()
KEEP = {("apps/web/tests_books_change_log.py", "TheBooksLogMigrationTests"),
        ("apps/core/tests_second_factor.py", "TheGuardedRightsAreOnFileFromTheFirstMigrateTests")}

def tagged(node):
    for d in node.decorator_list:
        if isinstance(d, ast.Call) and getattr(d.func, "id", None) in ("tag", "_tag") and any(
                isinstance(a, ast.Constant) and a.value == "migration" for a in d.args):
            return True
    for stmt in node.body:
        if isinstance(stmt, ast.Assign) and any(getattr(t, "id", None) == "tags" for t in stmt.targets):
            if "migration" in ast.unparse(stmt.value):
                return True
    return False

def top_names(tree):
    out = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            out[node.name] = node
        elif isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            out[node.targets[0].id] = node
    return out

def span(lines, node):
    first = min([node.lineno] + [d.lineno for d in getattr(node, "decorator_list", [])]) - 1
    while first > 0 and lines[first - 1].lstrip().startswith("#"):
        first -= 1
    return first, node.end_lineno

def remove(path, nodes):
    lines = path.read_text().splitlines(keepends=True)
    cuts = sorted((span(lines, n) for n in nodes), reverse=True)
    for a, b in cuts:
        del lines[a:b]
    text = re.sub(r"\n{4,}", "\n\n\n", "".join(lines)).rstrip("\n") + "\n"
    path.write_text(text)

deleted_files, deleted_classes = [], []
for rel in WHOLE:
    p = ROOT / "apps" / rel
    p.unlink(); deleted_files.append(str(p.relative_to(ROOT)))
changed = set()
for p in sorted(ROOT.glob("apps/**/test*.py")):
    rel = str(p.relative_to(ROOT))
    tree = ast.parse(p.read_text())
    gone = [n for n in tree.body if isinstance(n, ast.ClassDef) and tagged(n) and (rel, n.name) not in KEEP]
    if gone:
        before = {name for name in top_names(tree)}
        remove(p, gone)
        deleted_classes += [f"{rel}::{n.name}" for n in gone]
        changed.add(p)

# Module-level helpers in a changed file that nothing references any more (in the file or any other test file).
every = {q: q.read_text() for q in ROOT.glob("apps/**/*.py")}
helpers = []
for _round in range(3):
    for p in sorted(changed):
        text = p.read_text()
        tree = ast.parse(text)
        gone = []
        for name, node in top_names(tree).items():
            if isinstance(node, ast.ClassDef) and any(isinstance(b, ast.Name) and b.id in ("TestCase", "TransactionTestCase", "SimpleTestCase") for b in node.bases):
                continue
            if name.startswith("Test") or name.endswith("Tests") or name.startswith("__"):
                continue
            uses_here = len(re.findall(rf"\b{re.escape(name)}\b", text))
            uses_else = sum(len(re.findall(rf"\b{re.escape(name)}\b", t)) for q, t in every.items() if q != p and q.exists())
            if uses_here == 1 and uses_else == 0:
                gone.append(node)
        if gone:
            remove(p, gone)
            helpers += [f"{p.relative_to(ROOT)}::{n.name}" for n in gone]
            every[p] = p.read_text()
print("files deleted", len(deleted_files)); print("\n".join(deleted_files))
print("classes deleted", len(deleted_classes)); print("\n".join(deleted_classes))
print("module-level names deleted", len(helpers)); print("\n".join(helpers))
print("changed files", len(changed)); print("\n".join(str(p.relative_to(ROOT)) for p in sorted(changed)))

"""Read-only heuristic: RunPython forward functions with a create call NOT inside a for-loop (so it may write rows
on an empty database), or that call app code (ledger_log, trigram) whose effect is schema-level."""
import ast, sys
from pathlib import Path
CREATES = {"create", "get_or_create", "update_or_create", "bulk_create"}
for path in sorted(Path("apps").glob("*/migrations/0*.py")):
    src = path.read_text()
    if "RunPython" not in src and "trigram_indexes" not in src:
        continue
    tree = ast.parse(src)
    funcs = {n.name: n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)}
    forwards = []
    for n in ast.walk(tree):
        if isinstance(n, ast.Call) and getattr(n.func, "attr", "") == "RunPython" and n.args:
            a = n.args[0]
            forwards.append(a.id if isinstance(a, ast.Name) else ast.unparse(a))
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "trigram_indexes":
            forwards.append("trigram_indexes(...)")
    notes = []
    def visit(node, in_loop, fname, seen):
        for child in ast.iter_child_nodes(node):
            loop = in_loop or isinstance(child, (ast.For, ast.While, ast.comprehension, ast.ListComp, ast.GeneratorExp, ast.SetComp, ast.DictComp))
            if isinstance(child, ast.Call):
                attr = getattr(child.func, "attr", None)
                if attr in CREATES and not loop:
                    notes.append(f"{fname}: {ast.unparse(child)[:110]}")
                name = getattr(child.func, "id", None)
                if name in funcs and name not in seen:
                    visit(funcs[name], loop, f"{fname}>{name}", seen | {name})
            visit(child, loop, fname, seen)
    for f in forwards:
        if f in funcs:
            visit(funcs[f], False, f, {f})
    # module-level loop over a constant list (GUARDED) counts as a seed too
    consts = [n.targets[0].id for n in tree.body if isinstance(n, ast.Assign) and isinstance(n.targets[0], ast.Name) and n.targets[0].id.isupper()]
    print(f"{path}: forwards={forwards} consts={consts}")
    for note in notes:
        print("    ", note)

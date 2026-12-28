"""Read-only: module-level helpers whose only mentions outside their definition are in migration files
(audit_invariants.uncalled_helpers counts migration files as callers; after a squash they may not be)."""
import re, sys, ast
from pathlib import Path
sys.path.insert(0, ".")
src = Path("apps/core/management/commands/audit_invariants.py").read_text()
tree = ast.parse(src)
OUR_APPS = CALLED = None
for node in tree.body:
    if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "OUR_APPS":
        OUR_APPS = ast.literal_eval(node.value)
for node in ast.walk(tree):
    if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "CALLED_FROM_OUTSIDE":
        try:
            CALLED = ast.literal_eval(node.value)
        except Exception:
            CALLED = set()
IMPORT_BLOCK = re.compile(r"^\s*(?:from\s+[\w.]+\s+)?import\s+(?:\([^)]*\)|[^\n]*)", re.M)
def src_of(label):
    return {p: p.read_text(encoding="utf-8") for p in (Path("apps") / label).rglob("*.py")}
sources = {l: src_of(l) for l in OUR_APPS}
def nontest(s, with_mig):
    return "\n".join(t for p, t in s.items() if "test" not in p.name and (with_mig or "migrations" not in p.parts))
all_with_text = IMPORT_BLOCK.sub("", "\n".join(nontest(s, True) for s in sources.values()))
all_without_text = IMPORT_BLOCK.sub("", "\n".join(nontest(s, False) for s in sources.values()))
from collections import Counter
TOK=re.compile(r"\w+")
all_with=Counter(TOK.findall(all_with_text))
all_without=Counter(TOK.findall(all_without_text))
print("OUR_APPS:", OUR_APPS)
for label in OUR_APPS:
    for path, text in sorted(sources[label].items()):
        if "test" in path.name or path.name == "__init__.py" or "migrations" in path.parts:
            continue
        for m in re.finditer(r"^def ([a-z][a-z0-9_]*)\(", text, re.M):
            name = m.group(1)
            if f"{label}.{name}" in (CALLED or set()):
                continue
            w = all_with[name]
            wo = all_without[name]
            if w > 1 and wo <= 1:
                print(f"{label}.{name} ({path}): {w} mentions with migrations, {wo} without")

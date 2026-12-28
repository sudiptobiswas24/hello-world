"""Scan migration modules: Migration class body names, other classes defined anywhere, run_before/atomic/replaces."""
import ast, pathlib, sys, collections
root = pathlib.Path(sys.argv[1])
attrs = collections.Counter()
odd = []
for path in sorted(root.glob("apps/*/migrations/[0-9]*.py")):
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            if node.name == "Migration" and node in tree.body:
                for item in node.body:
                    if isinstance(item, ast.Assign):
                        for t in item.targets:
                            attrs[getattr(t, "id", "?")] += 1
                            if getattr(t, "id", "") not in ("dependencies", "operations", "initial"):
                                odd.append(f"{path.relative_to(root)}: Migration.{getattr(t,'id','?')} = {ast.unparse(item.value)[:80]}")
                    elif isinstance(item, ast.Expr) and isinstance(item.value, ast.Constant):
                        attrs["<docstring>"] += 1
                    else:
                        odd.append(f"{path.relative_to(root)}: Migration body has {type(item).__name__} {getattr(item,'name','')}")
            else:
                odd.append(f"{path.relative_to(root)}: class {node.name} (line {node.lineno}) bases {[ast.unparse(b) for b in node.bases]}")
print(dict(attrs))
print(len(odd), "odd")
print("\n".join(odd))

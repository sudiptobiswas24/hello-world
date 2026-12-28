"""List migration-tagged classes (decorator @tag/@_tag("migration") or tags = {"migration"}) with spans."""
import ast, pathlib, sys
root = pathlib.Path(sys.argv[1])
for path in sorted(root.glob("apps/**/test*.py")):
    src = path.read_text()
    tree = ast.parse(src)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef):
            continue
        tagged = False
        for d in node.decorator_list:
            if isinstance(d, ast.Call) and getattr(d.func, "id", None) in ("tag", "_tag") and any(
                    isinstance(a, ast.Constant) and a.value == "migration" for a in d.args):
                tagged = True
        for stmt in node.body:
            if isinstance(stmt, ast.Assign) and any(getattr(t, "id", None) == "tags" for t in stmt.targets):
                if "migration" in ast.unparse(stmt.value):
                    tagged = True
        if tagged:
            first = min([node.lineno] + [d.lineno for d in node.decorator_list])
            print(f"{path.relative_to(root)} {node.name} {first}-{node.end_lineno}")

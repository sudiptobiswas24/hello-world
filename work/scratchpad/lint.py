import ast, sys, builtins

for path in sys.argv[1:]:
    text = open(path).read()
    tree = ast.parse(text)
    imported = {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imported[(a.asname or a.name).split(".")[0]] = node.lineno
        elif isinstance(node, ast.ImportFrom):
            for a in node.names:
                imported[a.asname or a.name] = node.lineno
    used = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.value.id for n in ast.walk(tree) if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name)}
    names_in_all = set()
    for name, line in imported.items():
        if name not in used and "noqa" not in text.splitlines()[line - 1]:
            print(f"{path}:{line} unused import {name}")
    # undefined names (crude): names loaded never bound anywhere in module
    bound = set(imported) | set(dir(builtins))
    for n in ast.walk(tree):
        if isinstance(n, (ast.FunctionDef, ast.ClassDef, ast.AsyncFunctionDef)):
            bound.add(n.name)
            for a in n.args.args + n.args.kwonlyargs if hasattr(n, "args") else []:
                bound.add(a.arg)
            if hasattr(n, "args"):
                if n.args.vararg: bound.add(n.args.vararg.arg)
                if n.args.kwarg: bound.add(n.args.kwarg.arg)
        elif isinstance(n, ast.Name) and isinstance(n.ctx, (ast.Store, ast.Del)):
            bound.add(n.id)
        elif isinstance(n, ast.arg):
            bound.add(n.arg)
        elif isinstance(n, ast.ExceptHandler) and n.name:
            bound.add(n.name)
        elif isinstance(n, (ast.comprehension,)):
            pass
        elif isinstance(n, ast.alias):
            pass
    for n in ast.walk(tree):
        if isinstance(n, ast.Name) and isinstance(n.ctx, ast.Load) and n.id not in bound:
            print(f"{path}:{n.lineno} undefined? {n.id}")

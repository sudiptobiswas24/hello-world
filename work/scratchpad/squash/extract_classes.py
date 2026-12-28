import ast, sys, re, pathlib
root = pathlib.Path(sys.argv[1])
out = []
for path in sorted(root.glob("apps/**/*.py")):
    if "/migrations/" in str(path):
        continue
    src = path.read_text()
    if "migration" not in src:
        continue
    try:
        tree = ast.parse(src)
    except SyntaxError:
        continue
    lines = src.splitlines()
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            tagged = False
            for d in node.decorator_list:
                s = ast.get_source_segment(src, d) or ""
                if "migration" in s and "tag" in s:
                    tagged = True
            if tagged:
                start = node.decorator_list[0].lineno
                end = node.end_lineno
                out.append((str(path.relative_to(root)), node.name, start, end, [ast.get_source_segment(src, b) for b in node.bases]))
for p, n, s, e, b in out:
    print(f"{p}\t{n}\t{s}-{e}\t{e-s+1}\t{','.join(b)}")

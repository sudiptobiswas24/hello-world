"""Tests that name a migration node or import a migration module, split by whether the class is migration-tagged."""
import ast, pathlib, re, sys
root = pathlib.Path(sys.argv[1])
node = re.compile(r"""["']0\d{3}_\w+["']|migrations\.0\d{3}|migrations/0\d{3}""")
files = tagged = untagged = 0
rows = []
for path in sorted(root.glob("apps/**/test*.py")):
    text = path.read_text()
    if not node.search(text):
        continue
    files += 1
    tree = ast.parse(text)
    lines = text.splitlines()
    covered = set()
    for cls in [n for n in ast.walk(tree) if isinstance(n, ast.ClassDef)]:
        span = range(cls.lineno, cls.end_lineno + 1)
        covered.update(span)
        body = "\n".join(lines[cls.lineno - 1:cls.end_lineno])
        if not node.search(body):
            continue
        src = ast.get_source_segment(text, cls) or ""
        decos = " ".join(ast.get_source_segment(text, d) or "" for d in cls.decorator_list)
        is_tagged = bool(re.search(r"tags\s*=\s*\{[^}]*['\"]migration['\"]", src)) or "tag(\"migration\"" in decos or "tag('migration'" in decos
        if is_tagged:
            tagged += 1
        else:
            untagged += 1
            hit = next(i + 1 for i in span if node.search(lines[i - 1]))
            rows.append(f"UNTAGGED {path.relative_to(root)}:{hit} class {cls.name}")
    for i, line in enumerate(lines, 1):
        if i not in covered and node.search(line):
            rows.append(f"MODULE   {path.relative_to(root)}:{i} {line.strip()[:110]}")
print(f"test files naming a migration: {files}; classes: migration-tagged {tagged}, untagged {untagged}")
print("\n".join(rows))

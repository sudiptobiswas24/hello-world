"""Remove the imports pyflakes reports unused in the given files (only 'imported but unused')."""
import ast, pathlib, re, subprocess, sys
PYF = "/tmp/claude-0/s/887869910331/scratchpad/squash/pyf"
files = [f for f in sys.argv[1:] if pathlib.Path(f).exists()]
out = subprocess.run([sys.executable, "-m", "pyflakes", *files], capture_output=True, text=True,
                     env={"PYTHONPATH": PYF}).stdout
unused = {}
for line in out.splitlines():
    m = re.match(r"(.+?):(\d+):\d+:? '(.+)' imported but unused", line)
    if m:
        unused.setdefault(m[1], []).append((int(m[2]), m[3]))
for f, items in unused.items():
    p = pathlib.Path(f); text = p.read_text(); tree = ast.parse(text)
    lines = text.splitlines(keepends=True)
    edits = []
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        names = [(lineno, n) for lineno, n in items if lineno == node.lineno]
        if not names:
            continue
        gone = set()
        for _l, full in names:
            alias_name = full.split(" as ")[0]
            for a in node.names:
                shown = (f"{node.module}.{a.name}" if isinstance(node, ast.ImportFrom) else a.name)
                if shown == alias_name and ((" as " in full) == (a.asname is not None)):
                    gone.add(id(a))
        keep = [a for a in node.names if id(a) not in gone]
        if keep:
            names_text = ", ".join(a.name + (f" as {a.asname}" if a.asname else "") for a in keep)
            new = (f"from {'.' * node.level}{node.module or ''} import {names_text}\n" if isinstance(node, ast.ImportFrom)
                   else f"import {names_text}\n")
            indent = re.match(r"\s*", lines[node.lineno - 1])[0]
            edits.append((node.lineno - 1, node.end_lineno, indent + new))
        else:
            edits.append((node.lineno - 1, node.end_lineno, ""))
    for a, b, new in sorted(edits, reverse=True):
        lines[a:b] = [new] if new else []
    text = re.sub(r"\n{4,}", "\n\n\n", "".join(lines)).rstrip("\n") + "\n"
    p.write_text(text)
    print(f, len(edits))

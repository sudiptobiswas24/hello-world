import re, sys
rows = [l.rstrip("\n").split("\t") for l in open(sys.argv[1])]
skip = set(sys.argv[2].split(",")) if len(sys.argv) > 2 else set()
for path, name, span, n, bases in rows:
    if name in skip: continue
    s, e = map(int, span.split("-"))
    lines = open(path).read().splitlines()[s-1:e]
    print(f"===== {path}:{s} {name} ({n} lines) bases={bases}")
    for i, l in enumerate(lines[:18]):
        print(f"{s+i:5}: {l}")
    for i, l in enumerate(lines[18:], start=18):
        if re.search(r'migrate\(|leaf_nodes|"00\d\d|\(\"\w+\", \"0\d{3}|None\)\]|assertRaises|post_migrate|call_command', l):
            print(f"{s+i:5}: {l}")

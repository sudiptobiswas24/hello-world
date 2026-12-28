import ast, subprocess, sys
old, new = "/home/user/work/sq-old", "/home/user/work/sq-rehearsal"
files = subprocess.run(["git", "-C", new, "diff", "--name-only", "57248f7c", "HEAD", "--", "apps/*/tests*.py"], capture_output=True, text=True).stdout.split()
def classes(path):
    try:
        tree = ast.parse(open(path).read())
    except FileNotFoundError:
        return {}
    out = {}
    for node in tree.body:
        if isinstance(node, ast.ClassDef):
            tagged = any("migration" in ast.unparse(d) for d in node.decorator_list) or any(
                isinstance(s, ast.Assign) and any(getattr(t, "id", "") == "tags" for t in s.targets) and "migration" in ast.unparse(s.value) for s in node.body)
            tests = [n.name for n in node.body if isinstance(n, ast.FunctionDef) and n.name.startswith("test")]
            out[node.name] = (tagged, tests, [ast.unparse(b) for b in node.bases])
    return out
for f in files:
    o, n = classes(f"{old}/{f}"), classes(f"{new}/{f}")
    for name, (tagged, tests, bases) in o.items():
        if name not in n:
            if not tagged:
                print(f"UNTAGGED DELETED {f}::{name} bases={bases} tests={tests}")
        else:
            gone = set(tests) - set(n[name][1])
            if gone:
                print(f"METHODS GONE {f}::{name} tagged={tagged} {sorted(gone)}")

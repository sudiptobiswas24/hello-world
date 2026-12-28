import os, re, sys, subprocess, ast, glob
base, head = sys.argv[1], sys.argv[2]
diff = subprocess.run(["git","diff","--name-only",f"{base}..{head}"],capture_output=True,text=True).stdout.split()
changed_migs = {(p.split('/')[1], os.path.basename(p)[:-3]) for p in diff if re.match(r"apps/\w+/migrations/\d{4}_\w+\.py$", p)}
changed_files = set(diff)
def old_classes(f):
    r = subprocess.run(["git","show",f"{base}:{f}"],capture_output=True,text=True)
    if r.returncode: return {}
    t = ast.parse(r.stdout)
    return {n.name: ast.get_source_segment(r.stdout, n) for n in t.body if isinstance(n, ast.ClassDef)}
sel, skip = [], []
for f in sorted(glob.glob("apps/*/tests*.py")):
    src = open(f).read()
    if 'tag("migration")' not in src and "tag('migration')" not in src: continue
    tree = ast.parse(src)
    for node in tree.body:
        if not isinstance(node, ast.ClassDef): continue
        tagged = any(isinstance(d, ast.Call) and getattr(d.func,'id','')=='tag' and any(getattr(a,'value',None)=='migration' for a in d.args) for d in node.decorator_list)
        if not tagged: continue
        seg = ast.get_source_segment(src, node)
        refs = {(m.group(1), m.group(2)) for m in re.finditer(r'\(\s*"(\w+)"\s*,\s*"(\d{4}_\w+)"\s*\)', seg)}
        hit = refs & changed_migs
        before = old_classes(f) if f in changed_files else None
        cls_changed = before is not None and before.get(node.name) != seg
        why = ("subject migration changed: " + ",".join(f"{a}.{n[:4]}" for a,n in sorted(hit))) if hit else ("test class new or changed" if cls_changed else "")
        (sel if why else skip).append((f, node.name, why, sorted(refs)[:3]))
for s in sel: print("RUN ", s[0], s[1], "|", s[2])
print(len(sel), "run,", len(skip), "skipped")

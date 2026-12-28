"""Scan every migration file for special operations; print one line per file with the hits."""
import ast, re, sys, pathlib, json
root = pathlib.Path(sys.argv[1])
PATTERNS = {
    "RunPython": r"\bRunPython\b",
    "RunSQL": r"\bRunSQL\b",
    "SeparateDatabaseAndState": r"SeparateDatabaseAndState",
    "cursor": r"\bcursor\b",
    "schema_editor.execute": r"schema_editor\.execute|\.execute\(",
    "vendor": r"\bvendor\b|connection\.vendor|features\.",
    "opclasses": r"opclasses",
    "GinIndex": r"GinIndex|GistIndex|BrinIndex|HashIndex|BTreeIndex",
    "functional_index": r"Index\(\s*(?:[A-Z]\w*\(|F\(|Lower|Upper)",
    "Extension": r"CreateExtension|TrigramExtension|BtreeGinExtension|HStoreExtension|UnaccentExtension|CryptoExtension",
    "db_table": r"db_table|AlterModelTable",
    "db_comment": r"db_comment|db_table_comment|AlterModelTableComment",
    "db_collation": r"db_collation",
    "db_default": r"db_default",
    "db_tablespace": r"db_tablespace",
    "AddConstraint": r"AddConstraint|RemoveConstraint",
    "AddIndex": r"AddIndex|RemoveIndex|RenameIndex",
    "sequence": r"(?i)sequence|setval|RESTART",
    "managed_false": r"\"managed\":\s*False|'managed':\s*False",
    "proxy": r"\"proxy\":\s*True",
    "elidable": r"elidable",
    "atomic_false": r"atomic\s*=\s*False",
    "run_before": r"run_before",
    "replaces": r"^\s*replaces\s*=",
    "initial": r"^\s*initial\s*=",
}
files = sorted(p for p in root.glob("apps/*/migrations/*.py") if p.name != "__init__.py")
out = {}
for p in files:
    src = p.read_text()
    hits = [k for k, pat in PATTERNS.items() if re.search(pat, src, re.M)]
    # imports
    tree = ast.parse(src)
    imports = []
    custom_ops = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                imports.append(a.name)
        elif isinstance(node, ast.ImportFrom):
            mod = ("." * node.level) + (node.module or "")
            imports.append(mod + ":" + ",".join(a.name for a in node.names))
        elif isinstance(node, ast.ClassDef) and node.name != "Migration":
            custom_ops.append(node.name)
    nonstd = [i for i in imports if not (
        i.startswith("django.db") or i.startswith("django.conf:settings")
        or i in ("django.db.models.deletion", "django.core.validators", "django.utils.timezone", "decimal", "datetime",
                 "uuid", "django.contrib.auth.validators", "django.contrib.auth.models")
        or i.startswith("decimal:") or i.startswith("datetime:") or i.startswith("django.core.validators")
        or i.startswith("django.utils.timezone") or i.startswith("django.contrib.auth.models:")
        or i.startswith("django.contrib.auth.validators") or i.startswith("django.db.models.deletion")
    )]
    if custom_ops:
        hits.append("class:" + ",".join(custom_ops))
    if nonstd:
        hits.append("import:" + ";".join(nonstd))
    out[str(p.relative_to(root))] = hits
json.dump(out, open(sys.argv[2], "w"), indent=1)
for k, v in out.items():
    v2 = [h for h in v if h not in ("initial", "AddIndex", "AddConstraint", "db_table")]
    if v2:
        print(k, "|", " ".join(v))

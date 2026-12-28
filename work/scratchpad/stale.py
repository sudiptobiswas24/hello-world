import ast
from apps.core.management.commands.audit_invariants import Command, app_sources
cmd = Command()
sources = app_sources()
askers = cmd._rule_askers(sources)
pat = cmd._calls_to(askers)
text = sources["gst"]
for path, t in text.items():
    if path.name != "models.py" and "selfinv" not in path.name and "reverse" not in path.name:
        pass
    for cls in (n for n in ast.walk(ast.parse(t)) if isinstance(n, ast.ClassDef) and n.name == "SelfInvoice"):
        for fn in cls.body:
            if isinstance(fn, ast.FunctionDef) and fn.name == "issue":
                code = cmd._code(fn)
                for m in pat.finditer(code):
                    name = m.group(0).rstrip("(").split(".")[-1]
                    print(path, "matches", m.group(0), "->", askers.get(name))

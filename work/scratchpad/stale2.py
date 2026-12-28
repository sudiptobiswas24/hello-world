import ast
from apps.core.management.commands.audit_invariants import Command, app_sources
cmd = Command()
sources = app_sources()
functions = []
for files in sources.values():
    for path, text in files.items():
        if "test" in path.name or "migrations" in path.parts or "management" in path.parts:
            continue
        functions += [(fn.name, path, cmd._code(fn)) for fn in ast.parse(text).body if isinstance(fn, ast.FunctionDef)]
askers = {n: p.stem for n, p, c in functions if cmd._asks_the_rule(c, None)}
chain = {n: "direct" for n in askers}
while True:
    calls = cmd._calls_to(askers)
    more = {}
    for n, p, c in functions:
        if n not in askers and calls.search(c):
            more[n] = p.stem
            chain[n] = f"{p} via {calls.search(c).group(0)}"
    if not more:
        break
    askers.update(more)
def trace(name, depth=0):
    print("  " * depth, name, chain.get(name))
    via = chain.get(name, "")
    if " via " in via and depth < 8:
        trace(via.split(" via ")[1].rstrip("(").split(".")[-1], depth + 1)
trace("take_credit")

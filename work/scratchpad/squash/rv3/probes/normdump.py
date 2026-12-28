"""normdump.py IN OUT APPROLE DB: pg_dump --schema-only text, comments/blank/SET/\\restrict dropped, the lines inside each
CREATE TABLE body sorted with their trailing commas removed, role and db names masked."""
import re, sys
src, out, approle, db = sys.argv[1:5]
lines = open(src).read().splitlines()
res, body = [], None
for line in lines:
    if line.startswith("--") or not line.strip() or line.startswith("\\restrict") or line.startswith("\\unrestrict"):
        continue
    if line.startswith("SET ") or line.startswith("SELECT pg_catalog.set_config"):
        continue
    if approle != "none":
        line = line.replace(approle, "APPROLE")
    line = line.replace(db, "DBNAME")
    if body is not None:
        if line.startswith(")"):
            res += sorted(body)
            res.append(line)
            body = None
        else:
            body.append(line.rstrip(","))
        continue
    res.append(line)
    if re.match(r"CREATE (UNLOGGED )?TABLE ", line) and line.rstrip().endswith("("):
        body = []
open(out, "w").write("\n".join(res) + "\n")
print(src, len(lines), "lines;", len(res), "normalised")

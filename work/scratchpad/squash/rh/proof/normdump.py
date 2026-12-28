"""pg_dump --schema-only, normalised only for column order and comments: print the normalised text.

Removed: comment lines (-- ...), blank lines, and psql's \\restrict/\\unrestrict lines (a random key per dump,
PostgreSQL 16.10 on). Sorted: the lines inside each CREATE TABLE ( ... ) body (column order). Nothing else.
"""
import re, sys

text = open(sys.argv[1]).read()
out, body, head = [], None, None
for line in text.splitlines():
    if line.startswith("--") or not line.strip() or line.startswith(("\\restrict", "\\unrestrict")):
        continue
    if body is not None:
        if line.startswith(");") or re.match(r"^\)( [A-Z].*)?;$", line):
            out.append(head)
            out += sorted(l.rstrip(",") for l in body)
            out.append(line)
            body = None
        else:
            body.append(line)
        continue
    if re.match(r"^CREATE (UNLOGGED )?TABLE .* \($", line):
        head, body = line, []
        continue
    out.append(line)
print("\n".join(out))

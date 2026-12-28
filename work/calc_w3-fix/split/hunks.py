"""Split the worktree's diff into hunks by file; print or assemble a patch from chosen hunks.

python3 hunks.py list FULL.patch
python3 hunks.py pick FULL.patch OUT.patch 'path:0,2' 'path2:*'
"""
import re
import sys


def parse(text):
    files = []
    for chunk in re.split(r"(?m)^(?=diff --git )", text):
        if not chunk.strip():
            continue
        head, *hunks = re.split(r"(?m)^(?=@@ )", chunk)
        path = re.match(r"diff --git a/(\S+) b/", head).group(1)
        files.append((path, head, hunks))
    return files


def main():
    mode, source = sys.argv[1], sys.argv[2]
    files = parse(open(source).read())
    if mode == "list":
        for path, _, hunks in files:
            for index, hunk in enumerate(hunks):
                first = hunk.splitlines()[0]
                changed = [line for line in hunk.splitlines()[1:] if line[:1] in "+-"][:2]
                print(f"{path}:{index} {first[:60]} | {' / '.join(c[:70] for c in changed)}")
        return
    out, picks = sys.argv[3], sys.argv[4:]
    wanted = {}
    for pick in picks:
        path, which = pick.rsplit(":", 1)
        wanted[path] = which
    parts = []
    for path, head, hunks in files:
        if path not in wanted:
            continue
        which = wanted.pop(path)
        chosen = hunks if which == "*" else [hunks[int(i)] for i in which.split(",")]
        parts.append(head + "".join(chosen))
    if wanted:
        raise SystemExit(f"not in the diff: {sorted(wanted)}")
    open(out, "w").write("".join(parts))


main()

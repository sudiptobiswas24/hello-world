"""List or stage hunks of one file's working-tree diff.

  python3 hunks.py list FILE            -> numbered hunks with their first changed lines
  python3 hunks.py stage FILE 0 2 5     -> stage those hunks (git apply --cached)
Run from the worktree root.
"""
import subprocess
import sys


def hunks(path):
    diff = subprocess.run(["git", "diff", "-U3", "--", path], capture_output=True, text=True, check=True).stdout
    lines = diff.splitlines(keepends=True)
    header, out, current = [], [], None
    for line in lines:
        if line.startswith("@@"):
            if current:
                out.append(current)
            current = [line]
        elif current is None:
            header.append(line)
        else:
            current.append(line)
    if current:
        out.append(current)
    return header, out


def main():
    action, path, *picks = sys.argv[1:]
    header, found = hunks(path)
    if action == "list":
        for i, hunk in enumerate(found):
            changed = [l.rstrip("\n") for l in hunk[1:] if l[:1] in "+-"][:4]
            print(f"[{i}] {hunk[0].strip()}")
            for l in changed:
                print("      " + l[:150])
        return
    chosen = [found[int(p)] for p in picks]
    patch = "".join(header) + "".join("".join(h) for h in chosen)
    subprocess.run(["git", "apply", "--cached", "--recount", "-"], input=patch, text=True, check=True)
    print(f"staged {len(chosen)} hunk(s) of {path}")


main()

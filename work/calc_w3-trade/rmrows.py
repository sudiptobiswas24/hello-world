"""Remove register rows: python3 rmrows.py O829 O837 ... (run from the worktree root)."""
import sys
ids = sys.argv[1:]
path = "docs/RISKS.md"
lines = open(path).read().splitlines(keepends=True)
kept = [l for l in lines if not any(l.startswith(f"| {i} |") for i in ids)]
gone = len(lines) - len(kept)
assert gone == len(ids), (gone, ids)
open(path, "w").write("".join(kept))
print("removed", gone)

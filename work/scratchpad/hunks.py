"""Stage chosen hunks of the working tree's diff: hunks.py <file> <keyword>... stages the hunks of <file> holding
any keyword (or every hunk when the only keyword is ALL)."""
import subprocess, sys

path, words = sys.argv[1], sys.argv[2:]
diff = subprocess.run(["git", "diff", "-U0", "--", path], capture_output=True, text=True, check=True).stdout
head, hunks, current = [], [], None
for line in diff.splitlines(keepends=True):
    if line.startswith("@@"):
        current = [line]; hunks.append(current)
    elif current is None:
        head.append(line)
    else:
        current.append(line)
chosen = [h for h in hunks if words == ["ALL"] or any(w in "".join(h) for w in words)]
print(f"{path}: {len(chosen)} of {len(hunks)} hunks")
if chosen:
    patch = "".join(head) + "".join("".join(h) for h in chosen)
    subprocess.run(["git", "apply", "--cached", "--unidiff-zero", "-"], input=patch, text=True, check=True)

"""Stage chosen hunks of one file's working-tree diff into the index, the tree untouched.
python3 stage_hunks.py <file> <context> <hunk numbers from 1, comma separated | list>"""
import subprocess, sys

path, context, which = sys.argv[1], sys.argv[2], sys.argv[3]
diff = subprocess.run(["git", "diff", f"-U{context}", "--", path], capture_output=True, text=True, check=True).stdout
lines = diff.splitlines(keepends=True)
head, hunks, current = [], [], None
for line in lines:
    if line.startswith("@@"):
        current = [line]
        hunks.append(current)
    elif current is None:
        head.append(line)
    else:
        current.append(line)
if which == "list":
    for n, hunk in enumerate(hunks, 1):
        print(n, hunk[0].strip(), "".join(hunk[1:6])[:300].replace("\n", " | "))
    sys.exit(0)
chosen = [int(n) for n in which.split(",")]
patch = "".join(head) + "".join("".join(hunks[n - 1]) for n in chosen)
subprocess.run(["git", "apply", "--cached", "--recount", "-"], input=patch, text=True, check=True)
print("staged", path, chosen)

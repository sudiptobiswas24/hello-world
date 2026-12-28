"""Stage given content for a path, the working tree untouched.
python3 put.py <path> <content file>            stage that content
python3 put.py --rows <O id> [<O id> ...]       stage docs/RISKS.md as the index holds it, less those rows"""
import subprocess, sys

def stage(path, data):
    sha = subprocess.run(["git", "hash-object", "-w", "--stdin"], input=data, capture_output=True, check=True).stdout.decode().strip()
    subprocess.run(["git", "update-index", "--add", "--cacheinfo", f"100644,{sha},{path}"], check=True)
    print("staged", path, sha[:10])

if sys.argv[1] == "--rows":
    path = "docs/RISKS.md"
    text = subprocess.run(["git", "show", f":{path}"], capture_output=True, check=True).stdout.decode()
    lines = text.splitlines(keepends=True)
    gone = [line for line in lines if any(line.startswith(f"| {row} |") for row in sys.argv[2:])]
    assert len(gone) == len(sys.argv[2:]), (len(gone), sys.argv[2:])
    stage(path, "".join(line for line in lines if line not in gone).encode())
    print("removed", [line[:8] for line in gone])
else:
    stage(sys.argv[1], open(sys.argv[2], "rb").read())

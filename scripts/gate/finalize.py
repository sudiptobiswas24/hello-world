"""
After one full gate on the newest commit, write every unpushed commit's
Gate line and replay the chain with identical trees. Pushing is a
separate, explicit step; a tip holding apps/core/squash_guard.py is refused
until origin has the tag it names (tagcheck.py): push the tag first.

    python3 scripts/gate/finalize.py <pushed base sha> <gated tip sha> <gate prefix>

Run it in the gate worktree ($GATE_TREE, default this repository), which
must be clean. Each commit in base..tip carries the placeholder line
"Gate: {GATE}" exactly once, or, if it changes nothing outside docs/, the
line "Gate: documentation only (docs/). No application code or test
changed.", which is kept as written. The tip gets the full Gate line; the others
say they were gated with it. The replayed tip's tree must equal the
gated one, or nothing is printed as done.
"""
import os
import pathlib
import subprocess
import sys
import tempfile

HERE = pathlib.Path(__file__).resolve().parent
TREE = os.environ.get("GATE_TREE", str(HERE.parent.parent))
base, tip, prefix = sys.argv[1:4]
# "hotfix" after the prefix: the Gate line is the hotfix lane's (lane.sh hotfix), and says so.
mode = sys.argv[4:5]
DOCS_ONLY = "Gate: documentation only (docs/). No application code or test changed."


def git(*args):
    done = subprocess.run(["git", "-C", TREE, "-c", "user.name=Claude", "-c", "user.email=noreply@anthropic.com",
                           *args], capture_output=True, text=True)
    if done.returncode:
        raise SystemExit(f"git {' '.join(args)} failed:\n{done.stdout}\n{done.stderr}")
    return done.stdout.strip()


line = subprocess.run(["python3", str(HERE / "gateline.py"), prefix, *mode], capture_output=True, text=True)
if line.returncode or not line.stdout.startswith("Gate: "):
    raise SystemExit(f"no Gate line: {line.stdout}{line.stderr}")
full = line.stdout.strip()
if git("status", "--short"):
    raise SystemExit(f"{TREE} is not clean")
# Full ids: the tip is matched against `git log`'s full ids below, and a
# short one never matched, so the gated tip was told it was not run (g17).
base, tip = git("rev-parse", base), git("rev-parse", tip)
# A tip holding the squash guard is pushed only once origin has the tag it sends a part-way database to
# (squash review SQ2): the push of the branch does not carry it.
sys.path.insert(0, str(HERE))
import tagcheck  # noqa: E402

untagged = tagcheck.problem(tip, TREE)
if untagged:
    raise SystemExit(untagged)
# A mig lane run with GATE_BASE skipped apps on the strength of a range. It must be this gate's range:
# ending at the gated tip, and starting at the pushed base or before it, so no commit pushed is left out.
needed = os.path.join(os.environ.get("GATE_LOGS", "/tmp/gate-logs"), f"{prefix}_mig", "needed.txt")
if os.path.exists(needed):
    mig_base, _, mig_tip = open(needed).readline().split()[1].partition("..")
    if mig_tip != tip:
        raise SystemExit(f"the migration lane ran on {mig_tip[:7]}, not the gated tip {tip[:7]}")
    if subprocess.run(["git", "-C", TREE, "merge-base", "--is-ancestor", mig_base, base]).returncode:
        raise SystemExit(f"the migration lane skipped apps unchanged since {mig_base[:7]}, which is not the pushed "
                         f"base {base[:7]} nor before it: run it again with GATE_BASE={base[:7]}")
commits = git("log", "--reverse", "--format=%H", f"{base}..{tip}").split()
subject = git("log", "-1", "--format=%s", tip)
git("checkout", "-q", base)
for sha in commits:
    body = git("log", "-1", "--format=%B", sha)
    if body.count("Gate: {GATE}") == 0 and body.count(DOCS_ONLY) == 1:
        # A commit that changes docs/ alone may say so instead of waiting for a gate; g25 carried nine.
        # It is replayed as written, and only if it is true.
        outside = [f for f in git("diff-tree", "--no-commit-id", "--name-only", "-r", sha).split()
                   if not f.startswith("docs/")]
        if outside:
            raise SystemExit(f"{sha[:7]} says documentation only and changes {outside}")
        git("cherry-pick", sha)
        continue
    if body.count("Gate: {GATE}") != 1:
        raise SystemExit(f"{sha[:7]} has no single Gate placeholder, nor a true documentation-only line")
    gate = full if sha == tip else (
        f"Gate: not run on this commit by itself. Gated once with the {len(commits) - 1} commits pushed with it, "
        f"at the newest of them (\"{subject}\"): {full[len('Gate: '):]}")
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as message:
        message.write(body.replace("Gate: {GATE}", gate) + "\n")
    git("cherry-pick", sha)
    git("commit", "-q", "--amend", "-F", message.name)
new_tip = git("rev-parse", "HEAD")
if subprocess.run(["git", "-C", TREE, "diff", "--quiet", tip, new_tip]).returncode:
    raise SystemExit("the replayed tip's tree differs from the gated one")
print("gated tree, new tip", new_tip)
print(git("log", "--format=%h %s", f"{base}..{new_tip}"))

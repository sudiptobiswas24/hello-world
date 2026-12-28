"""
Before a tip holding the squash guard is pushed, the tag it sends a part-way database to must be on origin.

    python3 scripts/gate/tagcheck.py <tip>      # prints what is wrong and exits 1, or exits 0 saying nothing

A database stopped part-way through the history before the squash of 2026 (O879) is refused by
apps/core/squash_guard.py, whose words, and RUNBOOK.md, send the plant to `git fetch --tags` and
`git checkout pre-squash-2026`. A push of the branch alone does not carry the tag, and a plant one migration
short would then have nowhere to go: web refuses to start (squash review SQ2). finalize.py asks this before it
writes the Gate lines, so the tag is pushed first: `git push origin <tag>`, then the branch.

Needs git and the remote, not Django. The tag is read from the guard at the tip (BEFORE_THE_SQUASH), and must
name the same commit on origin as here, a commit in the tip's history.
"""
import os
import pathlib
import re
import subprocess
import sys

HERE = pathlib.Path(__file__).resolve().parent
TREE = os.environ.get("GATE_TREE", str(HERE.parent.parent))
GUARD = "apps/core/squash_guard.py"


def git(tree, *args):
    return subprocess.run(["git", "-C", tree, *args], capture_output=True, text=True)


def problem(tip, tree=TREE, remote="origin"):
    """What stops `tip` being pushed to `remote` for want of the tag, or None."""
    held = git(tree, "show", f"{tip}:{GUARD}")
    if held.returncode:
        return None
    named = re.search(r'^BEFORE_THE_SQUASH = "([^"]+)"', held.stdout, re.M)
    if named is None:
        return f"{GUARD} at {tip[:7]} names no tag in BEFORE_THE_SQUASH, so none can be checked on {remote}"
    tag = named.group(1)
    here = git(tree, "rev-parse", "--verify", "--quiet", f"refs/tags/{tag}^{{commit}}")
    if here.returncode:
        return f"{GUARD} sends a part-way database to the tag {tag}, which is not in {tree}: fetch it or make it"
    commit = here.stdout.strip()
    if git(tree, "merge-base", "--is-ancestor", commit, tip).returncode:
        return f"the tag {tag} names {commit[:7]}, which is not in the history of {tip[:7]}"
    listed = git(tree, "ls-remote", "--tags", remote, f"refs/tags/{tag}", f"refs/tags/{tag}^{{}}")
    if listed.returncode:
        return f"git ls-remote {remote} failed, so the tag {tag} cannot be checked there: {listed.stderr.strip()}"
    refs = dict(reversed(line.split("\t")) for line in listed.stdout.splitlines() if "\t" in line)
    there = refs.get(f"refs/tags/{tag}^{{}}", refs.get(f"refs/tags/{tag}"))
    if there != commit:
        found = f"has it at {there[:7]}" if there else "does not have it"
        return (f"{tip[:7]} holds {GUARD}, which sends a database stopped part-way to the tag {tag} "
                f"({commit[:7]}), and {remote} {found}: `git push {remote} {tag}` first, then the branch")
    return None


if __name__ == "__main__":
    tip = git(TREE, "rev-parse", "--verify", f"{sys.argv[1]}^{{commit}}")
    if tip.returncode:
        raise SystemExit(f"no commit {sys.argv[1]}: {tip.stderr.strip()}")
    found = problem(tip.stdout.strip())
    if found:
        raise SystemExit(found)

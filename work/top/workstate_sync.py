"""Copy the working files that live outside any worktree (reports, gate and check logs, chain scripts, workflow
scripts, the HANDOFF drafts, current scenario tables) into /home/user/work/workstate/work/, so the snapshot loop
pushes them to claude/erp-wip-workstate. A container lost during a long usage-limit pause loses /home/user/work;
this keeps what a new session needs to resume. .log files get .txt added (the repository ignores *.log)."""
import glob, os, shutil, sys, time
W = "/home/user/work"
DST = os.path.join(W, "workstate", "work")
SOURCES = ["reports", "gate_g135w", "info_44b22f8a", "calc_w3-*", "calc_g134"]
EXTRA = [("/tmp/claude-0/s/887869910331/scratchpad", "scratchpad"),
         ("/root/.claude/projects/-home-user-hello-world/2ec41226-46f2-5ea2-a139-e69651007cc2/workflows/scripts",
          "workflow_scripts")]
MAX = 5 * 1024 * 1024

def keep(path):
    return os.path.isfile(path) and os.path.getsize(path) <= MAX and ".sqlite3" not in path and "/__pycache__/" not in path

def copy(src, dst):
    if dst.endswith(".log"):
        dst += ".txt"
    os.makedirs(os.path.dirname(dst), exist_ok=True)
    if not os.path.exists(dst) or os.path.getmtime(src) > os.path.getmtime(dst) or os.path.getsize(src) != os.path.getsize(dst):
        shutil.copy2(src, dst)

def once():
    for f in glob.glob(os.path.join(W, "*")):
        if os.path.isfile(f) and keep(f):
            copy(f, os.path.join(DST, "top", os.path.basename(f)))
    for pat in SOURCES:
        for d in glob.glob(os.path.join(W, pat)):
            for root, _, files in os.walk(d):
                for n in files:
                    p = os.path.join(root, n)
                    if keep(p):
                        copy(p, os.path.join(DST, os.path.relpath(p, W)))
    for src, name in EXTRA:
        for root, dirs, files in os.walk(src):
            if name == "scratchpad":
                # Only the scratchpad's own files and its squash notes: the rest is throwaway copies of trees.
                dirs[:] = [d for d in dirs if root == src and d == "squash" or root != src]
            for n in files:
                p = os.path.join(root, n)
                if keep(p):
                    copy(p, os.path.join(DST, name, os.path.relpath(p, src)))

if __name__ == "__main__":
    every = int(sys.argv[1]) if len(sys.argv) > 1 else 0
    while True:
        try:
            once()
        except Exception as e:  # keep looping; say what failed
            print(time.strftime("%H:%M:%S"), "sync failed:", e, flush=True)
        if not every:
            break
        time.sleep(every)

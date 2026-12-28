#!/bin/bash
# commit_state.sh PREV X : in the main worktree, commit the prepared tree of X on top of HEAD, whose tree must be PREV's.
set -e
prev=$1; x=$2; C=/home/user/work/calc_w3-trade
cd /home/user/work/w3-trade
[ "$(git rev-parse HEAD^{tree})" = "$(cat $C/idx/$prev.tree)" ] || { echo "HEAD is not at $prev"; exit 1; }
grep -q "^exit 0" $C/p3b/${x}_audit.txt && grep -q "No invariant findings" $C/p3b/${x}_audit.txt || { echo "audit of $x not clean"; exit 1; }
grep -q "No changes detected" $C/p3b/${x}_mm.txt || { echo "migrations of $x not clean"; exit 1; }
git read-tree "$(cat $C/idx/$x.tree)"
git -c user.name=Claude -c user.email=noreply@anthropic.com commit -q -F $C/commit3b/$x.txt
[ "$(git rev-parse HEAD^{tree})" = "$(cat $C/idx/$x.tree)" ] && git log --oneline -1

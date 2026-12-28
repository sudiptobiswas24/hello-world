#!/bin/bash
# at.sh WORKTREE STATE : put the worktree's index and files at the prepared tree of STATE (no commit made).
wt=$1; state=$2
cd "$wt" || exit 2
git checkout -q -- . && git clean -fdq apps docs frontend/src && git read-tree -u --reset "$(cat /home/user/work/calc_w3-trade/idx/$state.tree)" && git status --short | head -3

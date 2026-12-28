#!/bin/bash
# pick_range.sh <range>: cherry-pick, resolving docs/RISKS.md conflicts row-wise; stop on any other conflict.
set -u
G="git -c user.name=Claude -c user.email=noreply@anthropic.com"
$G cherry-pick "$1" || true
while [ -f "$(git rev-parse --git-path CHERRY_PICK_HEAD)" ]; do
  U=$(git diff --name-only --diff-filter=U)
  if [ -z "$U" ]; then  # empty pick
    echo "EMPTY: $(git log --oneline -1 CHERRY_PICK_HEAD)"; exit 3
  fi
  if [ "$U" != "docs/RISKS.md" ]; then echo "STOP: conflict in: $U"; exit 2; fi
  git checkout --conflict=diff3 docs/RISKS.md || exit 4
  python3 /home/user/work/resolve_rows.py docs/RISKS.md || exit 5
  if grep -qE '^(<<<<<<<|\|\|\|\|\|\|\||=======|>>>>>>>)( |$)' docs/RISKS.md; then echo "MARKERS LEFT"; exit 6; fi
  git add docs/RISKS.md && GIT_EDITOR=true $G cherry-pick --continue || true
done
echo "DONE at $(git log --oneline -1 | cut -c1-90)"

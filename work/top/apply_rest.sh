cd /home/user/work/w1-int
while true; do
  if git diff --name-only --diff-filter=U | grep -q .; then
    u=$(git diff --name-only --diff-filter=U)
    if [ "$u" = "docs/RISKS.md" ] && ! sed -n '/^<<<<<<</,/^>>>>>>>/p' docs/RISKS.md | grep -v '^<<<<<<<\|^=======\|^>>>>>>>\|^| O' | grep -q .; then
      python3 /home/user/work/resolve_risks.py docs/RISKS.md; git add docs/RISKS.md; GIT_EDITOR=true git cherry-pick --continue >/dev/null || exit 1
    else echo "STOP: $u"; exit 1; fi
  fi
  done_list=$(git log --format=%s d5f9b1e4..HEAD); next=""
  for w in inv hr; do for c in $(git -C /home/user/work/w1-$w rev-list --reverse d5f9b1e4..HEAD); do s=$(git log -1 --format=%s $c); grep -qxF "$s" <<<"$done_list" || { next=$c; break 2; }; done; done
  [ -z "$next" ] && { echo ALL DONE; break; }
  echo "pick $(git log -1 --format=%s $next | cut -c1-70)"
  git cherry-pick $next >/dev/null 2>&1
done
git log --oneline d5f9b1e4..HEAD | wc -l

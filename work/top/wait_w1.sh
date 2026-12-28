while :; do
  s=$(grep -c "^exit=" /home/user/work/w1-int-suite.log 2>/dev/null); d=$(grep -c "load_demo exit\|migrate failed" /home/user/work/w1-demo-setup.out 2>/dev/null)
  [ "$s" = 1 ] && [ "$d" = 1 ] && break
  [ "$s" = 1 ] && [ -z "$announced_s" ] && { echo "SUITE DONE $(date -u +%H:%M)"; tail -4 /home/user/work/w1-int-suite.log; announced_s=1; }
  sleep 60
done
echo "BOTH DONE $(date -u +%H:%M)"; tail -4 /home/user/work/w1-int-suite.log; cat /home/user/work/w1-demo-setup.out

for n in "$@"; do :; done
while true; do
  all=1
  for n in "$@"; do
    j=$(gh pr checks $n -R solutionsDigibull/BAM --json bucket,name 2>/dev/null)
    p=$(echo "$j" | grep -o '"bucket":"pending"' | wc -l)
    f=$(echo "$j" | grep -o '"bucket":"fail"' | wc -l)
    ok=$(echo "$j" | grep -o '"bucket":"pass"' | wc -l)
    echo "PR$n pass=$ok pending=$p fail=$f"
    [ "$p" != 0 ] && all=0
  done
  [ $all = 1 ] && break
  sleep 120
done

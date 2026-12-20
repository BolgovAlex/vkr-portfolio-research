#!/bin/sh
# Из корня чистого клона, отдельный новый каталог для проверки
set -eu
out=$1
py=$2
py_n=$3
py_a=$4
mkdir "$out"
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
N=research/mop_dynamic_policy/robust_repricing_n5
A=research/mop_dynamic_policy/daily_exposure_a27
O=research/mop_dynamic_policy/a26_r18
D=research/individual_d23
Z=research/hq_reviews/r18_close
M=dc02f40d0f6042b04ba0924e8da8ca48fec16d28
(
  # В M5 закреплен хеш ROADMAP до появления RU1
  test "$(git rev-parse "$M:S09_M5")" = "$(git rev-parse HEAD:S09_M5)"
  git diff --exit-code HEAD -- S09_M5
  mkdir "$out/m5_tree"
  "$py" -I -S -B - "$M" "$out/m5_tree" <<'PY'
import json, pathlib, subprocess, sys
commit, target = sys.argv[1:]
def git(*args):
    return subprocess.check_output(["git", *args])

manifest = json.loads(git("show", commit+":S09_M5/inputs.json"))
release = git("ls-tree", "-r", "--name-only", commit, "S09_M5").decode().splitlines()
for name in release + list(manifest["files"]):
    file = pathlib.Path(target, name)
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(git("cat-file", "blob", commit+":"+name))
PY
  cd "$out/m5_tree"
  "$py" -I -S -B S09_M5/check.py
) > "$out/M5.log" 2>&1 & m=$!
(
  "$py_n" -I -B "$N/run.py" --root "$PWD" --check
  for f in reference.py review/review_n5_oracle.py review/review_n5.py; do
    name=$(basename "$f" .py)
    case "$name" in
      review_n5_oracle) file=$name.json ;;
      *) file=$name.log ;;
    esac
    "$py_n" -I -B "$N/$f" "$PWD" > "$out/$file"
    cmp "$out/$file" "$N/review/$file"
  done
) > "$out/N5.log" 2>&1 & n=$!
(
  sh "$A/review/review_release.sh" "$PWD" fcad4463a126dda49149830ec7db2f57b8e4d95d "$py_a" "$out/a27_review"
) > "$out/A27.log" 2>&1 & a=$!
(
  "$py" -I -B "$O/shares.py" --check
  "$py" -I -B "$O/usd.py" --check
  "$py" -I -B "$O/review_shares_independent.py"
  "$py" -I -B "$O/review_usd_independent.py"
) > "$out/A26.log" 2>&1 & b=$!
(
  "$py" -B "$D/run_d23.py" --check
  "$py" -B "$D/test_d23.py"
  "$py" -B "$D/independent/verify_d23.py" > "$out/d23.txt"
  cmp "$out/d23.txt" "$D/independent/result.txt"
) > "$out/D23.log" 2>&1 & d=$!
err=0
for item in "D23:$d" "A26:$b" "A27:$a" "N5:$n" "M5:$m"; do
  tag=${item%:*}
  if wait "${item#*:}"; then echo "$tag PASS"
  else echo "$tag STOP" >&2; tail -n 10 "$out/$tag.log" >&2; err=1; fi
done
test "$err" = 0
"$py" -I -S -B "$Z/check.py"

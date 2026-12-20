#!/bin/sh
set -eu
[ "$#" -eq 4 ] || { printf '%s\n' 'Usage: review_release.sh GIT REVIEWED PY OUTPUT'; exit 2; }
review=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=$1 checked=$2 py=$3 out=$4
module=research/mop_dynamic_policy/auction_position_a22
frozen=64b561090943207652e6138ab8dde280ded90d6f
expected=5f66a56e7082161cff3b0393cb4574107db5e581
test "$checked" = "$expected"
test "$(git -C "$repo" rev-parse "$checked^")" = "$frozen"
git -C "$repo" merge-base --is-ancestor "$frozen" "$checked"
git -C "$repo" diff --check "$frozen" "$checked"
mkdir "$out"
git -C "$repo" archive "$checked" "$module" | tar -xf - -C "$out"
src="$out/$module"
printf '%s  %s\n' \
  90026ceadd753076b78565845c0451179bab854dac3e734cdbc2c964f45b1dde "$src/inputs.json" \
  54d50ac92bac5a6f8ef0a1e266767af67463653698813451d7a0d25489df32dc "$src/verify.py" \
  efa3273bcb8774e1faaaa956fd1284bb385d8a5c1dceb66f61015eb71ecbd0a8 "$src/output/receipt.json" \
  | shasum -c -a 256
"$py" -I -B "$review/compare_release.py" "$repo" "$src"
"$py" -I -B "$src/verify.py" --repo "$repo" --check
"$py" -I -B "$src/verify.py" --repo "$repo" --out "$out/reproduced"
"$py" -I -B "$src/probes.py"
diff -rq "$src/output" "$out/reproduced"
printf '%s\n' 'PASS: independent comparison and nine byte-identical published outputs'

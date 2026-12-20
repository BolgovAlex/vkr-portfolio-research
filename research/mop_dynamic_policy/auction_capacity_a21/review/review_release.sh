#!/bin/sh
set -eu
[ "$#" -eq 8 ] || { printf '%s\n' 'Usage: replay.sh GIT BASE HQ REVIEWED PY39 PY313 PYPREP NEW_OUT'; exit 2; }
review_here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
repo=$1 base=$2 hq=$3 checked=$4 py39=$5 py313=$6 prep=$7 out=$8
mod=research/mop_dynamic_policy/auction_capacity_a21
root_rev=f434111fe22c259a61ba0f2f3e01042a452af96c
protocol_rev=36019eb04f0d74e5935959a3b6f7a913c38ab94e
expected=d1e36d053d529f7b8093b728e4ea7bc6f533da71
test "$checked" = "$expected"
test "$(git -C "$repo" rev-parse "$checked^")" = "$protocol_rev"
git -C "$repo" merge-base --is-ancestor "$root_rev" "$protocol_rev"
git -C "$repo" diff --check "$root_rev" "$checked"
mkdir "$out"
git -C "$repo" archive "$checked" "$mod" | tar -xf - -C "$out"
src="$out/$mod"
printf '%s  %s\n' \
   1dfae8c509745aa25f0555a78ef85d40ecb01527062fbd764b8df6701e13dbb1 "$src/inputs.json" \
   773cfbd506d400dba5f96d7058f49924fc73c1b9c1013a4a2693878373b4e6c7 "$src/verify.py" \
   f2b340f0ba84516fcf0b6901da19b875cc94482a29719a7a6121906f0324ff45 "$src/output/receipt.json" \
   54a2a9b4564655cda5a35aad2ce5d6f3ea3593c8c636ee2163fbdaa9eb145d4d "$review_here/check_candidate.py" | shasum -c -a 256
offline() {
    /usr/bin/sandbox-exec -p '(version 1) (allow default) (deny network*)' "$@"
}
offline "$py39" -I -B "$review_here/check_candidate.py" "$hq" "$base" "$repo" "$src" > "$out/independent.log"
tail -n 8 "$out/independent.log"
offline "$py39" -I -B "$src/verify.py" "$base" "$hq" --check
offline "$py39" -I -B "$src/verify.py" "$base" "$hq" --out "$out/py39"
offline "$py313" -I -B "$src/verify.py" "$base" "$hq" --out "$out/py313"
diff -rq "$out/py39" "$out/py313"
diff -rq "$out/py39" "$src/output"
offline "$py39" -I -B "$src/probes.py" "$base" "$hq"
offline "$py313" -I -B "$src/probes.py" "$base" "$hq"
offline "$prep" -I -B "$src/check_hq.py" "$base" "$hq"
printf '%s\n' 'PASS: fresh Git archive, independent replay, six byte-identical outputs on both runtimes, probes and HQ control'

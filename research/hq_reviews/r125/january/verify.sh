#!/bin/sh
set -eu
py=${1:-python3}
j=research/hq_reviews/r125/january
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
shasum -a 256 -c "$j/inputs.sha256" >/dev/null
head -n 6 "$j/../sources.sha256" | shasum -a 256 -c - >/dev/null
"$py" -I -B "$j/test_series.py"
"$py" -I -B "$j/report.py" "$tmp"
cmp "$j/coverage.csv" "$tmp/coverage.csv"
cmp "$j/summary.json" "$tmp/summary.json"

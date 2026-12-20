#!/bin/sh
# В частичной копии сначала получить исходную версию дорожной карты из Git
set -eu
py=$1
p=research/hq_reviews/r22
rev=$("$py" -I -S -B -c 'import json,sys; print(json.load(open(sys.argv[1]))["trees"]["astra"]["commit"])' "$p/inputs.json")
git cat-file blob "$rev:ROADMAP.md" > /dev/null
export GIT_NO_LAZY_FETCH=1 GIT_ALLOW_PROTOCOL=''
"$py" --version
"$py" -I -S -B "$p/join.py"
"$py" -I -S -B "$p/test_join.py"
"$py" -I -S -B "$p/test_inputs.py"

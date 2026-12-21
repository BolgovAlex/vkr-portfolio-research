#!/bin/sh
# Архив и искусственные проверки, без вычисления новых оптимумов
set -eu
py=$1
p=research/hq_reviews/r25
"$py" --version
"$py" -I -S -B "$p/pilot.py" preflight
"$py" -I -S -B "$p/test_pilot.py"

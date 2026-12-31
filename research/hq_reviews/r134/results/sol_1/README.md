# R134, Sol 1

Доказательство и диагностика минимального оборота при прежней доле акций. Расчет использует только r134.feed.signals. Правила, точные формулы и границы изложены в [METHOD.md](METHOD.md), входы в [контракте](../../CONTRACT.md)

В новой частичной копии по описи роли задайте PY, R134_DATA и новый каталог out. Среда CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, threadpoolctl 3.6.0

~~~sh
r=research/hq_reviews/r134/results/sol_1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R134_DATA"
diff -qr "$r/output" "$out"
~~~

В [summary.json](output/summary.json) общий охват, проверка границы и решение пункта 2 плана. [horizons.csv](output/horizons.csv) содержит разложение оборота на двух горизонтах и в поздних 30 месяцах. [transitions.csv](output/transitions.csv) разделяет допущенные переходы и денежные режимы. [years.csv](output/years.csv) и [annual_groups.csv](output/annual_groups.csv) показывают календарные итоги с правилами раскрытия малых групп. Вывод для главы в [section.md](output/section.md), версии и команды в [experiment.json](experiment.json)

Достигающий вектор служит математическим свидетелем одного среза. Доходность, риск, будущий счет и фактическое исполнение для него остаются UNKNOWN

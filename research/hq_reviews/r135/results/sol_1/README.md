# R135, Sol 1

Вызов для штаба r135.results.sol_1.api.predict(s). Возвращает ridge при rank_ok и пустой словарь при недопуске. [Метод](METHOD.md), [контракт](../../CONTRACT.md), [журнал](experiment.json)

Среда CPython 3.13.2, NumPy 2.3.5, SciPy 1.17.0, threadpoolctl 3.6.0. Для повтора нужна новая частичная копия по описи роли, PY и R135_DATA из окружения штаба и новый каталог out

~~~sh
r=research/hq_reviews/r135/results/sol_1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R135_DATA"
diff -qr "$r/output" "$out"
~~~

В [summary.json](output/summary.json) охват, статусы и устойчивость. [comparisons.csv](output/comparisons.csv) содержит парную и четырехмодельную поддержку, [years.csv](output/years.csv) - направления по годам, [coefficients.csv](output/coefficients.csv) - наклоны, [transfers.csv](output/transfers.csv) - счета и ограничения переводов. [Раздел главы](output/section.md) поясняет результат

Допуск ограничен прежними составами J16 и отдельными исходными состояниями H. Доходность новой политики, фактическое исполнение и перенос на независимый период остаются UNKNOWN

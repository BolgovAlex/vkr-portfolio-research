# R151, Sol 4

Точная последняя целая ступень при уменьшении только покупок. Продажи сохранены, неизвестные выпуски остаются замороженными в диапазоне стоимости

[Допуск, общий интерфейс и повтор](../../CONTRACT.md)

~~~sh
r=research/hq_reviews/r151/results/sol_4
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R151_DATA"
~~~

В `api.py` функция `frontier(row, arm, d)` возвращает `status` из KEEP, TRIM и STOP и конечный целый кортеж `n`. При STOP он равен `None`. Допуск вычисляется через общий `feed.scores` при `short=True` и включает равенство на ограничении. Статус покрытия входного плана сохраняется отдельно

[frontier.csv](output/frontier.csv) содержит переходы и счетчики причин только по счету, диапазону, варианту плана и прежнему статусу. В [summary.json](output/summary.json) есть знаменатели, парные исходы и охват по числу разных месяцев. Индивидуальные ступени и количества используются в памяти. [Текст для ВКР](output/section.md) содержит вымышленный пример

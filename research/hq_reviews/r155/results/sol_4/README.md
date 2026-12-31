# R155, Sol 4

Границы строгих превышений при непересекающихся полугодиях и при отдельном требовании хронологии. Вход только через `feed.panel(Path(data))`

[Общий контракт, подготовленная опись и команды повтора](../../CONTRACT.md)

~~~sh
r=research/hq_reviews/r155/results/sol_4
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R155_DATA"
~~~

В `api.py` функция `disjoint(rows)` возвращает `low`, `high` и `ordered` как кортежи целых счетчиков в исходном порядке. Произведения сравниваются как целые числа Python. Решатель получает только индикаторы превышения и запретные ячейки. Хронологическая связь дает исходную диагональ

В [disjoint.csv](output/disjoint.csv) и [summary.json](output/summary.json) только сводные счетчики по счетам. STOP указывает на нарушение контракта входа или сопоставления. При отсутствии проверки будущих исходов и совместимости состояний сохраняется UNKNOWN. [Текст для ВКР](output/section.md)

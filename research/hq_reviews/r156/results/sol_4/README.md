# R156, Sol 4

Проверка кассы и годового VaR95 при разовой плате 0, 10 и 100 б.п. от переданного капитала. Вход только через `feed.panel(Path(data))`

[Общий контракт, опись и команды повтора](../../CONTRACT.md)

~~~sh
r=research/hq_reviews/r156/results/sol_4
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R156_DATA"
~~~

В `api.py` функция `friction(rows)` возвращает счетчики `cash`, `risk`, `both`, `cut` и `residual` на каждой ставке. Суммарная потеря и границы проверяются точными дробями. Снижение до меньшего из исходной доли и двух потолков восстанавливает кассу и риск

В [summary.json](output/summary.json) внутри `books` только счетчики по контракту. В отдельной сводке только наличие точного касания по счету. Нулевой перевод разобран в формуле и тесте. STOP указывает на нарушение условий входа или счета. [Раздел ВКР](output/section.md)

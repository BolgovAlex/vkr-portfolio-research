# R154, Sol 4

Чувствительность чистого эффекта и очередности покупок к условному сдвигу цены. Четыре точки из `feed.SLIPS`, каждый раз `with_close=True` и `rho_pct=0`

[Общий контракт и команды повтора](../../CONTRACT.md)

~~~sh
r=research/hq_reviews/r154/results/sol_4
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R154_DATA"
~~~

В `api.py` функция `friction(rows)` возвращает `mean`, `changed`, `expense` и `equity` по всем 270 переходам одного условия. Чистый эффект имеет знак B минус H. Очередность сравнивается по строгим инверсиям на общих положительных границах покупок относительно нулевого сдвига

[friction.csv](output/friction.csv) и [summary.json](output/summary.json) содержат допущенные средние и счетчики. Проверяется прямая опора и остаток после учета константы, контрастов основной ставки и других открываемых величин на всех выборах четырех из восьми групп месяцев. При подавлении чисел сохраняются счетчики и UNKNOWN. [Текст для ВКР](output/section.md)

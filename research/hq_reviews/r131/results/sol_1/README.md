# R131, Sol 1

Вызов для штаба находится в api.py. solve(matrix, c, e, criterion) принимает конечные сценарии простых изменений в долях и прежние доли от капитала до комиссии. LOG применяется для H и B, MV для M. Возвращаются x, turnover, fee, objective, gap и iterations. Сбой допустимости или проверки зазора дает ValueError. Постановка, формулы и правила сводки приведены в [METHOD.md](METHOD.md)

Авторские тесты работают на искусственных входах. В чистой копии используют опись роли и команды из [контракта](../../CONTRACT.md). PY и R131_DATA задаются окружением штаба. Повтор применения к подготовленным входам возможен в согласованном бюджете

~~~sh
r=research/hq_reviews/r131/results/sol_1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R131_DATA"
diff -qr "$r/output" "$out"
~~~

В [months.csv](output/months.csv) одна строка на сигнал. material_support и material_hhi показывают, какая политика пересекла порог существенности, NO означает разницу внутри порога, UNKNOWN - недоступное сравнение. Положительные машинные остатки тоже входят в счетчик целей. В [summary.json](output/summary.json) сводки по допускам, оценкам, остановкам и общим датам. [section.md](output/section.md) содержит результат для ВКР. Журнал запуска находится в [experiment.json](experiment.json)

Разрешенное применение H и M использует только историческую матрицу и отдельный пустой счет на каждом готовом сигнале. Последующий исход, исполнение и результат непрерывного счета остаются UNKNOWN

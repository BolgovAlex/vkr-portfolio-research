# R132, Sol 1

Механический расчет издержек на сохраненных целях R131. [Метод](METHOD.md), [контракт](../../CONTRACT.md) и [журнал запуска](experiment.json)

Код применяет только разрешенные feed.records, feed.outcomes, feed.actual, feed.fixed и feed.settle. За 300 сигналов проходят восемь настроек издержек по четырем политикам. Решения, прогнозы и состав уже определены R131. Весь опыт относится к разработке, исполнение и точная смена знака внутри интервала остаются UNKNOWN

В чистой копии по описи роли используйте PY и R132_DATA из окружения штаба и новый каталог out

~~~sh
r=research/hq_reviews/r132/results/sol_1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R132_DATA"
diff -qr "$r/output" "$out"
~~~

В [control.csv](output/control.csv) контроль R131, восемь строк с точностью float. В [accounts.csv](output/accounts.csv) результаты счетов на обеих границах, в [pairs.csv](output/pairs.csv) шесть пар на каждой настройке, в [switches.csv](output/switches.csv) интервалы и знаменатели. [summary.json](output/summary.json) содержит статусы и сводку проверок, [section.md](output/section.md) - текст для главы

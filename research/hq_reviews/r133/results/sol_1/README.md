# R133, Sol 1

Штаб импортирует plan(job, order, positions) и demo() из r133.results.sol_1.api. plan возвращает public со счетчиками и статусом, private с локальными инструкциями в долях и USD. demo возвращает открытый JSON одного искусственного примера без чтения входов. [Метод](METHOD.md), [контракт](../../CONTRACT.md), [журнал](experiment.json)

Повтор в новой частичной копии по описи роли, с PY и R133_DATA из окружения штаба и новым каталогом out

~~~sh
r=research/hq_reviews/r133/results/sol_1
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1 MKL_NUM_THREADS=1 VECLIB_MAXIMUM_THREADS=1
"$PY" -I -B -m unittest discover -s "$r"
"$PY" -I -B "$r/run.py" "$PWD" "$out" "$R133_DATA"
diff -qr "$r/output" "$out"
~~~

В [signals.csv](output/signals.csv) по одной строке на дату и книгу, в [horizons.csv](output/horizons.csv) оборот, полные выходы, расходы и границы. [section.md](output/section.md) содержит результат для ВКР и ответ комиссии. Искусственный портфель открыт в [demo.json](output/demo.json) и [demo.md](output/demo.md)

Исторический проход использует сохраненные цели и оценки из допустимых потоков. Подтверждение расходуемых денег, целые количества на первом сигнале и фактическое исполнение остаются UNKNOWN

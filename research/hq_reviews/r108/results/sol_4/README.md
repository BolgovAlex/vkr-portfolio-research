# R108 Sol 4. Ширина истории PRC

Входы на ревизии 4ec07aa85de147d61ef600b8871ab3138ecef435, [месяцы](../../shared/months.csv) и [корзины площадки и размера](../../reference/groups.csv). SHA-256 [описи входов](../../sol_4.sha256) 5ad27ab072cd810019b3be9bebd1079fb4c041d67dda6d8e9a5bec18b16edb63

Чистая функция analyze(month_rows, group_rows) в [price_coverage.py](price_coverage.py) принимает записи с целыми счетчиками или None. Ключ групповой записи - дата сигнала, код площадки и размер. decompose возвращает отдельные части дефицита и границы по заданной корзине на дату. Чтение и запись выполняет [run.py](run.py)

В статистике единица - пара PERMNO и месячного сигнала. В CSV UNKNOWN означает недостаточно данных для значения, явный ноль означает известный счетчик. Статус UNKNOWN в size обозначает корзину выпусков с неизвестным размером. Доли вычислены как отношения сумм, нулевой знаменатель дает UNKNOWN. В таблице порогов alone_bridges_observed считает месяцы, где одной площадки хватает для смены исхода. Necessary_on_switches_observed считает месяцы, где исключение прибавки площадки возвращает провал порога

## Повтор из корня частичной копии

Проверено на CPython 3.13.16 со стандартной библиотекой. Нужны файлы из [sol_4-paths.txt](../../sol_4-paths.txt) и каталог этой роли

~~~sh
r=research/hq_reviews/r108/results/sol_4
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r108/sol_4.sha256
python3.13 -W error -I -B -m unittest discover -s "$r"
python3.13 -W error -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

## Материалы

- [Корзины за 25, 35, 40 и 50 лет](output/groups.csv), [годовые суммы](output/annual.csv), [вклады и границы](output/breakdown.csv)
- [Месяцы](output/monthly.csv), [крупнейшие разрывы](output/peaks.csv) и [проверки порогов](output/thresholds.csv)
- [Сводка и статусы](output/summary.json), [раздел ВКР](output/section.md)

На 25 годах strict full покрывает 968 556 из 1 406 607 пар, signed покрывает 1 303 683. На пороге 3 000 число пройденных месяцев меняется с 266 до 300. Цены сделок, глубина, проскальзывание и историческая доступность версии UNKNOWN. Рыночный расчет STOP, пройденных годовых счетов по этому срезу нет

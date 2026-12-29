# R108, Sol 3 - прежние позиции вне списка и положительный PRC

База `4ec07aa85de147d61ef600b8871ab3138ecef435`. Использованы `shared/months.csv` и `reference/changes.csv` из личной описи. Повтор проверен на CPython 3.13.16 со стандартной библиотекой. Хеши описи и входов в [summary.json](output/summary.json)

## Вызов

`flows.py` загружается отдельно через `importlib`. `classify_full(initial_full, transition)` принимает исходную численность full и точные семь полей `full_*` из `reference/changes.csv`. Возвращает шесть счетчиков, совместно делящих исходное множество. `overlap_bounds(total, marked, held)` дает точные целые края пересечения, `holdings_witness(cells, held, held_no_positive)` распределяет удерживаемых между шестью категориями. Неизвестный вход или слишком малое множество дает `ValueError` с `UNKNOWN`, противоречие дает `STOP`

~~~python
from flows import overlap_bounds
assert overlap_bounds(8, 3, 6) == (1, 3)
~~~

## Повтор из корня короткой копии

~~~sh
r=research/hq_reviews/r108/results/sol_3
out=$(mktemp -d)/result
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

## Выходы

- [transitions.csv](output/transitions.csv) - обязательные поля по четырем окнам. [flows.csv](output/flows.csv) содержит каждый переход и последний сигнал с пустыми полями следующей даты. `base_kept_positive` и `base_off_positive` относятся ко всему исходному n, остальные ячейки соответствующей разбивки относятся к исходному full
- [transition_details.csv](output/transition_details.csv), [years.csv](output/years.csv), [peaks.csv](output/peaks.csv) и [year_boundaries.csv](output/year_boundaries.csv) - численности по окнам и годам, максимумы с обоими сигналами и переходы через конец года. Год относится к исходному месяцу управления. Доли вычислены как отношения сумм
- [baskets.csv](output/baskets.csv) и [attaining_baskets.csv](output/attaining_baskets.csv) - суммы локальных границ для корзин из 8, 16, 50 и 100 разных выпусков, в том числе по группе без положительного PRC вне списка. Последняя таблица дает достигающие заполнения категорий на наблюдаемом пиковом переходе
- [section.md](output/section.md) - доказательство разложения, границы числа пустых PRC и условия переноса состояния. Подтвержденные продажи, прекращение обращения, начисления и даты доступности денег остаются UNKNOWN. Рыночный счет STOP

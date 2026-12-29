# R107, Sol 3 - входы, возвраты и уходы ключей панели

База `41c6a3e63de62241b6c69bc1e7a25a1d239f1636`. Повтор проверен на CPython 3.13.16 со стандартной библиотекой. Хеши описи и входов в [summary.json](output/summary.json). Использованы только `breadth.csv`, `changes.csv` и `windows.csv` из описи после допуска `METADATA_STOP.md`

## Вызов

`turnover.py` загружается отдельно через `importlib`. Функция `entry_counts` получает число ключей на первом сигнале, число входов по соседним парам внутри окна, число разных ключей за окно, первые появления и возвраты по доступной истории на тех же переходах. `validate_pair` проверяет состав пар и последовательность глубин, в том числе равенство n62 следующего месяца и n61 исходного за вычетом уходов из него. Пустое число сохраняется как `None` или статус `UNKNOWN`. Противоречие дает `ValueError` с `STOP`

~~~python
entry_counts(1, 2, 2, 0, 2)
# {'state_plus_arrivals': 3, 'first_inside_after_initial': 1,
#  'returns_inside_window': 1, 'returns_after_prehistory': 1}
~~~

## Повтор из корня короткой копии

~~~sh
r=research/hq_reviews/r107/results/sol_3
out=$(mktemp -d)/result
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

## Выходы

- [flows.csv](output/flows.csv) - исходные месяцы, соседние переходы и входы на следующем сигнале. Последняя строка фиксирует конечное состояние, исходящий переход пуст
- [turnover.csv](output/turnover.csv) - четыре окна на четырех глубинах. `pairs` считает календарные пары с обоими месяцами внутри окна, `at_start` и `lost` относятся к глубине на исходном сигнале
- [entries.csv](output/entries.csv) - разложение входов на впервые замеченных и вернувшихся, различие между возвратом внутри окна и появлением из предыстории. Первое состояние входит в знаменатель разных ключей, поток входов начинается со второй даты
- [year_boundaries.csv](output/year_boundaries.csv) и [long_exits_by_year.csv](output/long_exits_by_year.csv) - перенос через границу календарного года и 25 годовых разрезов для уходов после 62 месяцев. Год пары определяется по исходному месяцу управления
- [section.md](output/section.md) - доказательство разложения и условия признания открытых прав. Фактические остатки, продажи, начисления и даты доступности денег остаются UNKNOWN. Рыночный счет STOP

Атрибуция данных. Andrew Y. Chen и Tom Zimmermann, *Open Source Cross-Sectional Asset Pricing*, Critical Finance Review 11(2), 2022, с. 207-264. Использован архивный выпуск 2022.03 Open Source Asset Pricing, агрегаты R107 по месяцу и ключу. [Версия поставки](https://huggingface.co/datasets/OpenSourceAP/CrossSection/blob/70893a9868a772cb1f945b22545e59aee5b0fad1/Firm%20Level%20Characteristics/Predictors.parquet), [публикация авторов](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3604626), [заявленные условия CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)

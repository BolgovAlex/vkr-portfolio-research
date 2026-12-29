# R103. Sol 1 - учебный Марковиц и устойчивость H60

Только США и синтетические вызовы целевой функции. Исходная ревизия 30aab08ef3d072174b981a27ac89838aca43eb7d, [опись](../../sol_1.sha256). CPython 3.13 со стандартной библиотекой

## Интерфейс для общей сборки

Файл markowitz.py поддерживает загрузку через importlib без изменения sys.path и без чтения файлов при импорте. Вызов target(nav, old, codes) принимает целый NAV в миллионных USD, кортеж двух неотрицательных целых количеств и строку двух кодов U, N, D. Возвращает кортеж целевых количеств в порядке A, B. Для примера target(100000000000, (750, 400), "NN") возвращает (750, 375). Сведения о следующих ценах, исполнениях и правах не входят в вызов

Фиксированный коэффициент риска равен 10. Отдельная функция target_at_risk применяется только для точной учебной чувствительности на 1-20. None дает ValueError UNKNOWN, неверные типы и противоречия ValueError STOP. Арифметика кандидатов и округление точные

## Повтор

Из корня частичной копии

~~~sh
r=research/hq_reviews/r103/results/sol_1
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r103/sol_1.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

## Выходы

- [target_examples.csv](output/target_examples.csv) и [risk_staircase.csv](output/risk_staircase.csv) - вызовы для стыка и точные ступени целого количества нейтральной бумаги
- [months.csv](output/months.csv) - 600 месяцев, H60, один источник, отсечение истории до января 1996 и пересечения с предыдущим сигналом. Пустое число H60 обозначает UNKNOWN
- [pool.csv.gz](output/pool.csv.gz) - ключи подтвержденного H60 и флаг one_source
- [windows.csv](output/windows.csv) и [coverage_modes.csv](output/coverage_modes.csv) - покрытие и длительность пригодных входов на четырех горизонтах
- [stability.csv](output/stability.csv) и [stable_windows.csv.gz](output/stable_windows.csv.gz) - ретроспективные пересечения на всех окнах 12, 60 и 120 решений, в том числе UNKNOWN и случаи с шириной ниже 16
- [longest.csv](output/longest.csv) и [persistence_witnesses.csv](output/persistence_witnesses.csv) - максимальные последовательные отрезки и достигающие группы из 16 одинаковых пар series и spell
- [summary.json](output/summary.json) и [section.md](output/section.md) - проверка источников, ограничения и материал для ВКР

Модуль pools.py допускает отдельный вызов pool_at на датированной проекции. Для режима полной маски сохраняются только сигналы, у которых нужная предыстория лежит в области маски с 1990 года. Чувствительность к одному источнику рассчитана и на этой ограниченной области. Устойчивые группы являются ретроспективной границей. Рыночный расчет STOP, фактическое исполнение, тождество выпусков и результаты счета UNKNOWN

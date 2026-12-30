# R115 Sol 4. Обращение старого выпуска и датированные отметки

Ревизия 26d2e8be7272e1c9227458281e79719c875ef794. Использованы пять открытых таблиц по [описи](../../sol_4.sha256). SHA-256 описи c9f1a4959dd5dc19bf9aa1f018c9153e350e141a918cd5403a2fd4e3a8009d0e

В [api.py](api.py) функция timeline(row, dates, cutoffs, otc, funds, as_of) принимает одну строку GAP и четыре списка словарей csv.DictReader с тем же event_id. as_of задается календарной датой YYYY-MM-DD. economic_from и inactive_from возвращают наступившие даты строкой или None. Первая относится к установленному преобразованию на границе сессии, вторая к полностью неактивной регулярной сессии. Для COC-B и CBE экономическая граница выведена из датированной конверсии и последующей подтвержденной неактивной сессии. В случае MIR сделка до остановки оставляет полноту неактивной сессии UNKNOWN

mark_kind использует данные выбранного дня. Возможны типы observed_pre_halt_trade, otc_close_secondary_confirmed, otc_end_of_day_quote_corroborated, fund_valuation, archive_positive_prc и UNKNOWN. Свидетельство confirmed_trade_date остается в mark_evidence без вывода о цене. Неподтвержденное OTC-закрытие также сохраняется в mark_evidence. Предыдущая оценка CBE нужна для арифметики пары и впервые учитывается в строке с датой 30.11.2012. Дата доступности исторической версии, первичная цена пропущенного закрытия, доставка права и исполнение остаются UNKNOWN. Расчет счета широкого рынка STOP

## Повтор из корня частичной копии

Проверено на CPython 3.13.2 со стандартной библиотекой. Нужны [файлы описи](../../sol_4-paths.txt) и каталог этой роли

~~~sh
r=research/hq_reviews/r115/results/sol_4
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r115/sol_4.sha256
python3.13 -W error -I -B -m unittest discover -s "$r"
python3.13 -W error -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

## Результаты

- Границы и состояние на первый день каждого из 13 разрывов, даты в разных месяцах и имеющиеся свидетельства. [Интервалы](output/intervals.csv), [отметки по дням](output/marks.csv)
- Четыре наблюдения на переходах OTC и пять пар оценок CBE с точной разностью. Денежное изменение задано в USD на старую акцию, процент использует оценку 29 ноября. [OTC](output/otc_transitions.csv), [CBE](output/cbe_fund_changes.csv)
- Численные итоги, основания и оставшиеся пробелы. [Сводка](output/summary.json), [раздел ВКР](output/section.md)

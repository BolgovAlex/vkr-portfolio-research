# R32 Sol 1. Прием тестового решения

Основание - ревизия 5c626c466e3c95f926b72c2445ac7e75160fbf39 [Задание штаба](../../HQ_REVIEW_R32.md)

Все шесть передач дошли до арифметики в режиме TEST_ONLY с исходными BEGIN и END. Учебные остатки проверены по номеру слота, реальный лимит передан отдельно. Совпали 106 строк количеств, из них 64 ненулевые, и точные резервы покупок до и после ограничения кассой [Квитанции](output/receipts.csv)

## Вызов

`receive(root, slot, account, inventory, inventory_sha256, delivery, *, previous, previous_document_sha256, prefix_sha256, real_limit)` принимает значения учета R31 и четыре части в байтах - targets, decision, origin и prefix. Возвращает scope, authorization, rows и cash. Строки содержат количества до и после ограничения кассой, денежные значения передаются точными дробями [Модуль](consumer.py)

- Вызывающая сторона берет ожидаемый SHA префикса из независимого поля after_sha256. Проверяются все пары до текущего слота, порядок, хеши описи, учебный остаток и предыдущий END той же книги. Хеш полного префикса связывает общий порядок трех книг [Опись штаба](../../prefixes.csv)
- На январских слотах вызывающая сторона отдельно фиксирует previous_document_sha256 для канонических байтов previous с полями slot, snapshot_sha256, inventory_sha256. В origin к этой записи привязан end_sha256. На первых трех слотах previous и его хеш равны None [Передача учета](../../../r30/results/sol_2/output/handoffs.csv)
- OWN связывает вход учета с текущим BEGIN, прогнозом и двумя матрицами. SHA исходной описи и привязанной описи проверяются отдельно. Реальный лимит принимает только три целых нуля decisions, kelly, markowitz [Проверка префикса](prefix.py)

Минимальный пример использует закрепленный вход, собранный в памяти по prefixes.reference и transfer.probe. Исходные свидетельства и их математическую проверку предоставляет Astra. Хеши префикса и предыдущего снимка приходят от штаба. Рабочий вызов проверяет переданные байты, а эталоны R25 используются в подготовке тестов и сверке результата [Подготовка примера](fixtures.py)

~~~python
from pathlib import Path
from research.hq_reviews.r32.results.sol_1.consumer import receive
from research.hq_reviews.r32.results.sol_1.fixtures import Fixtures
from research.hq_reviews.r32.results.sol_1.sources import Inputs

root = Path.cwd()
examples = Fixtures(Inputs(root))
diagnostic = receive(root, **examples.request(4))
assert diagnostic["authorization"] == "NOT_GRANTED"
~~~

## Проверки и пределы

- Строки сравнили с журналом R29 и подачами R25. Резерв пересчитали по лимитам с комиссией 3 бп. Например, для январского H при доступной кассе 21 289,187696 USD резерв уменьшился с 41 747,020350 до 20 879,091849 USD [Квитанции](output/receipts.csv)
- В 14 пробах отказа проверены измененный счет, учебный остаток из нулей, ненулевой и логический реальный лимит, незавершенный префикс, перестановка шагов, чужой END, перенос решения между книгами, подмена снимка при пересобранном origin и отсутствие внешних хешей. В искусственных пробах содержимого ожидаемый хеш заранее задавал стенд. Результат - 12 STOP и 2 UNKNOWN [Пробы](output/cases.csv)
- В квитанциях сохранены шесть исходных STOP R31 и UNKNOWN происхождения. Выдача имеет STOP, допуск NOT_GRANTED. Исходный UNKNOWN по PFE сохранен. Поиск, исполнение и годовой расчет имеют статус NOT_RUN, цены исполнения имеют статус NOT_READ [Исходный статус](output/issues.csv) [Квитанция сборки](output/report.json)

## Повтор

Из корня репозитория, CPython 3.13.2 и стандартная библиотека. Пройдены 10 авторских тестов [Тесты](tests.log) [Хеши входов](manifest.json)

~~~sh
role=research/hq_reviews/r32/results/sol_1
work=$(mktemp -d)
python3.13 -I -B "$role/test_consumer.py"
python3.13 -I -B "$role/run.py" "$PWD" "$work/out"
diff -r "$role/output" "$work/out"
~~~

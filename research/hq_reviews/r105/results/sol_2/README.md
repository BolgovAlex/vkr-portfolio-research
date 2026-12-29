# R105 Sol 2. Счет при смене списка

`account.py` реализует `plan(state, signal, model, mode, target, release, prepare)`, `post(ticket, later, settle, accrue)` и `exposure(state)` из контракта. `plan` проверяет полный объем продаж и максимальное количество целых покупок в порядке постоянных ключей при остатке свободной кассы. `post` сохраняет старое количество при отказе в продаже. Выручка и новые права хранятся отдельными требованиями. Функции принимают и возвращают обычные словари Python

Минимальный вызов на первом срезе после загрузки модулей через importlib, как в `run.py`

~~~python
signal = fixture.signal(0)
old_state = examples.separately_funded(signal, {"T000": 40, "T004": 8})
ticket, calls = examples.demo_plan(account, old_state, signal, "start")
later = fixture.outcome(0)
result = examples.demo_post(account, old_state, (ticket, calls), later, "start", "start")
closed_state = result["state"]
print(account.exposure(closed_state))
~~~

Для известного закрытия `exposure` возвращает NAV, общую стоимость акций, максимальную стоимость одной позиции и два точных запаса. Суммы в миллионных USD, цены в центах, запасы в десятикратном денежном масштабе

Исходы разбираются на шагах 0, 1, 2, 299 и 300. Цели и ответы функций заданы явно до открытия цен исполнения. Контрольные изменения цены T000 на шаге 1 дают отказ и UNKNOWN, пропуск закрытия сохраняет известные движения. В проверке концентрации исполнение по отметке фиксирует влияние закрытия на тех же количествах. Это изолированные примеры для общей учебной сборки. Рыночный допуск STOP, рыночный результат UNKNOWN

[Раздел для главы](output/section.md), [переходы](output/steps.csv), [позиции](output/positions.csv), [лимиты](output/exposure.csv), [сводка](output/summary.json)

## Повтор

Проверено на CPython 3.13.2 со стандартной библиотекой. SHA-256 описи `sol_2.sha256` - `37633f8a829dd2763cea641dcf5d6a85259e2c0dd32071cc1b84822c7bae4e1e`

~~~sh
r=research/hq_reviews/r105/results/sol_2
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r105/sol_2.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

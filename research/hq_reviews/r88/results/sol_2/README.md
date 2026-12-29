# R88 Sol 2. Требование и касса до границы года

Исходный SHA 87e457c4bdab16c382b648de9e16c4ba718dc0ac, ветка research/r88-sol_2. На каждом из 20 ключей по 19 сессиям рассматривается самостоятельный фрагмент на условных 100 акций. Начальная оценка взята из PREV. Номинал берется из проекции штаба R88 с сохранением статуса и основания. Поступление и расходуемость остаются UNKNOWN. [Опись роли](../../sol_2.sha256), [контракт](../../CONTRACT.md)

## Интерфейс

`ledger.project_claim(calendar, event_date, model_rate_usd, pay)` принимает проверенный календарь одного года, дату права ISO, точную ставку в USD на акцию и срок. Срок может быть датой ISO, OUTSIDE или пустым. Пустая ставка передается как None. `study.load_calendars(root)` читает разрешенную сетку R82 и проверяет даты решений по schedule.csv

```python
from fractions import Fraction
from pathlib import Path
from ledger import project_claim
from study import load_calendars

calendars, _ = load_calendars(Path.cwd())
claim = project_claim(calendars["2019"], "2019-05-31", Fraction("1.25"), "2019-06-17")
assert claim["next_signal"] == "2019-05-31"
assert claim["at_next_signal_usd"] == 0
assert claim["available_open"] == "2019-06-18"
```

Ответ содержит номинал, даты модельного погашения и доступности, `timeline` по календарным дням и `signals` по решениям не раньше даты права. В `timeline` касса после закрытия и доступная сумма на открытии даны раздельно. В неторговый день поля открытия пусты. USD-дни считаются по остаткам требования после закрытия календарного дня. Выход из позиции после возникновения права не меняет этот расчет

## Выходы

- Стоимость, знаки и доступность кассы по 20 ключам. `change_bp_from_open` делит изменение в USD на оценку 100 акций по PREV. `cta_price_effect_bp` имеет знаменатель в виде цены кандидата. Срок OUTSIDE и отсутствие сигнала NO_DECISION сохраняются явно. При неизвестной сумме зависимые числовые поля пусты. [positions.csv](output/positions.csv)
- Два сравнения с R87 по каждому ключу. `rate_effect_usd` равен 100 × разность ставок, `price_effect_usd` равен разности CTA и кандидата в центах на акцию. `r87_precision_residual_usd` равен разности между восстановленным итогом из напечатанной ставки R87 и напечатанным итогом R87. Сумма трех вкладов сверяется с прямой разностью при наличии CTA. Точные дроби используются до записи, периодические величины в б.п. показываются с девятью знаками. [comparisons.csv](output/comparisons.csv)
- Остатки права, касса и доступность по календарю, USD-дни, ошибки на всех дальнейших сигналах и три примера условного выхода. Сценарий удержания сохраняет право до конца года и задает нулевую кассу из этого требования при известной сумме. [calendar.csv](output/calendar.csv), [amount_days.csv](output/amount_days.csv), [signal_cash.csv](output/signal_cash.csv), [exits.csv](output/exits.csv)
- Авторские проверки с синтетическим кодом, включая выплату в день сигнала, неторговую дату, пропуски и STOP при сроке до возникновения права. [checks.csv](output/checks.csv), [summary.json](output/summary.json), [Фрагмент главы](output/section.md)

## Повтор

Из корня частичной копии, CPython 3.13 со стандартной библиотекой

```sh
p=research/hq_reviews/r88
r=$p/results/sol_2
shasum -a 256 -c "$p/sol_2.sha256"
python3.13 -I -B -m unittest discover -s "$r"
work=$(mktemp -d)
python3.13 -I -B "$r/run.py" "$PWD" "$work/output"
diff -qr "$r/output" "$work/output"
```

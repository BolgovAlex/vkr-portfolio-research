# S02. Дневные свечи Apple из EODHD

Открытая демовыборка EODHD дала 1 811 дневных строк AAPL с 03.01.1989 по 29.02.1996. Для датированного PERMNO 14593 проверены 32 окна, где AAPL отсутствовала в прежнем покрытии. В 15 окнах все 253 свечи из одной выгрузки прошли прежние требования к OHLCV и отклонению закрытия от CRSP не более чем на 0,5%. Пять из этих окон относятся к марту-июлю 1990 года, еще десять уже проходили месячный порог с другими выпусками. [Результат по датам](result.json) · [Методика полей EODHD](https://eodhd.com/financial-apis/api-for-historical-data-and-volumes) · [Контракт ранней панели](../dated_candle_audit.md)

В марте-июле 1990 ширина стала 161, 162, 162, 169 и 169 выпусков из 500. Общая карта теперь учитывает эти 15 допусков AAPL и восемь ранее проверенных пар PNC/UIS. Всего порог 200 по-прежнему достигнут в 87 из 120 месяцев. На 30.06 и 30.09.1992 осталось по 198. [Обновленная карта](../../reconciled_coverage/calendar_coverage.csv) · [Сверка PNC и UIS](../issuer_price_lookup/README.md)

У AAPL на 10.07.1992 EODHD показывает $45,752, в Yahoo $45,75, в CRSP $46. Отклонение EODHD составляет 0,5391%, поэтому эта выгрузка не дополняет 30.09.1992. Для допуска нужен полный ряд одного источника с подтвержденной номинальной шкалой и совпадением закрытий, включая эту сессию. Объем EODHD скорректирован на сплиты. В тесте используется его положительность, исходный объем для оценки ликвидности остается отдельным входом. [Ответ EODHD](https://eodhd.com/api/eod/AAPL.US?from=1989-01-01&to=1996-02-29&period=d&api_token=demo&fmt=json) · [Правила EODHD](https://eodhd.com/help/methodology)

## Повтор

Исходный AAPL-early.json сохранен в VKR_S02_EODHD_AAPL_2026-11-30.zip. SHA-256 архива - aab98c45f26e4e3f3d2fb4667e1755a53bbcb67ec8999b0cda0b89ad30e5a48d. Для расчета нужны также [ранние входы и предыдущий повтор](../REPRODUCTION_2026_11_27.md)

```sh
PYTHONPATH="$PWD/research/s02_extension_1990" python -B -m research.stages.s02.extension_1990.eodhd_aapl.audit \
  --inputs /path/to/inputs --replay /path/to/replay --raw /path/to/AAPL-early.json --check
python -B -m tools.repro.audit_s02_reconciled_coverage --check
```

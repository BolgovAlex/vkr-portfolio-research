# M06. Независимая сверка дневных оценок октября 2022

Для 308 выпусков из зарегистрированного пилота найдено по 22 наблюдения OHLCV на всех торговых сессиях 3 октября — 1 ноября. Во всех 6 776 строках положительный объем и корректные соотношения OHLC. Вторая выгрузка, архив Nasdaq, закреплена точным коммитом и хешами исходных файлов. Для Fiserv применена одна документированная связь старого тикера FISV с тикером FI в выгрузке. [Раскрытие Fiserv в SEC](https://www.sec.gov/Archives/edgar/data/798354/000119312523154199/d470900d8k.htm) · [Архив Nasdaq](https://github.com/dieperdev/nasdaq-stock-data/tree/0352380b59129a878249aedbb1723696c893f920/data)

| Проверка | Результат |
| --- | ---: |
| Окно без пропусков в дополнительном OHLCV | 308 / 308 выпусков |
| Совпали до цента на обеих граничных сессиях | 303 / 308 выпусков |
| Совпали в пределах 5 б.п. на всех сессиях с учетом документированных сплитов | 307 / 308 выпусков, 6 754 / 6 754 наблюдений |

Для CPRT, MNST, PCAR и WMT расчет применяет опубликованные коэффициенты позднейших сплитов только при сопоставлении архивной единицы цены. Они не входят в признаки, сигналы или доступную на дату торгов информацию. Для BWA связь с выделением PHINIA документирована, а точная конвенция пересчета архива требует отдельного подтверждения. Подгонка шкалы по 30 сентября вынесена в диагностику. [Источники изменений единиц](reviewed_quote_basis_actions.json) · [Численные проверки](price_verification.json)

Дневная свеча и положительный объем подтверждают наличие торговой активности в архиве. В дополнительном архиве событий NYSE среди 308 кандидатов найдена одна остановка. Торги DXC 4 октября возобновились в 14:06 ET. Архив не показал совпадений с закрытием. Покрытие других площадок этим источником не подтверждено. [Сверка остановок](halt_verification.json) Для строгого допуска остается получить первичный слой торговых состояний и номинального закрытия, а также достаточное покрытие удержаний и событий. Доходности и сделки на резерве не рассчитывались. Месячный допуск 2022–2025 остается 0 из 48. [Сверка денежного права в октябре](../m06_october_rights/README.md) · [Замороженный допуск](../m06_reserved_release_review/README.md)

```sh
python -B -m tools.data_foundation.m02_reserved_cfo_crosscheck --output /tmp/vkr-oct-cfo --rows-output /tmp/vkr-oct-cfo/per_key.csv
bundle=research/completion/m06_october_market_witness
python -B "$bundle/verify_price_witnesses.py" --cfo-rows /tmp/vkr-oct-cfo/per_key.csv --witness "$bundle/nasdaq_secondary_ohlcv.json.gz" --basis-actions "$bundle/reviewed_quote_basis_actions.json" --summary "$bundle/price_verification.json" --check
python -B "$bundle/verify_halt_witnesses.py" --witness "$bundle/halts_slice.json.gz" --prices "$bundle/nasdaq_secondary_ohlcv.json.gz" --price-report "$bundle/price_verification.json" --summary "$bundle/halt_verification.json" --check
```

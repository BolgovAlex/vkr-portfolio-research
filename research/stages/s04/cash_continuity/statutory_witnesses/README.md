# S04. Операции с акциями в отчетах Farmers Insurance Exchange

В Schedule D, Part 4 прочитаны шесть строк выбытия. Даты относятся к графе Disposal Date, суммы - к Consideration в целых долларах. Три исходных PDF сверены по размеру и SHA-256. [Поля и отпечатки](result.json)

| Выпуск | Дата выбытия | Акций | Сумма, USD | Контрагент или назначение |
| --- | --- | ---: | ---: | --- |
| VTRS, 92556V106 | 19.11.2020 | 0,860 | 14 | Corporate Actions Event |
| VNT, 928881101 | 15.10.2020 | 0,600 | 16 | Corporate Actions Event |
| OGN, 68622V106 | 10.06.2021 | 0,600 | 20 | Corporate Actions Event |
| RJF, 754730109 | 24.09.2021 | 0,500 | 46 | Corporate Actions Event |
| ATVI, 00507V109 | 13.10.2023 | 3 991 | 375 455 | Various |
| KLG, 92942W107 | 04.10.2023 | 289 | 3 119 | Morgan Stanley & Co International |

Для VTRS и VNT в годовом остатке графа Date Acquired содержит 19.11.2020 и 09.10.2020 соответственно. У VNT дата приобретения в годовом остатке и дата выбытия дроби расходятся на шесть календарных дней. Пометка Corporate Actions Event описывает строки по дробям. Дата поставки и доступность денег на отдельном счете из отчета не установлены. [Выбытия, стр. 81](https://filecache.investorroom.com/mr5ir_farmers/132/FIE%202020%20-%20Investment%20Annual%20Statement%20Pages.pdf#page=81) · [Годовые остатки, стр. 51](https://filecache.investorroom.com/mr5ir_farmers/132/FIE%202020%20-%20Investment%20Annual%20Statement%20Pages.pdf#page=51)

Для OGN условная ставка $33,30 выведена в аудите KRS при сопоставлении дробей OGN и денежных строк по MRK внутри счетов. При доле 0,600 она дает $19,98, что совместимо с $20 в отчете Farmers при округлении до доллара. Для RJF KRS показывает по $43,62 на двух счетах с датой операции 01.10.2021. Столько же дает опубликованное правило для условной половины акции. Строка Farmers за 24.09.2021 по 0,500 RJF показывает $46. Округление до целого доллара эту разницу не объясняет. Тип расчета Farmers и связь денежных строк KRS с отдельными лотами по этим источникам не установлены. [OGN, стр. 72](https://filecache.investorroom.com/mr5ir_farmers/113/FIE%202021%20-%20Investment%20Annual%20Statement%20Pages.pdf#page=72) · [RJF, стр. 73](https://filecache.investorroom.com/mr5ir_farmers/113/FIE%202021%20-%20Investment%20Annual%20Statement%20Pages.pdf#page=73) · [Аудит KRS](../../../../algorithm_growth/round6/krs_custody/README.md)

Если бы все 3 991 акции ATVI из строки относились к выкупу по $95, расчетная сумма составила бы $379 145. В отчете указано на $3 690 меньше, а контрагент обозначен Various. Состав операций внутри строки не установлен, поэтому весь пакет нельзя приписать выкупу. Для KLG отдельно подтверждено выбытие 289 целых акций 04.10.2023. Эта строка не определяет дату получения акций при выделении или доступность денег от продажи. [ATVI, стр. 80](https://filecache.investorroom.com/mr5ir_farmers/286/2023%20Inv%20Ann%20Stmt%20Pg%20-%20FIE.pdf#page=80) · [KLG, стр. 90](https://filecache.investorroom.com/mr5ir_farmers/286/2023%20Inv%20Ann%20Stmt%20Pg%20-%20FIE.pdf#page=90) · [Условия выкупа ATVI](https://www.sec.gov/Archives/edgar/data/718877/000110465923108985/tm2328253d1_8k.htm)

Эти записи относятся к стороннему владельцу и уточняют доказательства по четырем правам S09 и октябрьскому интервалу S01. В модельный учет новые проводки не внесены. Строгий допуск S09 остается 0 из 46 окон, S01 - 0 из 48 месяцев

## Повтор

Распаковать три оригинала из VKR_S04_FARMERS_STATUTORY_2020_2021_2023_2026-11-29.zip. Результат аудита KRS берется из этого же выпуска репозитория. Проверено на pypdf 7.2.0 с дополнительной зависимостью для чтения PDF с открытым доступом. [Имена и отпечатки](result.json)

```sh
python -m pip install 'pypdf[crypto]==7.2.0'
python -B -m research.stages.s04.cash_continuity.statutory_witnesses.audit --raw /path/to/reports --check
```

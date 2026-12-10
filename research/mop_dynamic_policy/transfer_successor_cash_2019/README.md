# Дивиденды Broadcom и Tapestry под действующими CUSIP

В отдельной копии корпоративных событий пять дивидендов перенесены на `CUSIP.11135F101` для AVGO и `CUSIP.876030107` для TPR. На каждом из пяти контрольных счетов 100 акций дали одно требование и одну выплату. Касса на экс-дату и количество акций сохранились, после выплаты остатка требований нет. Проверка пяти искусственных дублей подтвердила отказ переноса при записи под новым ключом. [Протокол](PROTOCOL.md), [квитанция](result.json)

| Выпуск | Экс-дата | Реестр | Выплата | На акцию, USD | На 100 акций, USD | Условия эмитента |
| --- | --- | --- | --- | ---: | ---: | --- |
| AVGO | 20.03 | 21.03 | 29.03 | 2,65 | 265,00 | [Март](https://www.sec.gov/Archives/edgar/data/1730168/000119312519074832/d642515dex991.htm) |
| AVGO | 21.06 | 24.06 | 02.07 | 2,65 | 265,00 | [Июнь](https://www.sec.gov/Archives/edgar/data/1730168/000119312519172516/d763344dex991.htm) |
| AVGO | 20.09 | 23.09 | 01.10 | 2,65 | 265,00 | [Сентябрь](https://investors.broadcom.com/news-releases/news-release-details/broadcom-inc-announces-third-quarter-fiscal-year-2019-financial) |
| TPR | 06.06 | 07.06 | 01.07 | 0,3375 | 33,75 | [Июнь](https://tapestry.gcs-web.com/news-releases/news-release-details/tapestry-inc-declares-quarterly-cash-dividend-4/) |
| TPR | 05.09 | 06.09 | 30.09 | 0,3375 | 33,75 | [Сентябрь](https://tapestry.gcs-web.com/news-releases/news-release-details/tapestry-inc-reports-fiscal-2019-fourth-quarter-and-full-year) |

Экс-даты совпали с границей права по календарю T+2. Под прежними CUSIP в канонической копии эти права не начисляются. Штатные события, цены, торговые ключи и ранее рассчитанные книги сохранены. Дата модельной выплаты не устанавливает момент доступности денег у брокера

## Воспроизведение

Из корня репозитория в Python 3.13.16

```sh
python -B -m research.mop_dynamic_policy.transfer_successor_cash_2019.run --check
```

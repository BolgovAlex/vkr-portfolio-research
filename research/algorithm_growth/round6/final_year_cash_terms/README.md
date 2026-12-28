# S09. Условия 17 денежных выплат

По объявлениям эмитентов и формам SEC восстановлены 17 денежных прав на обычные акции 16 выпусков. Для возможных удержаний осталось 107 пропусков вместо 124. Покрытие улучшилось в 39 годовых окнах. Вне текущего состава осталось одно неподтвержденное право вместо десяти. Полных годовых окон 0 из 46. [Реестр выплат](terms.csv) · [Сравнение 46 окон](result.json)

Суммы приведены на номинальную акцию на дату права. Для Fastenal использованы $0,22 из формы за 2019 год. Для PACCAR учтен отдельный дивиденд $1,50 с выплатой 05.01.2022. В общую проверку перенесено ранее подтвержденное условие июльской выплаты Pentair $0,175. Для IP взяты $0,4625 из объявления эмитента. [Fastenal](https://www.sec.gov/Archives/edgar/data/815556/000081555619000048/fast6301910q.htm) · [PACCAR](https://investors.paccar.com/financial-news/news-details/2021/PACCAR-Announces-Regular-Quarterly-Cash-Dividend-and-Extra-Cash-Dividend-12-07-2021/default.aspx) · [Pentair](../pentair_continuity/README.md) · [International Paper](https://www.prnewswire.com/news-releases/international-paper-announces-2-billion-share-repurchase-program-decreases-cash-dividend-9-8-to-1-85-per-share-annually-301398453.html)

Ставка по оставшейся выплате CSX подтверждена отдельной сверкой. [Дивиденд после дробления CSX](../csx_cash_terms/README.md)

Для трех выплат на границе года проверено правило T+2. Сделки 29, 30 и 31 декабря имеют расчетные даты 31 декабря, 3 и 4 января соответственно. Это дает экс-сессию 30.12 для FMC и Nucor и 31.12 для Republic Services. Две январские сессии используются только для этой проверки. Обычный режим 31.12 указан в извещении DTC 16271-21. Прямая загрузка извещения вернула HTTP 404, текст доступен по индексу. В независимом повторе январские и декабрьские расчетные дни подтвердились выгрузками SEC CNS. [Извещение DTC](https://www.dtcc.com/-/media/Files/pdf/2021/12/20/16271-21.pdf) · [Расчетные наблюдения](../../../stages/s04/calendar_addendum/cns_observations/README.md)

Даты выплат определяют условия прав. Фактические зачисления по брокерскому счету в проверку не входят

```sh
python -m research.algorithm_growth.round6.final_year_cash_terms.run --check
```

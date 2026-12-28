# S04. Денежный расчет в четыре банковских праздника

Для 08.10.2012, 12.11.2012, 14.10.2013 и 11.11.2014 сверены календарь ФРС, штатный денежный расчет DTC и соседние даты в выгрузках CNS. На всех четырех датах был торговый день. Все четыре исключены из расчетного календаря S04

| Дата | Основание банковской даты | Строки SEC CNS в этот день | Предыдущая и следующая торговые сессии с записями |
| --- | --- | ---: | --- |
| 08.10.2012 | Columbus Day, календарь ФРБ Далласа | 0 | 05.10 и 09.10 |
| 12.11.2012 | Veterans Day, перенос с воскресенья в календаре ФРБ Далласа | 0 | 09.11 и 13.11 |
| 14.10.2013 | Columbus Day, календарь ФРБ Далласа | 0 | 11.10 и 15.10 |
| 11.11.2014 | Veterans Day по OPM и общему календарному правилу ФРС | 0 | 10.11 и 12.11 |

[Календарь ФРБ Далласа, страница 1](https://fraser.stlouisfed.org/files/docs/historical/frbdal/circulars/frbdallas_circ_20120918_no2012-44.pdf#page=1) · [Календарь OPM за 2014](https://www.opm.gov/policy-data-oversight/snow-dismissal-procedures/federal-holidays/) · [Банковское правило ФРС, § 60.52](https://www.federalreserve.gov/aboutthefed/chapter-6-reporting-requirements.htm) · [Архивная сверка CNS](../cns_observations/README.md)

В материалах DTC 2009 года денежный расчет DTC, включая часть обязательств NSCC, завершается через счета в ФРБ Нью-Йорка и National Settlement Service. SEC в 2012 году описывает отдельно внутридневные передачи бумаг и итоговый нетто-расчет денег. В материалах SEC 2016 года отражен запасной маршрут по указанию DTC через Fedwire Funds. ФРС указывает, что Fedwire Funds и NSS в штатном режиме пропускают установленные банковские праздники. На этом основании исключение четырех дат согласуется с режимом денежной части модели S04. Календарь и результаты расчета сохранены. [Материалы DTC, стр. 146 и 174 PDF](https://home.treasury.gov/system/files/206/Securities-Settlement-Self-Assessment-8-09.pdf#page=146) · [Правило SEC от 2012 года](https://www.govinfo.gov/content/pkg/FR-2012-11-02/html/2012-26407.htm) · [Запасной маршрут, сноска 12](https://www.govinfo.gov/content/pkg/FR-2016-01-20/html/2016-00898.htm) · [Режим Fedwire Funds в оценке ФРС 2014 года](https://www.federalreserve.gov/paymentsystems/fedfunds_coreprinciples.htm) · [Режим обоих сервисов в публикации ФРС 2019 года, сноска 85](https://www.govinfo.gov/content/pkg/FR-2019-08-09/html/2019-17027.htm)

Материалы описывают стандартную денежную часть и подкрепляют календарь косвенно. Датированных извещений NSCC или DTC для четырех сессий пока нет. Покрытие внутридневных передач, дата исполнения отдельной сделки и момент доступности денег у брокера требуют своих записей. Строгий допуск S01 и S09 прежний

В [квитанции](receipt.json) закреплены исходники по SHA-256 и восемь контрольных торговых сессий. Исходники сохранены в VKR_S04_FED_CASH_ROUTE_SOURCES_2026-11-30.zip. Без флага --raw проверяются расчет праздничных дат и строки SEC CNS. Полный повтор также сверяет исходные документы через pypdf, включая текст указанных страниц

```sh
python3 -B -m research.stages.s04.calendar_addendum.fed_cash_route.audit
python3 -B -m research.stages.s04.calendar_addendum.fed_cash_route.audit --raw /path/to/documents
```

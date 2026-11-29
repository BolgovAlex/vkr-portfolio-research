# S09. Четыре дивиденда Fortive в 46 годовых окнах разработки

Для обыкновенной акции Fortive (FTV, CUSIP 34959J108) восстановлены четыре денежных права по 0,07 USD на акцию. Сумма, дата реестра и дата выплаты взяты из объявлений эмитента. Экс-дата рассчитана как предыдущая торговая сессия по правилу T+2 и совпала с ключом существующего события. 26 ноября NYSE была закрыта. [Правило T+2](https://www.finra.org/sites/default/files/notice_doc_file_ref/Regulatory-Notice-17-19.pdf) · [Календарь NYSE](https://ir.theice.com/press/news-details/2019/NYSE-Group-Announces-2020-2021-and-2022-Holiday-and-Early-Closings-Calendar/default.aspx)

| Расчетная экс-дата | Дата реестра | Дата выплаты | Источник |
| --- | --- | --- | --- |
| 27.02.2020 | 28.02.2020 | 27.03.2020 | [Fortive, 28 января](https://investors.fortive.com/news-events/press-releases/detail/130/fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock) |
| 28.05.2020 | 29.05.2020 | 26.06.2020 | [Fortive, 9 апреля](https://investors.fortive.com/news-events/press-releases/detail/126/fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock) |
| 27.08.2020 | 28.08.2020 | 25.09.2020 | [Fortive, 5 августа](https://investors.fortive.com/news-events/press-releases/detail/115/fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock) |
| 25.11.2020 | 27.11.2020 | 28.12.2020 | [Fortive, 5 ноября](https://investors.fortive.com/news-events/press-releases/detail/104/fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock) |

После повтора тех же 46 окон число уникальных пропусков прав по всем возможным удерживаемым позициям снизилось с 230 до 226. В составе месяца пропусков стало 214 вместо 217, а по позициям после выбытия из состава - 13 вместо 14. Покрытие денежных прав улучшилось в 20 окнах, из них в 11 - по позиции после выбытия. В 22 окнах покрыты все плановые даты выставления заявок для допущенных бумаг. По полному годовому горизонту проходят 0 из 46 окон при обоих способах учета позиций. Остаются пробелы в ценах, торговых статусах и корпоративных правах, в том числе в учете выделения Vontier. Дата выплаты у эмитента задает срок по условиям дивиденда. Фактическое зачисление на брокерский счет требует отдельного источника. [Сравнение по окнам](result.json) · [Протокол](PROTOCOL.md)

Проверка из корня репозитория на входах исходного аудита:

```sh
python3.12 -B -m research.algorithm_growth.round6.ftv_2020.run --check
python3.12 -B research/algorithm_growth/round6/coverage/run.py --repo "$PWD" --check
```

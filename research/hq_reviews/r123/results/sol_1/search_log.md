# Журнал сбора свидетельств Sol 1

До поиска проверены PLAN.md, ADMISSION.md, опись Sol 1 и три исходные привязки по pay_hint. В переданных строках первичная ставка отсутствовала. Поисковые запросы приведены в порядке работы

| Случай | Адресный запрос | Результат |
|---|---|---|
| NEE 31.05.2019 | NextEra Energy board declares quarterly dividend common stock "June 17, 2019" "June 3, 2019" after:2018-01-01 before:2021-01-01 | Найден датированный релиз эмитента sol_1-a |
| NEE 27.11.2019 | NextEra Energy board declares quarterly dividend common stock "December 16, 2019" "November 29, 2019" after:2018-01-01 before:2021-01-01 | Первичного объявления в отобранных результатах нет |
| ETR 06.11.2019 | Entergy declares quarterly dividend common stock "December 2, 2019" "November 7, 2019" after:2018-01-01 before:2021-01-01 | Найден отчет эмитента 10-Q sol_1-b |
| NEE 27.11.2019 | NextEra Energy NEE October 2019 quarterly common dividend $1.25 payable December 16 2019 "NextEra Energy" after:2019-09-01 before:2020-01-01 | Карточка релиза эмитента 18 октября, дата фиксации в коротком фрагменте обрезана |
| Единица NEE для примера 31.05.2019 | NextEra Energy board approves 4-for-1 stock split common stock September 2020 October NextEra Energy investor SEC after:2020-09-01 before:2021-01-01 | Проверен Form 8-K sol_1-d. Выдача содержала также записи за пределами окна, они отброшены без открытия. Этот маршрут завершен |
| ETR 06.11.2019 | Entergy Corporation board declares quarterly dividend $0.93 October 25 2019 common shares payable December 2 2019 Entergy PRNewswire after:2019-10-24 before:2020-01-01 | Отдельный релиз октября не найден, проверены раздел Retained Earnings 10-Q и карточка EDGAR sol_1-e |
| NEE 27.11.2019 | site:prnewswire.com "NextEra Energy board declares quarterly dividend" "Dec. 16, 2019" "Oct. 18, 2019" after:2019-10-17 before:2019-12-17 | Найден полный датированный выпуск эмитента в его ленте sol_1-c, включая 29 ноября |

Адреса IR NextEra от 23.05.2019 и 18.10.2019 один раз проверены на доступность точных байтов. Обе попытки вернули HTTP 403. Условия мая извлечены из ранее показанного текста датированного релиза эмитента, условия ноября из полной публикации самого эмитента в PR Newswire. Точные исходные байты отсутствуют у всех использованных записей, поэтому SHA-256 оставлен UNKNOWN. Прямые адреса прочитанных документов приведены в реестре источников

Во всех трех случаях метка PAY опирается на совпадение полного планового дня из старой привязки и первичного документа об обыкновенной акции. Связь между прежним сигналом и событием условна. Прямого подтверждения биржевой ex-даты и зачисления держателю в использованных документах нет

[Реестр источников](output/sources.csv)

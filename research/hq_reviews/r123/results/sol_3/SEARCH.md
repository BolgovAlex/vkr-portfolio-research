# Поиск свидетельств R123 Sol 3

Искались только три назначенные записи 2021 года. Сохраненные условия по ним отсутствовали согласно README и полям закрепленной описи. Исчерпанный поиск по обыкновенным AT&T за 2020 год остался STOP. Суммы из книг, оценки поставщиков и денежные остатки в запросы не передавались

## Запросы

Запросы ниже были отправлены с верхней и нижней границами публикации

~~~text
"Realty Income" "May 14, 2021" "dividend" (site:realtyincome.com OR site:prnewswire.com OR site:sec.gov) after:2020-12-31 before:2022-01-01
"Realty Income" "June 15, 2021" "common stock" "dividend" (site:realtyincome.com OR site:prnewswire.com OR site:sec.gov) after:2020-12-31 before:2022-01-01
"AT&T" "November 1, 2021" "October 8, 2021" "dividends" (site:att.com OR site:businesswire.com OR site:sec.gov) after:2020-12-31 before:2022-01-01
"AT&T Declares Dividends on Common and Preferred Stock" "November 1, 2021" "0.52" after:2021-08-31 before:2022-01-01
"AT&T Declares Dividends on Common and Preferred Shares" "October 11, 2021" "November 1, 2021" after:2021-09-22 before:2021-10-15
~~~

Последний запрос ограничен доменами Business Wire, AT&T и SEC. Дата 08.10 в первом запросе AT&T использовалась как поисковый ориентир. Датированный релиз установил фиксацию 11.10.2021 и не сообщает дату ex

## Исходы и отклонения выдачи

- По Realty Income выбран выпуск 610 на сайте эмитента от 13.04.2021 и выпуск 611 в ленте PRNewswire от 18.05.2021 с указанием Realty Income Corporation в качестве автора. Релиз от 15.06.2021 относился к июльской выплате, его условия не использованы. Несмотря на фильтр, выдача также показала поздние отчеты SEC. Переходы по ним и зависимые запросы остановлены. [Выпуск 610](https://www.realtyincome.com/investors/press-releases/610th-consecutive-common-stock-monthly-dividend-declared-realty-income), [выпуск 611](https://www.prnewswire.com/news-releases/611th-consecutive-common-stock-monthly-dividend-declared-by-realty-income-301294275.html)
- По AT&T ограниченная выдача также показала многолетние страницы и несвязанный поздний документ. Эти адреса не открывались и их сведения не использованы. Датированная карточка распространения от 23.09.2021 вывела на выпуск AT&T Inc. via Business Wire. Первая перепечатка на отдельном домене не разрешилась по DNS, кандидат на сайте AT&T и исходный URL Business Wire вернули 403. Эти версии повторно не загружались. Полная доступная копия датированного выпуска в синдицированной ленте сохраняет авторство и прямую ссылку на оригинал 20210923005829, ее байты хешированы. [Прямой выпуск в синдицированной ленте](https://markets.financialcontent.com/stocks/article/bizwire-2021-9-23-at-and-t-declares-dividends-on-common-and-preferred-shares), [оригинал по ссылке из выпуска](https://www.businesswire.com/news/home/20210923005829/en/)
- В программу входят только реквизиты трех объявлений. Для AT&T сохранились два независимых основания условной связи, прежняя датированная строка с `pay_hint` из `sol_3.csv` и совпадающий плановый день в объявлении об обыкновенном классе. Статус биржевой даты ex UNKNOWN. Документов о погашении в книгах нет

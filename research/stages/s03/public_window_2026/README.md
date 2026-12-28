# S03. Связь выпусков SPY с эмитентами перед ноябрем 2026

В сентябрьском составе SPY из 503 обыкновенных позиций в USD у 474 есть действительный CUSIP. Для 367 выпусков найдена связка CUSIP и CIK по исходным XML форм 13G. У 47 выпусков дата события совпадает с датой сентябрьского состава. Для еще 320 взята более ранняя форма, когда во всех следующих отчетах SPY до сентября сохранились тот же CUSIP и один и тот же валидный LEI. У 136 позиций такой связи в проверенных источниках нет, в том числе у 29 без действительного CUSIP. [Исходные составы](../../s02/public_window_2026/README.md) · [Сентябрьский отчет SPY](../../s02/public_window_2026/november_preflight/README.md) · [Построчная квитанция](identity.json.gz)

Прочитаны 575 XML. Из них 173 октябрьские формы Vanguard взяты полностью, еще 49 форм BlackRock и FMR с датой события 30.09 и 353 более ранние формы Vanguard отобраны по имени эмитента из дневных индексов SEC. Имя ограничивает число загрузок. В итоговую связку попадает CIK эмитента из того же блока XML, что и CUSIP. CIK подателя, имя и тикер не заменяют эту проверку. Для десяти более ранних наблюдений фильтр постоянства CUSIP и LEI не прошел. Случаев разных CIK для одного включенного CUSIP в этих документах не найдено. [Реестр Vanguard](https://data.sec.gov/submissions/CIK0002100119.json) · [Реестр BlackRock](https://data.sec.gov/submissions/CIK0002012383.json) · [Реестр FMR](https://data.sec.gov/submissions/CIK0000315066.json)

Для нового выпуска ExxonMobil Holdings 30233Q108 получен CIK 0002115436 из формы за 30.09. Этот идентификатор отличается от CIK прежнего эмитента. Перенос отчетности предшественника не выполнялся. Отдельный источник подтверждает поступление этого выпуска взамен прежнего летом. [Форма 13G](https://www.sec.gov/Archives/edgar/data/2012383/000201238326003778/primary_doc.xml) · [Смена выпуска](../../s02/public_window_2026/november_preflight/README.md)

Все использованные формы были приняты SEC и сохранены до 30.11.2026 23:00 UTC. Проверка связывает выпуск и эмитента на датах раскрытий, а отдельная проверка событий после 30.09 еще нужна. Источники не включают данные о сделках и не меняют допуск S01. Финансовые значения и ноябрьский сигнал в этом расчете не оценивались

## Повтор проверки

Оригиналы и квитанции сохранены в `.research_work/s03_2026_november_sec/ownership_identity_sources.zip`, SHA-256 `e16a567d1b8b2417bd2e31683052378666a36ed90e4e7580fe35f567a8e69722`. После распаковки передайте путь к папке с тремя наборами источников. Проверка повторяет разбор трех отчетов SPY, сверяет версии XML с квитанциями и читает отметки подачи и принятия из реестров SEC

```sh
python3.12 -B -m research.stages.s03.public_window_2026.identity "$capture_dir" > "$result_file"
gzip -dc research/stages/s03/public_window_2026/identity.json.gz | cmp - "$result_file"
```

## Состояние выпуска после сентябрьского среза

В полном индексе четвертого квартала до 27.11 отобраны формы 25, 25-NSE, 15-12B, 15-12G, 8-K12B и их поправки по 366 CIK из состава. Найдены 15 документов по 12 CIK. Шесть документов по четырем CIK относятся в том числе к обыкновенному классу. Остальные девять касаются долговых или привилегированных бумаг. Например, форма Apple относится к Senior Notes. В одной из форм по Warner Bros. Discovery эмитент двух снятых выпусков облигаций - Discovery Global Holdings, а Warner Bros. Discovery выступает гарантом. Результат хранит названия классов, использованные для классификации. Формы 15-12G Warner Bros. Discovery и Kenvue охватывают и другие обязательства. [Полный индекс SEC](https://www.sec.gov/Archives/edgar/full-index/2026/QTR4/master.idx) · [Проверенные классы](listing_events.json)

Для GM и Hilton формы относятся к переносу котирования обыкновенных акций с NYSE на Nasdaq с сохранением CUSIP и тикера. В уведомлениях Nasdaq указаны 17.11 для GM и 05.11 для HLT. В сохраненных котировках Yahoo на 25 и 27.11 по обеим акциям указан Nasdaq. Для WBD и KVUE формы относятся к прекращению торгов после поглощений. По одной форме 25 нельзя различить эти случаи или определить класс бумаги по одному CIK. [GM в Nasdaq](https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-27) · [Hilton в Nasdaq](https://www.nasdaqtrader.com/TraderNews.aspx?id=DTN2026-24) · [Источники прекращения торгов WBD и KVUE](../../s02/public_window_2026/november_preflight/README.md#дневные-цены-до-сигнала)

Граница проверки - найденные формы в выбранном индексе. Для общей оценки непрерывности нужны также другие виды раскрытий и даты между концом архива и сигналом. Торговые статусы заявок и исполнение остаются отдельными условиями. Исходные формы, индекс и уведомления сохранены в `.research_work/s03_2026_november_sec/listing_event_sources.zip`, SHA-256 `6839618efff74a7e4a19bfda3ed26d24df45aa211d2ec143a0336a47e349af2e`

```sh
python3.12 -B -m research.stages.s03.public_window_2026.listing_events \
  "$listing_capture_dir" research/stages/s03/public_window_2026/identity.json.gz \
  | cmp - research/stages/s03/public_window_2026/listing_events.json
```

## Годовой CFO/Assets до сигнала

Годовой CFO/Assets восстановлен для 358 из 503 позиций SPY, включая 357 разных эмитентов. Числитель - годовой `NetCashProvidedByUsedInOperatingActivities` в USD, знаменатель - `Assets` в USD на конец того же периода. Оба значения относятся к одному CIK и одному 10-K или 10-K/A. Требуется период денежного потока от 330 до 400 дней и давность отчетной даты до 550 дней. Время приема проверено в SEC Submissions, доступность определяется с начала следующего календарного дня Нью-Йорка или после приема, если он произошел позже. [Построчный результат](fundamentals.json.gz) · [Правила основного выпуска](../../../stage_close/s03/README.md)

Из 367 выпусков с найденным CIK у девяти нет точного показателя в сохраненных входах. У семи есть поле CFO от продолжающейся деятельности без точного тега общего CFO. У ExxonMobil Holdings и Honeywell Aerospace не найден годовой отчет нового CIK. У нового ExxonMobil квартальный CFO за девять месяцев составляет 57,910 млрд USD, а годовой 10-K за 2025 год подан прежним CIK. Эти значения не подставлялись. [10-Q нового ExxonMobil](https://www.sec.gov/Archives/edgar/data/2115436/000211543626000020/xom-20260930.htm) · [10-K прежнего ExxonMobil](https://www.sec.gov/Archives/edgar/data/34088/000003408826000045/xom-20251231.htm)

Из 357 выбранных годовых отчетов по 340 оба числа совпали с отдельными таблицами SEC по тому же accession и дате, округленной до ближайшего конца месяца. Длительность в таблице округлена до числа кварталов, точные даты периода и время приема получены из CompanyFacts и Submissions. Из 17 отчетов вне пяти табличных архивов 16 поданы в ноябре 2026, один подан в сентябре 2025. Например, Apple подала годовой 10-K 03.11.2026 с CFO 145,097 млрд USD и активами 404,548 млрд USD. Этот отчет входит в основной расчет по открытым API и отсутствует в наборе таблиц по октябрь. [Сверка 357 отчетов](fsds_comparison.json) · [10-K Apple](https://www.sec.gov/Archives/edgar/data/320193/000032019326000026/aapl-20260926.htm) · [Таблицы SEC](https://www.sec.gov/dera/data/financial-statement-data-sets.html)

Для всех 17 отчетов вне таблиц обе суммы сверены с оригинальным iXBRL SEC. Проверены CIK, USD, точные даты периода CFO и дата активов, отсутствие сегментных измерений, знак и масштаб опубликованного числа. Итого обе суммы подтверждены для всех 357 выбранных отчетов. [Проверка 17 оригиналов](originals_comparison.json)

Показатель относится к эмитенту в раскрытии. У WBD и KVUE есть годовой CFO/Assets на дату проверки, хотя их акции прекратили торги. Для общего счета остаются условия рыночного и исполнительного допуска. Ноябрьский сигнал и исходы стратегий здесь не рассчитывались

Для повтора нужны зафиксированные `companyfacts.zip`, `submissions.zip` и пять табличных архивов из `.research_work/s03_2026_november_sec`. Их размеры, время сохранения и SHA-256 приведены в обеих квитанциях. В SEC массовые архивы обновляются, точный повтор читает сохраненные версии. [Описание массовых выгрузок SEC](https://www.sec.gov/search-filings/edgar-application-programming-interfaces#bulk-data)

```sh
python3.12 -B -m research.stages.s03.public_window_2026.fundamentals "$capture_dir" > "$result_file"
gzip -dc research/stages/s03/public_window_2026/fundamentals.json.gz | cmp - "$result_file"
python3.12 -B -m research.stages.s03.public_window_2026.compare_fsds \
  "$capture_dir" research/stages/s03/public_window_2026/fundamentals.json.gz \
  | cmp - research/stages/s03/public_window_2026/fsds_comparison.json
```

Оригиналы 17 отчетов и квитанции сохранены в `.research_work/s03_2026_november_sec/annual_originals_sources.zip`, SHA-256 `607b369fd41d329c889e43eb030fd2741046a3b0e7b7b16d1a09b53e627da16b`

```sh
python3.12 -B -m research.stages.s03.public_window_2026.compare_originals \
  "$original_filings_dir" research/stages/s03/public_window_2026/fundamentals.json.gz \
  research/stages/s03/public_window_2026/fsds_comparison.json \
  | cmp - research/stages/s03/public_window_2026/originals_comparison.json
```

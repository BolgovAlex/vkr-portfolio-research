# ВКР. Метод динамического управления портфелем акций по критерию Келли с применением машинного обучения и учетом риска исполнения заявок

## С чего начать

| Задача | Куда идти |
| --- | --- |
| Увидеть сроки программы, исследования, текста и защиты | [Блоки до R300](ROADMAP.md#us-r300) |
| Узнать, что сделано и что разрешено дальше | [Ближайший цикл](ROADMAP.md#ближайший-цикл) |
| Увидеть границы 25-летней истории США | [Итог по 289 окнам](research/hq_reviews/r190/acceptance/CHAPTER.md) |
| Разобрать прибыльный год с просадкой | [Четыре счета и 52 окна](research/hq_reviews/r189/acceptance/CHAPTER.md) |
| Сравнить капитал и просадки в трех опытах США | [Графики и результаты](research/hq_reviews/r188/acceptance/CHAPTER.md), [интерактивный отчет](research/hq_reviews/r188/acceptance/README.md) |
| Ввести свой учебный счет, получить заявки, сохранить отчет и продолжить из файла | [Единая программа и команды](research/hq_reviews/r200/acceptance/README.md) |
| Ограничить расходы и проверить количество акций Nasdaq | [Лимит и остаток](research/hq_reviews/r187/acceptance/README.md), [расходы](research/hq_reviews/r186/acceptance/README.md) |
| Читать текст ВКР или готовить защиту | [Рукопись и главы](thesis/README.md) |
| Найти метод, данные и расчеты | [Исследование по темам](research/README.md) |
| Найти результат по номеру R | [Циклы США](research/hq_reviews/README.md#задания-и-приемка) |
| Повторить проверку | [Среда, тесты и версии](SETUP.md) |
| Выполнить задание агента | [Порядок работы и границы](AGENTS.md) |
| Открыть старый выпуск или найти переехавший файл | [Архив и прежние пути](archive/README.md) |

## Исследование акций США

[Прогресс к R220 и следующие сроки](research/hq_reviews/r220/acceptance/PROGRESS.md)

[Решение по допуску и ограничения экспериментов](research/hq_reviews/r180/ADMISSION.md)

[При каком штрафе за риск исторический Келли и Марковиц практически равны](research/hq_reviews/r180/acceptance/CHAPTER.md)

### Запустить программу

Вымышленный пример TEST из корня проекта на CPython 3.13 со стандартной библиотекой. Укажите новую папку. Откройте в ней orders.html до покупок и report.html после закрытия. Сохраненный план следующего шага можно открыть в другом процессе

~~~sh
python3 -ISB tools/vkr.py demo my-demo --model B
python3 -ISB tools/vkr.py show my-demo/second
python3 -ISB tools/vkr.py audit my-demo/first
python3 -ISB tools/vkr.py statement report.html --book B --bp 10
python3 -ISB tools/vkr.py us --report usa.html
python3 -ISB tools/vkr.py history --pair B-H --years 5
~~~

[Установка без полного архива, ввод своих остатков и управление по шагам](research/hq_reviews/r200/acceptance/README.md)

[Главный отчет США](research/hq_reviews/r220/acceptance/CHAPTER.md)

[Сравнить два портфеля в интерактивном отчете](research/hq_reviews/r220/acceptance/README.md)

[Выпуски после каждой десятки циклов](https://github.com/BolgovAlex/vkr-portfolio-research/releases)

<details>
<summary>Предыдущие версии программы и отдельные расчеты</summary>

~~~sh
python3 -ISB tools/vkr.py recovery --pair H-M --months 12
python3 -ISB tools/vkr.py balanced --pair B-M
python3 -ISB tools/vkr.py years --pair H-M
python3 -ISB tools/vkr.py closing --stress 5
python3 -ISB tools/vkr.py us --pair B-M
python3 -ISB tools/vkr.py forecast --boost 40
python3 -ISB tools/vkr.py exit H-M --received 75 --withdraw 80
python3 -ISB tools/vkr.py fees H-M --bp 10
python3 -ISB tools/vkr.py attribution B-H --html history.html
~~~

[Как долго инвестор ждал восстановления капитала](research/hq_reviews/r219/acceptance/CHAPTER.md)

[Почему большинство выигрышей не гарантирует меньших потерь](research/hq_reviews/r218/acceptance/CHAPTER.md)

[Как выбор границ года меняет сравнение риска](research/hq_reviews/r217/acceptance/CHAPTER.md)

[Когда две попарные победы не дают первого места](research/hq_reviews/r216/acceptance/CHAPTER.md)

[Главная таблица четырех портфелей США](research/hq_reviews/r215/acceptance/CHAPTER.md)

[Когда смесь прогнозов точнее](research/hq_reviews/r214/acceptance/README.md)

[Сколько можно вывести после продажи](research/hq_reviews/r213/acceptance/README.md)

[Как комиссия меняет сравнение стратегий](research/hq_reviews/r212/acceptance/README.md)

[Как сравнить итоговые суммы на длинной истории США](research/hq_reviews/r211/acceptance/README.md)

[Как проверить стоимость исполнения и деньги на следующую покупку](research/hq_reviews/r210/acceptance/README.md)

~~~sh
python3 -ISB tools/vkr.py slippage B-H --bp 10
python3 -ISB tools/vkr.py explain B-H --issue CUSIP.713448108
python3 -ISB tools/vkr.py depth AMZN-36000-BUY USD10000 --arrival
python3 -ISB tools/vkr.py allocate H 2020-11-30
python3 -ISB tools/vkr.py budget B 2020-06-30 --nav25
python3 -ISB tools/vkr.py execution B 2020-04-30 --report
~~~

[Какое проскальзывание выдерживают капитал и остаток денег](research/hq_reviews/r209/acceptance/README.md)

[Как разобрать результат года по сделкам, начислениям и отдельным бумагам](research/hq_reviews/r208/acceptance/README.md)

[Как связаны сумма заявки, доступные деньги и глубина стакана](research/hq_reviews/r207/acceptance/README.md)

[Как разделить бюджет расходов между заявками](research/hq_reviews/r206/acceptance/README.md)

[Лимит цены одной акции и расходы всего пакета](research/hq_reviews/r205/acceptance/README.md)

[Разбор закрытого шага TEST с бланком и без него](research/hq_reviews/r204/acceptance/README.md)

[Анализ исполнения по книге, дате и выпуску](research/hq_reviews/r203/acceptance/README.md)

[Что стоит неполученный остаток покупки или продажи](research/hq_reviews/r202/acceptance/CHAPTER.md)

[Сколько акций можно получить в пределах 10 б.п. с комиссией](research/hq_reviews/r201/acceptance/CHAPTER.md)

[Почему 69,07 USD в кассе дали 1,72 USD разницы по капиталу](research/hq_reviews/r200/acceptance/CHAPTER.md)

[Как сравнить две модели на заданную сумму и цель по истории США](research/hq_reviews/r197/acceptance/README.md)

[Защита при движении цен и неполном исполнении](research/hq_reviews/r196/acceptance/README.md)

[Условия применения и демонстрация частичного исполнения R180](research/hq_reviews/r180/acceptance/README.md)

| Задача | Материал |
|---|---|
| Запустить демонстрацию и увидеть границы вывода при 10 б.п. | [Программа и инструкция R180](research/hq_reviews/r180/acceptance/README.md) |
| Проследить целую заявку до следующего счета | [Разбор сигналов и исходов R179](research/hq_reviews/r179/acceptance/README.md) |
| Посмотреть вклад лет в результат на истории США | [Годовой отчет R178](research/hq_reviews/r178/acceptance/README.md) |
| Задать свои цены, веса и кассу, получить две целые заявки | [Программа расчета R165](research/hq_reviews/r165/acceptance/README.md) |
| Сравнить два прогноза и Марковица, получить заявки и перенести учебный счет | [Программа двух решений R160](research/hq_reviews/r160/acceptance/README.md) |
| Задать капитал и позиции в предыдущей модели | [Программа на учебных данных R113](research/hq_reviews/r113/acceptance/README.md) |

[Как получить целые заявки или отказ на учебном счете](research/hq_reviews/r150/acceptance/README.md)

[От заявки к допуску покупки на вымышленном счете](research/hq_reviews/r140/results/sol_4/README.md)

</details>

[Выпуск 1997-2021 и команды запуска](research/hq_reviews/r133/acceptance/README.md)

[Интерактивный отчет для открытия после скачивания](research/hq_reviews/r133/acceptance/output/report.html)

[Что можно купить и что остается неизвестным](research/hq_reviews/r133/acceptance/CHAPTER.md)

По 300 месячным решениям для каждой политики воспроизведен расчет в долях. До июня 2019 включительно 270 месяцев без подстановки по положительным позициям. На 65 из них состав целиком денежный. В 17 из 548 отдельных примеров все цели допускают покупку хотя бы одной акции и перенос единицы. Непрерывного счета с целыми акциями на широком рынке нет

Сравниваем три способа ежемесячно выбирать портфель - Келли с историческим прогнозом (H), Келли с бустингом (B) и календарный Марковиц (M). Проверяем, сохраняется ли преимущество по чистому логарифмическому росту после издержек при сопоставимом риске и обороте

В [сравнении за 2019-2021 годы](research/hq_reviews/r79/README.md) каждый год начинали с нового счета. При комиссии 3 б.п. за сторону B опередила M по годовому росту только в 2020 году. Это результат прежней программы на данных разработки. [Годовой риск и перенос на соседние годы](ROADMAP.md#критический-путь) проверяем отдельно для общей реализации

## Готовность работы

[Исследование Московской биржи](ROADMAP.md#moex) на паузе до приемки США и отдельного решения о старте

<!-- roadmap-summary:start -->
| Компонент | Что проверено | Что осталось |
| --- | --- | --- |
| М01-М04. Данные и прогноз | [Панель на 264 датах](research/mop_dynamic_policy/panel_preflight/README.md), [сравнение ML на 47 датах](research/mop_dynamic_policy/quantile_ml/README.md), [три календаря разработки](research/mop_dynamic_policy/three_calendar_comparison/README.md), [контроль четырех месяцев](research/hq_reviews/r63/HORIZON.md), [год H, B и M с нулевым контролем](research/hq_reviews/r67/year3/ANNUAL_RESULT.md) | Перенести единую реализацию на соседние годы. [Три архивных старта](research/hq_reviews/r71/README.md) не подтверждают устойчивый выигрыш ML |
| М05. Годовой риск | [Сценарные границы риска](archive/submission/M09_POST_R30.md), [три годовые шкалы М04](research/hq_reviews/r71/RISK_DATA.md), [неполные годовые исходы М04](research/hq_reviews/r77/m04/RESULT.md) | Для годового сравнения не хватает исходов после обязательных продаж. Для рыночного окна нужен отдельный допуск |
| М06-М07. Итоговое сравнение | [Строгий допуск резерва - 0 из 48](research/completion/s01_nasdaq_cross_volume/README.md) | Выбрать кандидата, зафиксировать его и контроль до просмотра исходов, проверить допуск S10 |
| М08. Приложение | [Удержание фиксированных позиций](research/completion/m08/app/holding_control/README.md) | Сверить показ с принятой политикой. Риск повторных решений рассчитывается отдельно |
| М09-М10. Рукопись и защита | [Рабочая редакция](thesis/MANUSCRIPT.md) и [архив выпуска R33](archive/submission/r33/VERIFICATION.md) | [Проверить итоговый комплект](thesis/ACCEPTANCE.md), PDF, аннотации и материалы защиты |
<!-- roadmap-summary:end -->

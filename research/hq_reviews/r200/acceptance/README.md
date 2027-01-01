# Управление учебным портфелем

Один запускной файл [tools/vkr.py](../../../../tools/vkr.py). Нужен CPython 3.13 со стандартной библиотекой. Программа работает на компьютере, сохраняет документы и формирует автономный HTML. Учебные цены и исполнения TEST вымышлены. Связи с брокером нет

## Быстрый старт

Из корня репозитория запустите в новой папке

~~~sh
python3 -ISB tools/vkr.py demo my-demo --model B
python3 -ISB tools/vkr.py show my-demo/second
~~~

В my-demo откройте orders.html, чтобы увидеть решение до покупок, затем report.html для итога. В first хранятся проведенные операции. В second уже создан следующий план на сохраненных остатках. Шаг 72 начинается с 1 000 USD, заканчивается на 1 001,414259 USD, после перезапуска на шаге 73 должны сохраниться позиции, 207,235223 USD в кассе и 120,119036 USD в требованиях

[Бланк и объяснение очереди до покупок](output/orders.html)

[Отчет о закрытии](output/report.html)

[Как величина кассы связана с изменением капитала](CHAPTER.md)

Для компактной установки в пустой каталог достаточно файлов программы по [перечню](runtime.txt). Пример для Git с поддержкой частичного клона

~~~sh
git clone --filter=blob:none --single-branch --no-tags --no-checkout https://github.com/BolgovAlex/vkr-portfolio-research.git portfolio
cd portfolio
git show HEAD:research/hq_reviews/r200/acceptance/runtime.txt > .git/files
git sparse-checkout set --no-cone --stdin < .git/files
git checkout --detach HEAD
python3 -ISB tools/vkr.py demo my-demo
~~~

## Управление по шагам

Методы H - исторический Келли, B - Келли с бустингом, M - Марковиц. Выбирайте новую папку для каждого решения. Для примера на исходном счете

~~~sh
p=tools/vkr.py
python3 -ISB "$p" plan first --model B
python3 -ISB "$p" sales first --simulate full
python3 -ISB "$p" report first --out before.html
python3 -ISB "$p" buys first --simulate full
python3 -ISB "$p" close first --sample
python3 -ISB "$p" report first --out after.html
python3 -ISB "$p" plan second --book first/closed/next.json --model B
~~~

В любой момент `python3 -ISB tools/vkr.py show first` открывает сохраненный этап. Ключ --json дает данные для программного чтения. Файл report не обновляется автоматически. Для другого этапа создайте новый файл

На этапе продаж и покупок --simulate full означает получение всего предложенного количества по лимитам, half - половины с округлением вниз, none - подтвержденное отсутствие сделок. В команде buys действует защита при движении каждой цены в пределах ±1%. Если даже без покупок нарушены ограничения, программа блокирует покупки. Команда skip записывает явное подтверждение нулевого исполнения только при такой блокировке. Старое превышение при этом сохраняется

## Свои количества и деньги на учебных ценах

~~~sh
python3 -ISB tools/vkr.py plan mine --model H --cash-usd 800 --position TEST_A=12 --claim 71/D/TEST_B=20.00
python3 -ISB tools/vkr.py template mine --out sales.json
~~~

Начальная стоимость равна 940 USD. Повторите --position для других имен и --claim для других требований из учебного набора. Поля через косую черту обозначают шаг, источник (D - право, S - продажа) и выпуск. Для очередного ответа каждый раз используйте новый бланк template текущей папки. Введите ответ, затем выполните команду этапа с --reply вместо имитации

| Этап | Что заполнять в JSON | Пример после заполнения |
|---|---|---|
| Продажи | В data для каждого имени пара из количества со знаком минус и цены в целых центах, например [-1, 999] | `python3 -ISB tools/vkr.py sales mine --reply sales.json` |
| Покупки | В reply.data положительное количество и цена в центах, в пределах orders. Не меняйте запрос, радиус и лимиты | `python3 -ISB tools/vkr.py buys mine --reply buys.json` |
| Закрытие | В data укажите credits по старым требованиям, dividends по старым позициям и next с новым шагом, активным списком и полными ценами в центах | `python3 -ISB tools/vkr.py close mine --reply close.json` |

Для обеих сторон [0, null] означает явный отказ. Незаполненное поле не подтверждает сделку. В credits укажите true при полном зачислении, false если требование осталось открытым. В dividends требуется сумма на одну акцию в миллионных долях USD. Для явного отсутствия дивиденда введите 0. Пример закрытия --sample допустим только при точном соответствии исходному счету. Не переносите ответ с другой папки или другого шага. Бланки храните для последующего разбора. Квитанция в истории подтверждает количество и цену, по ней одной не всегда видно, какой бланк передавался

## Дополнительные действия

~~~sh
python3 -ISB tools/vkr.py trades my-demo/first
python3 -ISB tools/vkr.py repair --book my-demo/first/closed/next.json
python3 -ISB tools/vkr.py buffer --book my-demo/first/closed/next.json --radius-bp 100
python3 -ISB tools/vkr.py history --pair B-H --years 5 --capital 100000
~~~

trades разлагает результат относительно удержания на закрытом шаге. repair и buffer оценивают возврат в лимиты с нулевым или заданным запасом. Счет при этих расчетах не меняется

history обращается отдельно к сохраненным исходам США в долях, без запуска стратегий. В этой сводке сравниваются равные по сроку окна, оканчивающиеся в декабре, на части истории до первой подстановки. Для 25-летней условной истории и целочисленных портфелей действуют разные ограничения

[Доступные исследования США и разрешенные способы повтора](../../r180/ADMISSION.md)

[Сводка и разделение наборов данных США](../../r188/acceptance/README.md)

[Цели и история исходов](../../r197/acceptance/CHAPTER.md)

## Воспроизведение сборки

Полная копия или [файлы сборки](sparse-replay.txt) вместо короткого списка программы. Запуск из корня репозитория

~~~sh
sh research/hq_reviews/r200/acceptance/verify.sh python3
~~~

[Ревизии пяти работ](inputs.json)

[Паспорт](experiment.json)

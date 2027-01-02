# Интерфейс R220

[Постановка](PLAN.md)

[Вопросы и поля каждой роли](HQ_REVIEW_R220.md)

[Общее чтение шести сводок](feed.py)

## Два срока одного опыта в долях

В api.py добавить Path(__file__).resolve().parents[3] в sys.path и импортировать from r220 import feed. Не читать данные при импорте. Использовать feed.cases() и feed.reference(). Копии независимы, доступ только к публичным данным. Общую проверку prepare.py и test_feed.py выполнил штаб. Не импортировать работы других ролей

feed.cases() возвращает кортеж из двух словарей c с id STRICT и FLAT. Поля start, end, months, ready, cash, open_usd, fee_bp - даты, число месяцев, месяцев выбора и правила денег, старт в USD, комиссия в б.п. на сторону. Словари books по feed.BOOKS и pairs по feed.PAIRS. Денежные значения и ставки в строках читать через Decimal, не округлять до подготовки текста

- В books[k] поля nav_usd, cagr_pct, dd_pct, turn_pct, fees_usd - капитал, сложный годовой рост в %, положительная глубина просадки по месячным отметкам в %, годовой оборот в % и накопленные прямые комиссии в USD. Поле substitutions - число подстановок, points - редкие оценки date, nav_usd, dd_pct в начале, в конце каждого календарного года и на финише. Последняя точка STRICT расположена внутри 2019 года, ее нет среди точек FLAT
- В pairs[pair] разности левого и правого счета. delta_usd - разность конечного капитала, year_pct - относительный рост за год в %, mean_bp - средняя логарифмическая разность в б.п. за месяц, turn_pp и dd_pp - разности годового оборота и глубины просадки в п.п. Пороги и статусы R215. В components стоят selection_usd, equity_usd, fee_usd по общему масштабу пары, route дает знаки прямых сравнений. paid_delta_usd - разность самих сумм оплаченных комиссий
- direct_interval содержит status, для AVAILABLE также interval_bp с low, high в логарифмических б.п. за месяц, block_months и growth_rule. Для UNKNOWN запрещено выдавать statistics за прямой доверительный интервал. В fee10_year_pct и fee10_delta_usd готовые внешние границы low, high при комиссии 10 б.п. на прежних долях. В slip есть common и independent - первые сохраненные примеры потери знака на сетке ухудшения цен. Это отдельное условие

[Сводка и интерпретация R215](../r215/acceptance/CHAPTER.md)

## Отдельные расчеты в feed.reference()

- wait - R219 только на STRICT. В books[k] поля below, longest, recovery - число закрытий ниже прежней вершины, наибольшая длина серии и максимальный срок до возврата в завершенных случаях. horizons["12"] - полные входы за год. В pairs[pair] лежат both и relative. У FLAT нет этой сводки
- forecast - R214, список из 27 строк. period = STRICT, ALL (все 300 месяцев), LATE (последние 30). weight = EQUAL, H, B. group = NINE, THREE, OTHER_SIX. H_bp, B_bp, MID_bp - потери квантильного прогноза в б.п., меньше лучше. MID - средний прогноз, его счет не считался. control_margin_bp и decision относятся к диапазону долей бустинга от 40 до 60%. Смысл в [главе R214](../r214/acceptance/CHAPTER.md)
- year - [счет R179](../r179/acceptance/CHAPTER.md) в целых акциях. В books[k].account поля opening.nav_usd и closing.nav_usd в USD, в execution.all - submitted, filled, rejected и fee_usd. В pairs по feed.WHOLE разность изменений счета change_usd и разложение usd. Последняя стадия PLAN_CLOSE_3, условные выплаты
- budget и stress - [проверка R210](../r210/acceptance/README.md) на тех же книгах. Списки строк с book либо pair. Поле bp - неблагоприятное изменение цен исполнения в б.п., buffer_bp - запас каждой книге в б.п. от 100 000 USD. Денежные delta, low, high, required, min_slack в миллионных долях USD. Строки True и False сравнивать явно. В stress строки направления, обеспеченности и совместного выполнения называются sign, funded, both. Условное ухудшение в пределах лимитов, без повторного принятия торговых решений

## Сдача для общего отчета

В study() без параметров вернуть словарь с cases, bridge, summary и panel. В cases два ключа STRICT и FLAT, значения - результаты функции роли со status="OK", months и указанными в задании полями. В bridge единый дополнительный расчет роли. Сравнения по парам у Sol 2 и Sol 4 в bridge["pairs"][pair], по книгам у Sol 4 в bridge["books"][k]. Не размножать независимый год по горизонтам. В summary оставить главный численный результат и область применимости

Числа счетчиков целые, дробные значения - строки с точкой без разделения тысяч, минимум 8 знаков точности в расчетных различиях. Названия денежных полей с суффиксом _usd, процентов _pct, разностей _pp, базисных пунктов _bp. Выводить UNKNOWN при отсутствии нужного входа и STOP для конфликта. В каждой роли нужен компактный ответ panel для включения в общий HTML, понятный без открытия кода. Заголовки и числа по-русски, с единицами и короткими подписями. Из results/ROLE/README.md ссылка на контракт идет через ../../CONTRACT.md, на прежний цикл через ../../../r215/acceptance/CHAPTER.md. Данные и тесты только открытые, без частных путей или необработанных ошибок

В роли опубликовать README.md, api.py, run.py, test_*.py и компактный output/summary.json без журналов. Одна таблица panel со строковыми полями по примеру ниже, все значения ячеек строковые, без Markdown и HTML. От 2 до 6 столбцов, от 2 до 12 строк одинаковой ширины, подпись единиц и знаменателя

~~~json
{"title":"Вопрос","answer":"Результат со счетчиком","columns":["Пара","Число наборов"],"rows":[["B-M","Пример"],["H-M","Пример"]],"note":"Смысл знаменателя и ограничение вывода"}
~~~

run.py ROOT OUT получает корень копии и новый внешний каталог результата. Создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме остановиться с коротким STOP или UNKNOWN. Использовать стандартную библиотеку, сеть только для GitHub. PY, REV и ROLE заданы в поручении. Свою отдельную копию new и out создать вне рабочей копии штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r220
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r220-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~

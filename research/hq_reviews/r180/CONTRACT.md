# Интерфейс R180

[Постановка и границы расчета](PLAN.md)

[Общее чтение M03 R2](feed.py)

[Роли](HQ_REVIEW_R180.md)

CPython 3.13 со стандартной библиотекой. В run.py и тестах добавить каталог Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r180 import feed. Не импортировать работы других чатов R180. Аналитические входы - только объекты feed. Не вызывать старые программы и торговые модули

## Общие входы

- feed.cases() выдает три Pair по порядку M1, M3, M10. Можно получить одну через feed.pair("M3"). У p есть key вида H-M3, книги h и m, опубликованный раздел stats из comparison.json по этой паре. Книга H общая, берется из архива γ=3 один раз. feed.book(key) принимает H, M1, M3, M10
- У книги есть key, daily, end, decisions, orders, fills, refusals, evidence, schedule. В daily 503 оценки Balance с полями date, cash, sales, rights, equity, nav, end - последняя оценка. Все даты строками ISO, суммы Balance в USD как Fraction. Ключи в decisions и orders - даты решения. Строки orders по каждому ключу имеют три поля - выпуск, подписанное количество, лимит. В fills идут дата исполнения, выпуск, количество, цена и комиссия. В этих исходных строках числа записаны строками. Календарь schedule содержит 24 пары дат после исполнения, включая обе границы
- В decisions хранятся исходные записи из rerun.methods. На дате сигнала есть signal_positions, before_trade_risk, status и after_trade. После сделки есть execution_session, positions, independent_risk и fixed_target_passed. Числа с плавающей точкой в JSON прочитаны как Decimal. В evidence сохранено описание ISRG из того же файла, идентификатор feed.ISRG. Общий календарь, тариф и область разработки проверяет штаб
- В p.stats имеются complete_post_execution_periods, monthly_inference, execution и s01_observed_guardrail_references. Для месячных интервалов использовать сохраненные monthly_log_interval. Дополнительные поля смотреть в исходной записи. Публикуемые числа могут быть округлены. Вывод точен только для данных этой записи. Не снижать точность сравнения предварительным округлением. Для вычислений использовать Fraction или Decimal с точностью от 40 знаков
- В результатах USD строками с шестью знаками, логарифмические б.п. и п.п. строками с восемью знаками, количества целыми, точные пороги несократимыми дробями [числитель, знаменатель]. Для этого есть feed.fmt(q,digits=8) и feed.exact(q). Отсутствие значения None с явной причиной. При равенстве экстремумов выбирать первую дату или лексикографически первую тройку

## Интерфейс api.py

Каждая роль возвращает словарь с обязательными полями. Добавляйте необходимые подробности и поясняйте в README.md. Отдельно study() собирает cases в порядке feed.cases(), элементы с ключами pair и result. В pair записать p.key, в result результат функции роли. Для Sol 1 и Sol 4 в study() дополнительно books со словарем четырех книг по feed.KEYS

- Astra - effect(p) возвращает intervals, monthly_bp, delta_bp, opening_bp, tail_bp, full_bp, blocks. intervals - количество полных интервалов. В blocks строковые ключи 6, 3, 12. В каждом lower_bp, upper_bp, radius_bp, verdict. Последнее поле одно из H_THRESHOLD, CONTROL, EQUIVALENT, UNDECIDED, где H_THRESHOLD означает только численную ветвь до проверки ограничений
- Sol 1 - limits(p) возвращает drawdown_diff_pp, turnover_diff_pp, drawdown_slack_pp, turnover_slack_pp, observed_ok, adaptive_var. observed_ok - логическое значение по двум известным условиям, adaptive_var - статус годового риска адаптивной политики. risk(book) возвращает signals, missing_before, unverified_after, by_status и детали
- Sol 2 - path(p) возвращает dates, opposite, first, last, longest, terminal, rows. dates и opposite - числа закрытий, первое и последнее расхождение в first и last. Функция point(p,day) возвращает date, cash_usd, sales_usd, rights_usd, equity_usd, nav_usd как разности H минус M и дополнительные сведения. Ее результат на конец записать в terminal
- Sol 3 - region(p) возвращает minimum_usd, maximum_usd, full_usd, cash_usd, vertices, cuts, square. Все итоги как разности H минус M. В cuts ключи a, b, c, diagonal. Для каждого kind из POINT, NONE, ALL и root как точная дробь при POINT либо None. POINT только в пределах [0,1]
- Sol 4 - holding(book) возвращает shares, equity_usd, refused_sales, first_refusal, last_fill, valuation_start и данные расчета ISRG. refused_sales - число заявок на продажу ISRG без исполнения. Цена при равенстве рассчитывается в threshold(p) с полями kind, price, mark_usd, full_usd. Для неотрицательной цены равенства kind равен POINT и price - точная дробь в USD, иначе NONE или ALL и price равна None. mark_usd - оценочная цена ISRG на конец, full_usd - разность NAV по паре при исходной отметке

## Сдача
run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные публичные таблицы, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r180
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r180-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~

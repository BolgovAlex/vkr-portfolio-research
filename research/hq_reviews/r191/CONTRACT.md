# Интерфейс R191

[Постановка и формулы](PLAN.md)

[Задания](HQ_REVIEW_R191.md)

[Функции доступа](feed.py)

## Единый вход

CPython 3.13 со стандартной библиотекой. В тесте и run.py добавить Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r191 import feed. Публичная функция принимает объекты в памяти, не изменяет их и не читает файлы. В study() без параметров получить данные через feed, вернуть словарь с итогами, разрезами и примерами. Не запускать подготовку и прежние опыты

- feed.books("R19") и feed.books("R77") независимо возвращают словари с ключами H, B, M. Каждое значение - список из трех словарей в порядке режимов 0, 1, 2. Поля version, book, regime (int), weight (Fraction), status (PASS или UNKNOWN), nav_usd (Decimal или None). feed.CASH - начальные 100000 USD в Decimal. По отдельному счету передавать список трех строк, по версии - весь словарь. Никаких нулей за пропуски и объединения версий
- В каждом результате обязателен ключ status. PASS для установленной величины. При неизвестном результате дать UNKNOWN и None в соответствующих полях. Для Sol 4 статус верхнего уровня означает возможность выполнить сравнение покрытия. При неверном входе ValueError с коротким STOP
- Точные доли и деньги считать через Fraction или Decimal без преждевременного округления, логарифмы через Decimal.ln() с localcontext от 50 значащих цифр. Все расчетные числа в JSON записать десятичными строками минимум с 12 знаками после запятой, целые счетчики как int. Поля с суффиксом bp в базисных пунктах, usd в долларах. Доли и расстояния от нуля до единицы записывать без перевода в проценты. Дополнительные поля допустимы. Все ярлыки H и B относятся к конкретной версии

## Функции в api.py

**Astra** - kelly(rows) по одной книге R19. Вернуть mean_return, slope_one, log_full_bp, optimal_x, optimal_log_bp. slope_one означает производную в единице без перевода в б.п. В study() ключи H, B, M и pair. В pair дать min_b_minus_h_usd, log_gap_bp для полной доли и cash_unique (bool для треугольника смесей)

**Sol 1** - distance(rows) по одной книге R19. В marginal, full_log, full_optimum по словарю с tv, weights (три вероятности на границе), attained (bool для целевого условия), residual (сумма трех коэффициентов с весами на границе до округления). В study() ключи H, B, M

**Sol 2** - risk(rows) по одной книге R19. Для x=1 при заданных весах поля var95, es95 как доли потери. Для тех же весов максимальные доли max_x_var, max_x_es. Для x=1 в var_shift и es_shift дать tv, weights, attained и loss (значение соответствующей меры на границе с учетом скачка). В study() ключи H, B, M

**Sol 3** - reserve(rows) по одной книге R19. Для суммы сверх исходных 100000 USD дать reserve_usd, total_usd, max_loss_usd, loss_fraction, previous_fraction (при уменьшении запаса на один цент), log_bp (с учетом запаса). В study() ключи H, B, M и common для общего минимального запаса H и B с полями reserve_usd, H_log_bp, B_log_bp

**Sol 4** - coverage(early, later) по двум словарям из feed.books. В каждом из ключей R19, R77 дать пары B-H, B-M, H-M. Для каждой пары поля paired_mass, unknown_mass, known_log_contribution_bp (без перенормировки), gap_status, log_gap_bp и ratio_boundary (для неполной пары отношение левого капитала к правому на неизвестной массе, при котором средняя разность логарифмов равна нулю, для полной None). В study() вернуть этот результат и анализ потери режимов

## Публикация

run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные входы R191, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r191
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r191-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~

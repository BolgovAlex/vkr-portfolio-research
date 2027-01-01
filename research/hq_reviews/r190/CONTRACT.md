# Интерфейс R190

[Постановка и формулы](PLAN.md)

[Задания](HQ_REVIEW_R190.md)

[Функции доступа](feed.py)

## Единый вход

CPython 3.13 со стандартной библиотекой. В test и run.py добавить Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r190 import feed. Публичная функция принимает объекты в памяти, не изменяет их и не читает файлы. В study() без параметров получить данные через feed, вернуть словарь с итогами, разрезами и примерами. Не запускать подготовку и прежние опыты. Вся расчетная информация уже дана в четырех общих CSV

- feed.BOOKS = H, B, M, E. feed.months() дает список months из 300 словарей. step от 1 до 300, day - сигнал, end - закрытие в ISO. Флаг ready означает допуск выбора акций. Флаг strict указывает участок до первой подстановки. Поля H, B, M, E - bool прямой подстановки для соответствующей книги на этом шаге. Пустого движения всех цен из этих полей вывести нельзя
- Окно i от 0 до 288 охватывает months[i:i+12], начальная оценка относится к day первого шага, последняя - к end последнего. Например, i=0 начинается 31.12.1996. Фаза i % 12, фаза 0 дает календарные годы. Для прямого влияния считать только месяцы внутри отрезка, для наследования отдельно учесть предшествующую историю
- feed.risks() дает словарь {book: risk}. У каждой записи book, windows, above_25 (число строгих превышений порога по конечной потере), var_vs_25 (NEGATIVE означает строго меньше 25%), es_pct, annual_turnover_pct, drawdowns (число окон с просадкой свыше 25%). Относится к первым 270 месяцам. es_pct и annual_turnover_pct округлены до шести знаков. Точных потерь по датам нет
- feed.phases() дает список из 48 словарей с phase, book, windows, above_25 для исходных окон. Из агрегатов нельзя определить конкретный старт превышения
- feed.accounts() дает словарь {book: {scope: account}}. scope равен STRICT или FLAT. У записи book, scope, months, end, nav_usd, fees_usd, turnover (сумма месячных долей оборота), max_drawdown (доля), substitutions (число прямых подстановок). Последний тариф уже учтен в оценке. Каждая книга начиналась со 100 000 USD. FLAT содержит первые 270 шагов. Не складывать результаты разных горизонтов

Использовать целую арифметику для рангов и точных счетчиков, Decimal с точностью от 40 значащих цифр через localcontext для отношений, без промежуточного округления. В JSON расчетные числа в десятичных строках с точностью не менее восьми знаков после запятой, счетчики и номера целые, bool и None, даты ISO. Суффикс pct означает проценты, pp - разность в процентных пунктах. Указанные имена ключей обязательны, дополнительные допустимы. Непригодный вход дает ValueError с коротким STOP. При нехватке сведений указать UNKNOWN

## Функции в api.py

**Astra** - identify(risk, total) на одной записи risk и общем числе окон 289. Вернуть book, known, total, unknown, max_allowed (число допустимых строгих превышений), lower_pct, upper_pct (границы доли всех превышений), new_to_breach (сколько новых превышений достаточно для нарушения), safe_to_pass (сколько из неизвестных должны быть подтверждены как потери не более 25%, чтобы остаток уже не менял допуск), var_status, es_status из PASS, BREACH, UNKNOWN. Для недостижимого численного условия вернуть None, если выполнено заранее, вернуть 0. Статусы только для эмпирического полного календаря

**Sol 1** - limits(candidate, reference), аргументы - два словаря по scope из feed.accounts(), reference указывает на M. Вернуть book, rows (список в порядке STRICT, FLAT, ключи scope, turnover_pct, turnover_gap_pp, drawdown_pct, drawdown_gap_pp, turnover_pass, drawdown_pass), remaining_turnover_gap (максимальная допустимая разница сумм долей оборота за последние 30 шагов в единицах поля turnover, может быть отрицательной), actual_turnover_gap (разница сумм долей на этих шагах в FLAT), minimum_m_drawdown_pct (минимальная просадка M с учетом уже известной, нужная для выполнения ориентира при неизменной просадке кандидата)

**Sol 2** - calendar(months, phases) на всех датах и всех фазах. Вернуть windows (список из 289 словарей window, start, end, phase, strict, strict_start, ready_steps, где strict и strict_start - bool для конечной и начальной оценки), phases (список из 48 словарей book, phase, known, total, unknown, above_25, max_allowed, var_status), strict_windows, dependent_windows. Статус по количеству превышений только соответствующей фазы, правила как у Astra

**Sol 3** - crossover(left, right) для двух словарей по scope из feed.accounts(). Вернуть pair (например H-M), strict_gap_usd, flat_gap_usd, left_factor, right_factor (множители стоимости от июня 2019 до декабря 2021 в FLAT), tie_ratio (порог отношения левого множителя к правому), observed_ratio (в FLAT), relative_buffer_pct (100 умножить на observed_ratio / tie_ratio минус единица в скобках, то есть 100 × (observed_ratio / tie_ratio - 1)), fee_gap_usd (разность комиссий только последних 30 шагов). В study() все шесть неупорядоченных пар в порядке feed.BOOKS

**Sol 4** - exposure(months, book) на общем списке и строковом коде книги. Вернуть book, dates (список end прямых подстановок), direct (число годовых окон с прямой подстановкой), inherited_only (без прямой, но с прежней подстановкой), strict (число без обоих видов), hits (число пар окно и шаг прямой подстановки), windows (список 289 словарей window, direct_steps как список значений step, prior как bool наличия подстановки до окна). Не складывать книги разных счетов как разные рыночные события

## Публикация

run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные входы R190, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r190
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r190-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~

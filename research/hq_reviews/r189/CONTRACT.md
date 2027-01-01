# Интерфейс R189

[Постановка и формулы](PLAN.md)

[Задания](HQ_REVIEW_R189.md)

[Функции доступа](feed.py)

## Один вход

CPython 3.13 со стандартной библиотекой. В test и run.py добавить Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r189 import feed. Публичная функция принимает данные в памяти и не меняет их. В study() без параметров получить ряды и календарь через feed, вернуть словарь с итогами, разрезами и примерами. Других функций ролей не вызывать. Не запускать подготовку и прежние опыты

- feed.paths() дает словарь {book: rows}. Коды H, M1, M3, M10. В каждой из 503 строк book, date в ISO, phase, point (целое 0..24 или None), суммы Decimal в USD cash_usd, pending_usd, rights_usd, equity_usd, nav_usd, gross_usd, fee_usd. Первые четыре образуют nav_usd. gross_usd - абсолютный оборот, fee_usd - начисленная положительная комиссия. У строки START оба потока None
- feed.windows() дает 13 словарей w. Поля window (номер i от 0 до 12), lo и hi (включительные индексы дат в 503 строках), start и end (ISO), days (календарные дни между границами), steps (число дневных переходов)
- feed.section(rows,w) возвращает список от lo до hi включительно. Начальная оценка уже после операций своей даты. Суммы потоков считать только по segment[1:]. Индекс в общем календаре равен lo плюс номер в segment
- Доли и отношения считать Decimal с точностью от 40 значащих цифр через localcontext, без промежуточного округления. В JSON денежные суммы и проценты - десятичные строки с точностью не менее восьми знаков после запятой у расчетных показателей, целые счетчики и номера, bool, даты ISO, пропуск None. Для полей с суффиксом pct умножать на 100, разность процентных значений в п.п. При несовместимом входе ValueError с коротким STOP
- Итоговая потеря положительна при убытке. Просадка и глубина от старта неотрицательны. При равенстве экстремумов брать первый индекс. Для каждой публичной функции вернуть словарь с указанными ключами, дополнительные поля допустимы

## Функции в api.py

**Astra** - tail(rows, windows) на одном счете, ключи book, losses_pct (список в порядке окон), worst_window, var95_pct, es95_pct, positive_count, over25_count, boundary_var95_pct, boundary_es95_pct, adaptive_var (строка UNKNOWN). Последние два числа до статуса - по окнам 0 и 12 с равной массой

**Sol 1** - pair(left, right, windows) для H и одного M. Ключи pair (например H-M3), windows (список словарей window, loss_diff_pp, drawdown_diff_pp, ordering), opposite_count. Разности H минус M. ordering равен TIE при любом равенстве, OPPOSITE при разных ненулевых знаках, SAME иначе

**Sol 2** - path(segment) на одном отрезке feed.section. Ключи book, window, loss_pct, from_start_pct, drawdown_pct, peak, trough, recovery (даты, при отсутствии восстановления None), gain_with_drop (bool, L < 0 и D >= 10%). При D = 0 пик, дно и восстановление равны начальной дате

**Sol 3** - account(segment) на одном отрезке feed.section. Ключи book, window, nav_change_usd, cash_change_usd, pending_change_usd, rights_change_usd, equity_change_usd, gross_usd, fee_usd, opposite (bool, изменения свободных денег и NAV строго разных знаков). Изменения конечное минус начальное

**Sol 4** - overlap(rows, windows) на одном счете. Ключи book, counts (24 целых числа, сколько раз каждый интервал вошел в окна), joint_steps (13 на 13, число общих месячных интервалов для каждой пары окон), worst_step (номер конца худшего по простой доходности месяца, 1..24), worst_count (сколько окон его содержат), boundary_growth_pct (рост на 24 интервалах по двум граничным окнам)

## Публикация

run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные входы R189, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r189
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r189-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~

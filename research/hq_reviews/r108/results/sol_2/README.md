# R108 Sol 2. Сколько дат выдерживает заданную ширину

`history.py` проверяет календарь, считает характеристики ширины и непрерывные участки. `retrospective.py` отдельно принимает пересечения с последним сигналом. Модули работают со словарями и списками Python. Чтение и запись выполняет `run.py`

Минимальный вызов после загрузки модулей через importlib, как в `run.py`

~~~python
rows = run.read_months(repo / run.TASK, history)
window = history.window(rows, 25)
print(history.history_stats(window, "full"))
print(history.threshold_history(window, "full", 2500))
~~~

- [history.csv](output/history.csv) - семь серий по четырем окнам. Пары и потеря относительно n относятся ко всему окну, минимум привязан к первому сигналу достижения. Медиана сохраняет половину единицы
- [thresholds.csv](output/thresholds.csv) - все пять порогов для каждой серии. Участки ending идут назад от последнего месяца окна, longest выбирает ранний из самых длинных. Полные календарные годы перечислены в passing_calendar_years. complete_12m_blocks показывает число полных 12-месячных отрезков внутри участка. UNKNOWN прерывает подтвержденный участок, possible_months показывает верхнюю границу при прохождении неизвестных дат
- after_reserve описывает остаток после первых 60 месяцев исходного окна, reserved_width_status отдельно отражает ширину на зарезервированных месяцах. ending_after_training отводит 60 месяцев от начала уже подтвержденного участка до декабря 2021. Обе величины относятся к календарю и ширине
- [panel.csv](output/panel.csv) - сопоставимые по дате численности независимых источников. Поименное пересечение UNKNOWN
- [terminal.csv](output/terminal.csv) и [terminal_months.csv](output/terminal_months.csv) - потери от отбора по последней дате. Доля по окну равна отношению сумм. Нулевой знаменатель оставляет долю UNKNOWN
- [fixed.csv](output/fixed.csv) - пределы для постоянного состава. MONTHLY_ONLY означает, что порог выполняется с обновляемым набором и выше верхней границы постоянного. FIXED_WIDTH означает достаточную нижнюю границу постоянного набора

[Раздел для ВКР](output/section.md), [сводка](output/summary.json). Использованы только месячные счетчики вторичной копии meliodaz и обезличенные пересечения из описи. Рыночный допуск STOP, готовность обучения и рыночный результат UNKNOWN

## Повтор

Проверено на CPython 3.13.2 со стандартной библиотекой. SHA-256 описи `sol_2.sha256` - `1bcf52c0e0083d2d8fdd3954edb24a1dc4bee5d7a46c5aa9343771912b680f66`

~~~sh
r=research/hq_reviews/r108/results/sol_2
out=$(mktemp -d)/result
shasum -a 256 -c research/hq_reviews/r108/sol_2.sha256
python3.13 -I -B -m unittest discover -s "$r"
python3.13 -I -B "$r/run.py" "$PWD" "$out"
diff -qr "$r/output" "$out"
~~~

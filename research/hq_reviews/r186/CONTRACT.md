# Интерфейс R186

[Вопрос и определения](PLAN.md)

[Задания](HQ_REVIEW_R186.md)

[Подготовленные строки](feed.py)

## Одни входы для всех

CPython 3.13 со стандартной библиотекой. В тестах и run.py добавить Path(__file__).resolve().parents[3] в начало sys.path. В api.py использовать from r186 import feed. В study() получить rows = feed.cases(). Это список из 2 592 словарей. Отдельная функция роли получает одну строку r или группу строк в памяти. Не менять их, не читать дополнительные данные из функции. Только study() загружает общий набор, возвращает словарь с числами для вывода и ограничениями. Повторять подготовку или открывать исходные опыты не нужно

- case_id уникален. Три альтернативы с одним order_id отличаются delay_ms. Время signal_ns и arrival_ns задано в наносекундах от начала дня. Группу нужно отсортировать по delay_ms численно. side равен BUY или SELL, symbol - инструмент. shares - запрос, offset_bp - отступ от лучшей цены. l1_status - ответ по первому уровню
- status принимает FULL, PARTIAL, REJECT, UNKNOWN. В первых трех случаях scope равен COMPLETE и q_lo = q_hi. При UNKNOWN причина reason равна DEPTH, scope равен VISIBLE_ONLY. Поля цен сделки, стоимостей и итогов счета тогда относятся только к видимым q_lo. Конечный размер неизвестен внутри [q_lo, q_hi]. Ни одну такую строку не включать в точный результат. У REJECT q_lo = 0, относительная цена и vwap_usd отсутствуют
- Все поля из feed.COUNTS целые. Цены, деньги и б.п. из feed.RATIOS имеют тип Fraction или None. Пустая причина - пустая строка. Денежные поля заданы в USD. Переводить в float для решения у порога нельзя. В ответах JSON записывать точные отношения и суммы как str(Fraction(...)), отсутствие как None, счетчики как int, признаки как bool. Округление только для чтения. Неопределенный показатель не считать нулем
- signal_mid_usd это m0, середина среза того же поручения с нулевой задержкой. arrival_mid_usd это ma и поле mark_usd счета R23. Обе оценки счета сделаны по ma. vwap_usd это v. gross_usd равно q_lo × v, fee_usd составляет 3 б.п. от gross_usd. Для каждого случая отдельный счет. Изменение стоимости счета nav_change_usd плюс total_usd равно movement_usd
- A соответствует slippage_bps_arrival. P получаем из pre_fee_usd, T соответствует total_bps_signal. В разложении T все четыре компонента movement_usd, spread_usd, depth_usd и fee_usd нужно делить на одну базу q_lo × m0 и умножать на 10 000. Те же USD на другой базе меняют число б.п. Для отказа относительные величины None

## Обязательный ответ функций в api.py

Каждая функция возвращает словарь. У одиночной строки всегда есть case_id, status и scope. У группы есть order_id. Ниже перечислены дополнительные обязательные ключи. Для пустого знаменателя вернуть None, в том числе в зависимых признаках. При несовместимых входах ValueError с коротким STOP. Дополнительные поля допустимы

1. Astra - classification(r). Ключи a_bp, p_bp, t_bp, movement_bp, spread_bp, depth_bp, fee_bp, a_over, p_over, t_over, missed, reverse. missed означает A ≤ 10 и T > 10, reverse означает T ≤ 10 и A > 10. У VISIBLE_ONLY эти показатели описывают только видимую часть
2. Sol 1 - compare(group), где group это список трех словарей одного поручения. Ключи all_positive, all_full и pairs. all_positive требует трех точных положительных исполнений. pairs - список в порядке (0,100), (0,1000), (100,1000) мс. В каждой паре early_ms, late_ms, delta_q, delta_a_bp, delta_p_bp, delta_t_bp. Разности позднее минус раннее. Количество сравнимо при двух COMPLETE, ставки только при двух точных положительных
3. Sol 2 - account(r). Ключи start_nav_usd, end_nav_usd, nav_change_usd, available_usd, pending_usd, end_shares, movement_usd, total_usd и residual_usd. В остатке сверить total_usd + nav_change_usd - movement_usd. У VISIBLE_ONLY вывод только по видимому исполнению с явной пометкой
4. Sol 3 - budget(r). Ключи max_fee_bp, feasible_zero, t_by_fee, over_by_fee. Последние два словаря с ключами "0", "3", "10" для тарифов в б.п. от gross_usd. Отрицательную границу тарифа сохранять. При отказе значения по каждому тарифу и обе одиночные оценки None
5. Sol 4 - depth(r). Ключи l1_status, q_lo, q_hi, a_floor_bp, t_floor_bp, certain_a_over, certain_t_over, may_change_qty. Для положительного q_lo указать нижние границы по известной части. У неизвестного итога false для certain означает отсутствие доказательства превышения по этой границе. При отказе границы и оба признака превышения None

## Сдача


run.py принимает корень копии и новый внешний каталог результата, создает там summary.json с {"result": result}. Его копию коммитить в output/summary.json своей папки. При проблеме команды остановиться с коротким STOP или UNKNOWN, без вывода содержимого входов и личных путей. Только выданные входы R23, сеть только для GitHub

PY - абсолютный путь к интерпретатору. REV - выданный SHA. У каждой роли ROLE своя новая копия new и новый каталог out за ее пределами. При повторе опубликованной работы использовать ревизию роли и отсоединенный HEAD. Общая чистая сборка только у штаба

~~~sh
git clone --filter=blob:none --no-checkout --no-tags --single-branch https://github.com/BolgovAlex/vkr-portfolio-research.git "$new"
cd "$new"
p=research/hq_reviews/r186
git show "$REV:$p/$ROLE-paths.txt" >.git/input-paths
git sparse-checkout set --no-cone --stdin <.git/input-paths
git switch -c "research/r186-$ROLE" "$REV"
shasum -a 256 -c "$p/$ROLE.sha256"
r="$p/results/$ROLE"
"$PY" -I -S -B -m unittest discover -s "$r"
"$PY" -I -S -B "$r/run.py" "$PWD" "$out"
~~~

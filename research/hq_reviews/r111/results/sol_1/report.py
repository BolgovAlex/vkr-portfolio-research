"""Подстановка измеренных результатов в фрагмент рукописи."""


def number(value, spec=".4f"):
    return format(value, spec).replace(".", ",") if value is not None else "UNKNOWN"


def modes_table(data):
    rows = [
        "| Группа | Спаривание | Средний след | Средняя парная ковариация | Доля внедиагональных квадратов, % | Среднее D | Медиана D | Диапазон D |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for group, modes in data["modes"].items():
        for mode in ("SYNC", "SHIFT", "SORT"):
            metrics = modes[mode]
            effective = metrics["dimension"]
            trace = number(metrics["trace"]["mean"], ".6f")
            covariance = number(metrics["mean_cov"]["mean"], ".7f")
            share = number(metrics["offdiag_share"]["mean"] * 100, ".2f")
            interval = f'{number(effective["minimum"], ".2f")} - {number(effective["maximum"], ".2f")}'
            rows.append(
                f'| {group} | {mode} | {trace} | {covariance} | {share} | {number(effective["mean"])} '
                f'| {number(effective["median"])} | {interval} |'
            )
    return "\n".join(rows)


def windows_table(data):
    rows = [
        "| Группа | Смена состава | Среднее изменение D по модулю от окна | От состава | Вклад состава на датах его смены | Изменение парной ковариации от окна | От состава |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for group, window in data["windows"].items():
        measures = window["magnitude"]
        dimension = measures["dimension"]
        covariance = measures["mean_cov"]
        rows.append(
            f'| {group} | {window["changing"]} из {window["transitions"]} | {number(dimension["window"]["mean"])} '
            f'| {number(dimension["composition"]["mean"])} | {number(window["changing_dimension"]["mean"])} '
            f'| {number(covariance["window"]["mean"], ".7f")} | {number(covariance["composition"]["mean"], ".7f")} |'
        )
    return "\n".join(rows)


def section(data):
    first, last = data["modes"]["FIRST"], data["modes"]["LAST"]
    sync, shift, sort = data["example"]
    worst = data["worst_update"]
    cross = data["worst_covariance_move"]
    diagonal = data["worst_matrix_element_move"]
    change = data["biggest_dimension_composition"]
    calendar = data["calendar_status"]
    text = [
        "# Ковариации и эффективная размерность исторических изменений цен",
        f"""В американской выборке разработки на {data["date_count"]} из {sum(calendar.values())} сигнальных месяцев доступны две матрицы по 60 общих прошлых наблюдений для 16 выпусков. Первый и последний сигналы приходятся на {data["first_signal"]} и {data["last_signal"]}. Для {calendar["NO_PANEL"]} месяцев панели нет, для {calendar["WARMUP"]} длины истории недостаточно, для {calendar["THIN"]} в полном пуле меньше 16 выпусков

Пригодные входы относятся к месяцам управления с {data["first_return_month"]} по {data["last_return_month"]}, в том числе к {len(data["full_calendar_years_with_input"])} полным календарным годам. Для сигнала с номером $t$ использованы строки с $t-61$ по $t-2$. Даты взвешены поровну внутри каждой группы FIRST и LAST. Соседние окна имеют 59 общих месяцев, поэтому средние ниже описывают выборку перекрывающихся окон""",
        r"""## Моменты внутри одного окна

Для столбцов $i,j$ вычислялись средние $\mu_i=n^{-1}\sum_s x_{si}$ и ковариация $C_{ij}=n^{-1}\sum_s(x_{si}-\mu_i)(x_{sj}-\mu_j)$ с делителем $n=60$. Средняя парная ковариация - сумма $C_{ij}$ при $i<j$, деленная на $16\cdot15/2=120$. Поскольку $C$ симметрична, $\operatorname{tr}(C^2)=\sum_{ij}C_{ij}^2$. Внедиагональная доля - $2\sum_{i<j}C_{ij}^2/\operatorname{tr}(C^2)$. Изменения цен заданы в долях, ковариации измеряются в квадратах долей, а $\operatorname{tr}(C^2)$ - в четвертых степенях долей

Эффективная размерность $D=(\operatorname{tr}C)^2/\operatorname{tr}(C^2)$ показывает, насколько дисперсия сосредоточена в нескольких направлениях. Матрица ковариации положительно полуопределена. Для ее $r$ положительных собственных значений $\lambda_i$ выполнено $\sum_i\lambda_i^2\le(\sum_i\lambda_i)^2\le r\sum_i\lambda_i^2$. Первая граница следует из неотрицательности попарных произведений, вторая - из неравенства Коши - Буняковского. Поэтому $1\le D\le r\le\min(d,n-1)$ для ненулевой ковариации. Нижняя граница достигается при одном направлении, верхняя $D=r$ - при равных положительных собственных значениях. Постоянный столбец дает нулевую строку и столбец и сам по себе $D$ не меняет. При нулевой ковариации отношение неопределено

SYNC сохраняет календарное спаривание наблюдений. SHIFT в столбце $j$ берет строку $(s+7j)\bmod n$, SORT совмещает по порядку значения из независимо отсортированных столбцов. В обоих искусственных вариантах меняются только совместные строки. SHIFT может сохранять статистические связи, даже если исходные месяцы сопоставлены по-разному""",
        modes_table(data),
        f"""Средний размах средних по 16 выпускам равен {number(first["SYNC"]["mean_range"]["mean"] * 100, ".2f")} п.п. в FIRST и {number(last["SYNC"]["mean_range"]["mean"] * 100, ".2f")} п.п. в LAST. Средняя дисперсия выпуска равна соответственно {number(first["SYNC"]["trace"]["mean"] / 16, ".6f")} и {number(last["SYNC"]["trace"]["mean"] / 16, ".6f")}. Для всех трех спариваний набор каждого столбца совпал полностью, максимальные машинные расхождения средних и дисперсий равны {number(data["max_mean_drift"], ".0f")} и {number(data["max_variance_drift"], ".0f")}

Относительно SYNC размерность выросла в SHIFT на {first["paired_dimension"]["SHIFT"]["increased"]} датах FIRST и {last["paired_dimension"]["SHIFT"]["increased"]} датах LAST и уменьшилась в SORT на {first["paired_dimension"]["SORT"]["decreased"]} и {last["paired_dimension"]["SORT"]["decreased"]} датах соответственно. На примере FIRST от {data["first_signal"]} числитель $D$ во всех трех вариантах равен квадрату {number(sync["trace"], ".9f")}, а знаменатели SYNC, SHIFT и SORT равны {number(sync["trace_square"], ".9f")}, {number(shift["trace_square"], ".9f")} и {number(sort["trace_square"], ".9f")}. Размерность меняется с {number(sync["dimension"], ".2f")} до {number(shift["dimension"], ".2f")} и {number(sort["dimension"], ".2f")}

Одинаковые средние и дисперсии отдельных выпусков совместимы с разной геометрией квадратичной меры риска Марковица. Наблюдаемый порядок значений $D$ относится к этой выборке""",
        r"""## Переход на следующий месяц и смена состава

Пересечение выпусков в соседних окнах совмещено по ключу в порядке первой даты. Пусть $G$ - показатель матрицы, $F_0,F_1$ - полные составы двух дат, $I=F_0\cap F_1$. Изменение между полными составами равно сумме трех разностей

$$
G(F_1,1)-G(F_0,0)=
\bigl[G(I,0)-G(F_0,0)\bigr]+
\bigl[G(I,1)-G(I,0)\bigr]+
\bigl[G(F_1,1)-G(I,1)\bigr]
$$

Средняя скобка измеряет обновление окна на тех же выпусках. Первая и последняя вместе измеряют смену состава и связанную с ней смену числа столбцов и пар. В таблице модули компонентов усреднены по отдельности""",
        windows_table(data),
        f"""В обеих группах на каждом переходе сохранилось от {data["windows"]["FIRST"]["min_common"]} до {data["windows"]["FIRST"]["max_common"]} выпусков. Суммарно сохранившиеся ключи поменяли слот {data["windows"]["FIRST"]["shifted_positions"]} раз в FIRST и {data["windows"]["LAST"]["shifted_positions"]} в LAST. На переходе {change["signal"]} - {change["next_signal"]} у {change["group"]} изменение размерности составило {number(change["dimension_total"])}. Обновление окна на {change["kept"]} общих выпусках дало {number(change["dimension_window"])}, смена состава дала {number(change["dimension_composition"])}

Для обновления моментов зафиксируем начало координат $c$, например первую строку старого окна. Пусть $S=\\sum_s(x_s-c)$, $Q=\\sum_s(x_s-c)(x_s-c)^\\top$, а $a,b$ - удаляемая и добавляемая строки относительно $c$. Тогда

$$
S'=S-a+b,\\qquad Q'=Q-aa^\\top+bb^\\top,\\qquad
\\mu'=c+S'/n,\\qquad C'=(nQ'-S'S'^\\top)/n^2
$$

После выравнивания ключей на всех {data["transition_count"]} переходах совпали 59 перекрывающихся строк, поэтому формула замены одной строки применима. Прямой расчет повторно центрирует столбцы и берет попарные произведения. Максимальное расхождение среднего равно {number(data["max_update_mean_error"], ".3e")}. Максимальное расхождение элемента ковариационной матрицы равно {number(abs(worst["update_delta"]), ".3e")} в {worst["group"]} на переходе {worst["signal"]} - {worst["next_signal"]}, на диагонали для {worst["update_key_i"]}. Обновленный элемент равен {number(worst["update_numerator"], ".16g")} / {worst["update_denominator"]}, прямой результат равен {number(worst["update_old"], ".16g")}

Самый большой пересмотр внедиагонального элемента пришелся на {cross["signal"]} - {cross["next_signal"]}, {cross["group"]}, выпуски {cross["cross_change_key_i"]} и {cross["cross_change_key_j"]}. Ковариация выросла с {number(cross["cross_change_old"], ".9f")} до {number(cross["cross_change_new"], ".9f")}, или на {number(cross["cross_change_delta"], ".9f")}. Новое значение по формуле обновления равно {number(cross["cross_change_numerator"], ".12g")} / {cross["update_denominator"]}. С учетом диагонали максимальный пересмотр составляет {number(diagonal["change_delta"], ".9f")} для дисперсии {diagonal["change_key_i"]} на переходе {diagonal["signal"]} - {diagonal["next_signal"]} в {diagonal["group"]}""",
        """## Область применимости

Результат показывает изменение геометрии ковариационной матрицы по прошлым скорректированным ценам фиксированной версии разработки и ограниченного состава США. При отсутствии общих ключей пересчет на пересечении дает UNKNOWN. При одном общем выпуске доступна его дисперсия, средняя межвыпусковая ковариация неопределена. Если на общих ключах изменились ранее сохраненные значения, замена одной строки дает UNKNOWN. Возможность исполнения, итог держателя и доступность исходных версий в исторические моменты остаются UNKNOWN. Рыночный прогон имеет статус STOP, число проверенных лет работы счета равно нулю""",
    ]
    return "\n\n".join(text) + "\n"

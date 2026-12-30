"""Подстановка измеренных результатов в фрагмент рукописи."""


CONTROLS = ("IND", "SHIFT", "SORT")


def num(value, spec=".8f"):
    return format(value, spec).replace(".", ",") if value is not None else "UNKNOWN"


def score_table(groups):
    rows = [
        "| Группа | Спаривание | Известные пары | Сумма квадратов | MSE | Средний прогноз, п.п. | Средний факт, п.п. | Средняя ошибка, п.п. |",
        "|---|---|---:|---:|---:|---:|---:|---:|",
    ]
    for group, stats in groups.items():
        for mode, row in stats["modes"].items():
            rows.append(
                f'| {group} | {mode} | {row["known_pairs"]} | {num(row["sse"], ".8f")} | {num(row["mse"])} '
                f'| {num(100 * row["mean_pred"], ".3f")} | {num(100 * row["mean_actual"], ".3f")} '
                f'| {num(100 * row["mean_signed_error"], ".3f")} |'
            )
    return "\n".join(rows)


def attribution_table(groups):
    rows = [
        "| Группа | Контроль | Квадраты прогнозов | Перекрестный член | Разность SSE | Разность MSE | Дат с меньшей ошибкой SYNC |",
        "|---|---|---:|---:|---:|---:|---:|",
    ]
    for group, stats in groups.items():
        for control in CONTROLS:
            row = stats["controls"][control]
            rows.append(
                f'| {group} | {control} | {num(row["forecast_square_sse"], ".6f")} | {num(row["cross_sse"], ".6f")} '
                f'| {num(row["delta_sse"], ".6f")} | {num(row["delta_mse"])} | {row["dated_signs"].get("NEGATIVE", 0)} |'
            )
    return "\n".join(rows)


def largest_table(groups):
    rows = [
        "| Группа | Контроль | Дата исхода и позиции пары | Вклад пары | Доля пары, % | Дата наибольшего вклада | Вклад даты | Доля даты, % |",
        "|---|---|---|---:|---:|---|---:|---:|",
    ]
    for group, stats in groups.items():
        for control in CONTROLS:
            largest = stats["controls"][control]["largest"]
            pair, day = largest["pair"][0], largest["date"][0]
            rows.append(
                f'| {group} | {control} | {pair["outcome_end"]}, {pair["i"]} и {pair["j"]} '
                f'| {num(pair["delta_sse"], ".6f")} | {num(100 * pair["unit_abs_share"], ".3f")} '
                f'| {day["outcome_end"]} | {num(day["delta_sse"], ".6f")} '
                f'| {num(100 * day["unit_abs_share"], ".3f")} |'
            )
    return "\n".join(rows)


def stability_table(groups):
    rows = [
        "| Группа | Исключение | Отрицательных разностей | Положительных | Минимум и исключенный период | Максимум и исключенный период |",
        "|---|---|---:|---:|---|---|",
    ]
    for group, stats in groups.items():
        for level, label in (("date", "одна дата"), ("outcome_year", "один год")):
            test = stats["stability"][level]
            lo, hi = test["minimum"], test["maximum"]
            rows.append(
                f'| {group} | {label} | {test["sign_counts"].get("NEGATIVE", 0)} '
                f'| {test["sign_counts"].get("POSITIVE", 0)} | {num(lo["remaining_delta_mse"])} при {lo["omitted"]} '
                f'| {num(hi["remaining_delta_mse"])} при {hi["omitted"]} |'
            )
    return "\n".join(rows)


def reversals_table(rows):
    table = [
        "| Исключенный год исхода | Оставшиеся известные пары | Разность SSE на остатке | Разность MSE на остатке |",
        "|---|---:|---:|---:|",
    ]
    for row in rows:
        table.append(
            f'| {row["omitted"]} | {row["remaining_known_pairs"]} | {num(row["remaining_delta_sse"])} '
            f'| {num(row["remaining_delta_mse"])} |'
        )
    return "\n".join(table)


def section(data):
    groups = data["groups"]
    first, last = groups["FIRST"], groups["LAST"]
    known_first, known_last = first["modes"]["SYNC"]["known_pairs"], last["modes"]["SYNC"]["known_pairs"]
    possible = data["signal_count"] * 120
    unknown = sum(data["unknown_sources"].values())
    observed = data["states"]["KNOWN"]
    base = data["example"]
    x, y = base["values"]
    p, q = (base["forecasts"][mode] for mode in ("SYNC", "IND"))
    largest_pair = first["controls"]["IND"]["largest"]["pair"][0]
    reversals = first["stability"]["outcome_year"]["changes"]
    paragraphs = [
        "# Качество прогноза разброса между двумя выпусками",
        f"""Проверка использует {data["signal_count"]} сигналов США с {data["first_signal"]} по {data["last_signal"]} и месячные ценовые исходы с {data["first_outcome"]} по {data["last_outcome"]}. Для каждой даты в FIRST и LAST заранее закреплены по 16 выпусков, 120 неупорядоченных пар и прогнозы из 60 предшествующих изменений цен. Для {observed} из {observed + unknown} различных ключей «сигнал, выпуск» известен исход, для остальных {unknown} сохраняется UNKNOWN. Из {possible} возможных паро-дат в каждой группе наблюдаются {known_first} ({num(100 * known_first / possible, ".2f")}%) в FIRST и {known_last} ({num(100 * known_last / possible, ".2f")}%) в LAST. Пропуски затронули соответственно {first["affected_dates"]} и {last["affected_dates"]} дат""",
        r"""SYNC совмещает прошлые изменения каждого выпуска по общим месяцам, SHIFT циклически сдвигает отдельные столбцы, SORT совмещает одинаковые порядковые номера в отсортированных рядах. IND усредняет модуль разности по всем $60^2$ сочетаниям прошлых наблюдений. Во всех вариантах прогноз $p$ - средний модуль попарной разности в историческом спаривании. Фактический разброс равен $a=|x_i-x_j|$, где $x_i,x_j$ - изменения скорректированной цены за следующий месяц в долях

Средняя квадратичная ошибка $MSE=\sum(p-a)^2/N$, где $N$ - число паро-дат с двумя известными исходами. Знаковая ошибка $\sum(p-a)/N$ положительна при завышении прогноза разброса. Для четырех способов используются те же пары. Даты с пропусками имеют вес согласно числу известных пар. Квадраты ошибок приведены в квадратах доли, средние прогнозы, факты и знаковые ошибки переведены в процентные пункты""",
        score_table(groups),
        f"""На общей известной части SYNC дал наименьшую среднюю квадратичную ошибку в обеих группах. Относительно IND ошибка снизилась на {num(100 * -first["controls"]["IND"]["delta_mse"] / first["modes"]["IND"]["mse"], ".2f")}% в FIRST и на {num(100 * -last["controls"]["IND"]["delta_mse"] / last["modes"]["IND"]["mse"], ".2f")}% в LAST. SYNC и SORT в среднем занижали разброс, SHIFT и IND его завышали. У SORT среднее занижение превысило 4,8 п.п. в обеих группах

На первой дате {base["signal"]} у пары позиций 0 и 1 в FIRST исходы составили {num(100 * x, ".4f")}% и {num(100 * y, ".4f")}% к {base["outcome_end"]}. Фактический модуль разности равен {num(100 * abs(x - y), ".4f")} п.п., прогнозы SYNC и IND равны {num(100 * p, ".4f")} и {num(100 * q, ".4f")} п.п. Разность квадратов ошибок SYNC минус IND для этой пары равна {num((p - abs(x - y)) ** 2 - (q - abs(x - y)) ** 2)}""",
        r"""## Вклад пары и даты

При прогнозе $p$ по SYNC и $q$ по контролю изменение потери равно

$$
(p-a)^2-(q-a)^2=(p^2-q^2)-2a(p-q)
$$

Первый член зависит от уровней двух прогнозов, второй связывает их разность с фактическим разбросом. По каждой группе оба члена суммируются по известным парам. Деление суммы на то же $N$ дает разность MSE. Положительный итог означает меньшую ошибку контроля""",
        attribution_table(groups),
        """Для пары доля абсолютного вклада равна модулю ее разности потерь, деленному на сумму модулей по всем известным парам группы и контроля. Для даты сначала суммируются знаковые разности известных пар за эту дату, затем модуль делится на сумму модулей таких итогов по датам""",
        largest_table(groups),
        f"""В FIRST против IND самая крупная пара {largest_pair["key_i"]} и {largest_pair["key_j"]} дала разность {num(largest_pair["delta_sse"], ".6f")} при фактическом разбросе {num(100 * largest_pair["actual"], ".2f")} п.п. Прогнозы SYNC и IND для нее составили {num(100 * largest_pair["pred_sync"], ".2f")} и {num(100 * largest_pair["pred_other"], ".2f")} п.п. Положительный вклад возник за счет перекрестного члена {num(largest_pair["cross_sse"], ".6f")}, который превысил по модулю отрицательный вклад квадратов прогнозов {num(largest_pair["forecast_square_sse"], ".6f")}""",
        """## Устойчивость сравнения с IND

При исключении по очереди каждой даты или каждого календарного года исхода повторно рассчитано то же отношение суммы к числу известных пар на остатке. Год определяется концом интервала исхода, поэтому у декабрьского сигнала исход относится к следующему календарному году""",
        stability_table(groups),
        f"""Исключение отдельной даты сохранило преимущество SYNC в обеих группах. В FIRST разность SYNC минус IND стала положительной в {len(reversals)} годовых проверках, приведенных в таблице. В LAST знак сохраняется во всех проверках. Годовые исключения показывают чувствительность вывода к составу периода, основная оценка относится ко всем известным парам""",
        reversals_table(reversals),
        r"""## Граница интерпретации

Одинаковый сдвиг двух изменений на $c$ сохраняет разброс, поскольку $|(x_i+c)-(x_j+c)|=|x_i-x_j|$. Например, сценарий с падениями на 8% и 3% дает точный прогноз разброса 5 п.п. для фактических подъемов на 2% и 7%. В таком случае ошибка разброса равна нулю при противоположных направлениях обоих выпусков

Результат характеризует статистическое качество закрепленных спариваний на узкой американской выборке разработки и известных ценовых прокси. Повторяющиеся выпуски и перекрывающиеся окна связывают наблюдения. Оценка на полном наборе пар остается UNKNOWN из-за пропущенных исходов. Годовой риск, доход счета и доступность исходных версий в реальном времени остаются UNKNOWN. Рыночный прогон имеет статус STOP""",
    ]
    return "\n\n".join(paragraphs) + "\n"

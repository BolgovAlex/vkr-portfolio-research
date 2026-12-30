"""Короткий раздел ВКР по ширине доступного состава."""


GROUPS = ("all", "p60", "q60", "p72", "q72")


def integer(n):
    return f"{n:,}".replace(",", " ")


def percent(ratio):
    return f"{float(100 * ratio):.2f}".replace(".", ",") + "%"


def minima_table(windows):
    lines = [
        "| Окно | all | p60 | q60 | p72 | q72 |",
        "|---|---:|---:|---:|---:|---:|",
    ]
    for years in (25, 35, 40, 50):
        cells = [f"{2022 - years}-2021"]
        for group in GROUPS:
            row = windows[years, group]
            months = ", ".join(row["minimum_months"])
            cells.append(f'{integer(row["minimum"])} ({months})')
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def venue_table(losses):
    lines = [
        "| Площадка | Из all в p60, потеря / база | Доля | Из p60 в p72, потеря / база | Доля |",
        "|---|---:|---:|---:|---:|",
    ]
    for venue in ("1", "2", "3", "ALL"):
        cells = [venue if venue != "ALL" else "Все"]
        for base, kept in (("all", "p60"), ("p60", "p72")):
            row = losses[25, venue, base, kept]
            cells.extend((f'{integer(row["lost_pairs"])} / {integer(row["base_pairs"])}', percent(row["loss_share"])))
        lines.append("| " + " | ".join(cells) + " |")
    return "\n".join(lines)


def section(data):
    windows = {(r["years"], r["group"]): r for r in data["windows"]}
    losses = {(r["years"], r["venue"], r["base"], r["kept"]): r for r in data["venue_losses"]}
    thresholds = {(r["years"], r["group"], r["threshold"]): r for r in data["thresholds"]}
    case = data["first_main_window"]
    first = case["counts"]["ALL"]
    strict60, strict72 = windows[50, "p60"], windows[50, "p72"]
    common = thresholds[50, "common", 500]
    loss60, add72 = losses[50, "ALL", "all", "p60"], losses[50, "ALL", "p60", "p72"]
    lost_quotes = losses[25, "ALL", "q60", "p60"]["lost_pairs"]
    relaxed60 = losses[25, "ALL", "all", "q60"]["lost_pairs"]
    dates = " и ".join(strict72["minimum_signals"])
    return "\n\n".join([
        "# Отбор до сигнала и ширина рынка США",
        """На сигнале общий набор all включает обыкновенные акции на площадках 1, 2 и 3 с 253 положительными закрытиями подряд. Членство в индексе не требуется. Для p60 и p72 каждый дневной переход в течение 60 или 72 полных месяцев до сигнала требует численного RET и положительных цен на обеих границах. Для q60 и q72 в этой предыстории также допустимы котировочные оценки. Текущий критерий 253 положительных закрытий одинаков для всех наборов. Отбор использует только признаки, относящиеся к сигналу и предыдущим датам""",
        """## Минимумы и непрерывность

Таблица показывает минимальное число выпусков и месяц управления, следующий за сигнальным закрытием. Минимумы взяты по датам с доступным календарем""",
        minima_table(windows),
        f"""На всех датах с доступной предысторией ширина каждой группы превышает пороги 8, 16 и 500 выпусков. В окнах 25, 35 и 40 лет p72 доступен на всех сигналах. В 50-летнем окне для p60 и q60 доступны {strict60["available"]} месяцев с {strict60["first"]}, для p72 и q72 - {strict72["available"]} с {strict72["first"]}. Первая календарная нехватка для этих критериев относится к январю 1972. Первые {strict60["unknown_months"]} месяцев имеют статус UNKNOWN для 60 месяцев истории, первые {strict72["unknown_months"]} - для 72. У all доступны все 600 месяцев. Общая непрерывная серия, когда все пять критериев проходят порог 500, составляет {common["continuous_full_years"]} полных года с {common["first_full_year"]} по {common["last_full_year"]}. Наименьший запас у p72 составляет {strict72["minimum"] - 500} выпусков на сигналах {dates}

Например, на сигнале {case["signal"]} ширина all равна {integer(first["all"])}, ширина p60 равна {integer(first["p60"])}, ширина p72 - {integer(first["p72"])}. Расширенный q60 дает {integer(first["q60"])} выпусков. Все пять счетчиков относятся к одному сигналу, состав от месяца к месяцу меняется""",
        """## Потери истории по площадкам

Единица расчета - пара выпуска и сигнала. В каждом сопоставлении знаменатель равен числу пар исходного критерия на датах, доступных обоим критериям. Числитель - разность численностей на этих же датах. В окне 1997-2021 все 300 месяцев доступны для обоих переходов""",
        venue_table(losses),
        f"""Из {integer(losses[25, "ALL", "all", "p60"]["lost_pairs"])} исключенных пар при переходе из all в p60 на площадку 3 приходится {integer(losses[25, "3", "all", "p60"]["lost_pairs"])}. Наибольшая доля исключений в рамках одной площадки приходится на площадку 2. Требование 60 месяцев при допустимых котировочных оценках исключает {integer(relaxed60)} пар. Еще {integer(lost_quotes)} исключает требование положительных цен на том же интервале

Для запрошенных 50 лет первые 60 месяцев содержат {integer(loss60["calendar_base_pairs"])} пар по all с неизвестным результатом критерия p60. На 540 сравнимых датах p60 исключает {integer(loss60["lost_pairs"])} из {integer(loss60["base_pairs"])} пар. Далее p72 исключает {integer(add72["lost_pairs"])} из {integer(add72["base_pairs"])} пар p60 на 528 общих датах. На 12 месяцев с календарно недоступным p72 приходятся еще {integer(add72["calendar_base_pairs"])} пары p60. Эти пары сохранены отдельно от исключений по наблюдаемой истории""",
        """## Область вывода

Ширина отбора до сигнала подтверждена по опубликованной версии данных разработки. Время публикации исходной версии, готовность входов задачи Марковица и возможность покупок остаются UNKNOWN. Рыночный прогон имеет статус STOP, число пройденных лет счета равно нулю""",
    ]) + "\n"

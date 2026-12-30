"""Раздел по опубликованной проекции, все числа из ведомостей"""


def date_label(day):
    return ".".join(reversed(day.split("-")))


def render(data, peaks, number):
    def count(n):
        return f"{n:,}".replace(",", " ")

    def usd(value):
        if value is None:
            return "UNKNOWN"
        integer, _, decimals = str(number(abs(value))).partition(".")
        sign = "-" if value < 0 else ""
        return sign + count(int(integer)) + "," + decimals.ljust(2, "0")

    def row(*values):
        lines.append("| " + " | ".join(map(str, values)) + " |")

    def amounts(*values):
        return [usd(v) for v in values]

    days = {(d["date"], d["model"]): d for d in data["daily"] if d["previous"]}
    parts = {(d["date"], d["model"], d["issue"]): d for d in data["positions"]}
    lines = [
        "## Откуда берется дневное изменение капитала",
        "",
        "На сохраненных решениях США сравним две политики Келли, H с историческим прогнозом "
        "и B с бустингом, а также календарного Марковица M. Каждый год начинается с отдельного "
        "счета в 100 000 USD. Сравниваем изменения капитала за одну сессию в долларах, "
        "поэтому различие размеров портфелей к ее началу тоже влияет на результат",
        "",
        "### Переоценка и движение денег",
        "",
        "Для выпуска i обозначим через V его стоимость на закрытии, через N - номинал "
        "сделки по цене исполнения, положительный при покупке и отрицательный при продаже. "
        "Вклад выпуска до расходов равен ΔVᵢ − Nᵢ. Его вес в конце дня равен Vᵢ / NAV "
        "при известном ненулевом капитале. При полном выходе вес больше не нужен, "
        "а вклад за последний день сохраняется",
        "",
        "Обозначим через D сумму кассы, выручки в расчетах и дивидендных требований. "
        "Записанная комиссия F положительна. На долю прочих движений приходится "
        "O = ΔD + ΣNᵢ + F. Складывая изменения акций и денег, получаем",
        "",
        "**ΔNAV = Σ(ΔVᵢ − Nᵢ) − F + O**",
        "",
        "Обмен денег на акции сокращается в этом равенстве. Перенос требования в кассу при "
        "той же сумме тоже не меняет капитал. Остаток проверки равен разности левой "
        "и правой частей, он не включается в O",
        "",
        "### Покупка на первом закрытии",
        "",
        "Все суммы в таблицах приведены в USD. В дни первых покупок 2019 и 2021 годов у всех трех счетов "
        "цена каждой покупки совпала с ее отметкой на закрытии. Прочие движения равны нулю",
        "",
    ]
    row("Дата", "Счет", "Покупки", "Изменение стоимости акций", "ΔD", "Комиссия", "ΔNAV")
    row("---", "---", "---:", "---:", "---:", "---:", "---:")
    for date in ("2019-01-02", "2021-01-04"):
        for model in "HBM":
            d = days[date, model]
            row(date_label(date), model, *amounts(*(d[k] for k in (
                "buys", "stocks_change", "money_change", "costs", "gain"))))
    examples = []
    for day, issue in (("2019-01-02", "81"), ("2021-01-04", "95")):
        p = parts[day, "H", issue]
        unit = "акции" if issue == "81" else "акций"
        examples.append(f'{date_label(day)} в H купили {p["qty"]} {unit} выпуска {issue} по {usd(p["price"])} '
                        f'на сумму {usd(p["value"])}. Вклад после комиссии составил {usd(p["after_costs"])}')
    buy = parts["2019-01-02", "H", "81"]
    nav = days["2019-01-02", "H"]["nav"]
    lines.extend(["", ". ".join(examples), "",
                  f'Вес выпуска 81 сразу после покупки равен {usd(buy["value"])} / {usd(nav)}. '
                  "В знаменатель входит весь капитал с учетом комиссии, включая деньги вне акций", ""])

    d = max(days.values(), key=lambda t: t["turnover"])
    sold = max((x for x in data["positions"] if x["date"] == d["date"] and x["model"] == d["model"]
                and not x["closing_qty"]), key=lambda x: -x["signed_nominal"])
    lines.extend([
        "### Полный выход в день наибольшего оборота",
        "",
        f'{date_label(d["date"])} у {d["model"]} покупки на {usd(d["buys"])} и продажи на '
        f'{usd(d["sales"])} дали оборот {usd(d["turnover"])}. Чистый номинал покупок составил '
        f'{usd(d["signed_nominal"])}. Переоценка {usd(d["repricing"])} и комиссия {usd(d["costs"])} '
        f'при нулевом O дали изменение капитала {usd(d["gain"])}',
        "",
        f'Выпуск {sold["issue"]} полностью продан. На предшествующем закрытии '
        f'{sold["prior_qty"]} акции стоили {usd(sold["prior_value"])}. '
        f'При продаже по {usd(sold["price"])} выручка до комиссии составила '
        f'{usd(-sold["signed_nominal"])}. Вклад равен {usd(sold["repricing"])}, '
        f'после комиссии {usd(sold["costs"])} остается {usd(sold["after_costs"])}. '
        "Исключение закрытого выпуска из расчета скрыло бы этот убыток",
        "",
        "### В какие дни сильнее всего разошлись B и H",
        "",
        "Для каждого старта выбрана сессия с максимальным модулем разности ΔNAV у B и H. "
        "В те же даты приведен M. Во всех трех случаях оборот и комиссия каждой книги нулевые. "
        "Последние два столбца показывают разность самих капиталов до и после сессии",
        "",
    ])
    row("Дата", "ΔNAV B", "ΔNAV H", "ΔNAV M", "Разница за день B − H", "Отрыв до", "Отрыв после")
    row("---", "---:", "---:", "---:", "---:", "---:", "---:")
    for peak in peaks:
        date = peak["date"]
        end = peak["from_start"]
        row(date_label(date), *amounts(*(days[date, m]["gain"] for m in "BHM"),
                                       peak["gain"], end - peak["gain"], end))
    lines.extend(["", "Три крупнейших по модулю вклада в разницу B − H показаны отдельно. "
                  "Остальные выпуски включают и позиции, которые были только у M", ""])
    row("Дата", "Источник", "B", "H", "M", "B − H")
    row("---", "---", "---:", "---:", "---:", "---:")
    for peak in peaks:
        date = peak["date"]
        rows = [r for r in data["peak_issues"] if r["date"] == date]
        label = date_label(date)
        for r in rows[:3]:
            row(label, r["issue"], *amounts(*(r["repricing_" + m] for m in "BHM"), r["B_H"]))
        rest = [sum(r["repricing_" + m] for r in rows[3:]) for m in "BHM"]
        row(label, "Прочие выпуски", *amounts(*rest, rest[0] - rest[1]))
        row(label, "Движение O", *amounts(*(days[date, m]["other"] for m in "BHM"), peak["other"]))
    first = peaks[0]
    leading = next(r for r in data["peak_issues"] if r["date"] == first["date"])
    line = parts[first["date"], "B", leading["issue"]]
    lines.extend(["", f'{date_label(first["date"])} отставание B сократилось на {usd(first["gain"])}. '
                  f'Наибольший вклад внес выпуск {leading["issue"]}, который был только у B. '
                  f'Рост цены с {usd(line["prior_mark"])} до {usd(line["mark"])} на {line["closing_qty"]} акциях '
                  f'добавил {usd(leading["B_H"])} к разнице. По итогам дня B все еще уступал H '
                  f'{usd(-first["from_start"])}'])
    top = max(peaks, key=lambda p: abs(p["gain"]))
    head = next(r for r in data["peak_issues"] if r["date"] == top["date"])
    issue = head["issue"]
    h = parts[top["date"], "H", issue]
    final = peaks[-1]
    date = final["date"]
    rights = [days[date, m]["rights"] - days[final["previous"], m]["rights"] for m in "HM"]
    lines.extend([
        "",
        f'Самое большое расхождение пришлось на {date_label(top["date"])}. '
        f'Цена выпуска {issue} выросла с {usd(h["prior_mark"])} до {usd(h["mark"])}. '
        f'У H было {head["shares_H"]} акций, у M {head["shares_M"]}, у B выпуск отсутствовал. '
        f'Отсюда {usd(head["B_H"])} в разнице B − H по одному выпуску. Несмотря на дневное '
        f'отставание, B сохранил преимущество в капитале {usd(top["from_start"])}',
        "",
        f'{date_label(date)} порядок B и H поменялся. Разница переоценок {usd(final["repricing"])} '
        f'уже превышала по модулю отрыв B на прошлом закрытии в {usd(final["from_start"] - final["gain"])}. '
        f'В тот же день требования у H выросли на {usd(rights[0])}, у M на {usd(rights[1])}, '
        'у B не изменились. Касса и выручка в расчетах остались прежними. '
        'Вторично прибавлять требования при зачислении нельзя. По этим агрегатам '
        'нельзя установить, какой выпуск породил требование',
        "",
        "### Сверка с началом каждого опыта",
        "",
    ])
    row("Старт", "Счет", "Оборот", "Переоценка", "Комиссия", "Прочие движения", "Прирост NAV")
    row("---", "---", "---:", "---:", "---:", "---:", "---:")
    for b in data["books"]:
        row(b["year"], b["model"], *amounts(*(b[k] for k in (
            "turnover", "repricing", "costs", "other", "gain"))))
    pair = {b["model"]: b for b in data["books"] if b["year"] == top["year"]}

    def gap(field):
        return usd(pair["B"][field] - pair["H"][field])

    lines.extend([
        "",
        f'В опыте {top["year"]} года B получил на {gap("repricing")} больше от переоценки, '
        f'но оборот B превысил оборот H на {gap("turnover")}. При комиссии 3 базисных пункта '
        f'это стоило дополнительно {gap("costs")}. Разница прочих движений составила '
        f'{gap("other")}, итоговый отрыв B от H равен {gap("gain")}. Это разложение '
        "уже состоявшегося модельного результата, без вывода о выгоде замены прогноза",
        "",
        f'В девяти книгах {count(len(data["daily"]))} закрытий. '
        f'Число проверенных переходов между ними равно {count(sum(b["transitions"] for b in data["books"]))}. '
        "Стоимость позиций по отметкам и три денежные компоненты сошлись с контрольным "
        "NAV без округления, дневной остаток равен нулю. Вклад каждого выпуска можно проверить "
        "по его количеству, номиналу и двум соседним оценкам",
        "",
        "Это условная реконструкция на данных разработки R70. Количества в примере получены "
        "суммированием сохраненных модельных исполнений без изменения единицы. Расчет предполагает "
        "совместимость единиц R70 и R116. Совпадение сумм не удостоверяет индивидуальные "
        "остатки, фактическое исполнение или доступность денег у брокера. "
        "Три раздельных старта не дают непрерывной истории и оценки годового риска",
        "",
    ])
    return "\n".join(lines)

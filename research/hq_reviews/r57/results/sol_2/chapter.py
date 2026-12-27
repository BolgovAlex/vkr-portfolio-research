from decimal import Decimal
from fractions import Fraction


from ledger import BOOKS, MICRO, PAIRS, START_NAV, require


NAMES = {
    "H": "Исторический Келли",
    "B": "Келли с бустингом",
    "M": "Календарный Марковиц",
}
PAIR_NAMES = {
    "B-H": "Келли с бустингом - исторический Келли",
    "H-M": "Исторический Келли - Марковиц",
    "B-M": "Келли с бустингом - Марковиц",
}


def number(value, places=2, signed=False):
    ratio = Fraction(value)
    sign = "+" if signed else ""
    return f"{Decimal(ratio.numerator) / Decimal(ratio.denominator):{sign},.{places}f}".replace(",", " ").replace(".", ",")


def cash(value, signed=False):
    return number(Fraction(value, MICRO), signed=signed)


def chapter_data(tables):
    accounts = {(row["model"], row["fee_bp"], row["mode"], row["period"]): row
                for row in tables["accounts.csv"]}
    price = {(row["pair"], row["fee_bp"], row["mode"], row["period"]): row
             for row in tables["attribution.csv"] if row["method"] == "BOUNDARY_CHAIN"}
    time = {(row["pair"], row["fee_bp"], row["mode"], row["period"]): row for row in tables["time_bridge.csv"]}
    signs = {(row["pair"], row["fee_bp"], row["mode"], row["period"]): row for row in tables["sign_summary.csv"]}
    return accounts, price, time, signs


def render_section(tables):
    accounts, pairs, time, signs = chapter_data(tables)
    base = {book: accounts[book, 10, "MARK", "WHOLE"] for book in BOOKS}
    month = signs["B-M", 10, "MARK", "JAN"]
    feb_hm = signs["H-M", 10, "MARK", "FEB"]
    end = pairs["B-M", 10, "MARK", "WHOLE"]
    jan_log = time["B-M", 10, "MARK", "JAN"]
    feb_log = time["B-M", 10, "MARK", "FEB"]
    exit_gap = pairs["B-M", 10, "EXIT", "WHOLE"]["end_gap_micro"]
    fee3_gap = pairs["B-M", 3, "MARK", "WHOLE"]["end_gap_micro"]
    release = next(r["released_sales_micro"] for r in tables["transitions.csv"]
                   if (r["model"], r["fee_bp"], r["date"]) == ("B", 10, "2020-02-06"))
    require(month["price_micro"] > 0 and month["income_micro"] < 0 and month["charge_micro"] < 0
            and month["price_micro"] + month["income_micro"] < 0
            and month["price_micro"] + month["charge_micro"] > 0
            and signs["B-M", 10, "MARK", "WHOLE"]["smallest_sets"] == "PRICE"
            and feb_hm["end_smallest_sets"] == "PRICE", "Данные не совпали с примером смены знака в главе")
    table = [
        "| Стратегия | Переоценка, USD | Начисленные права, USD | Расходы, USD | Стоимость на 28.02, USD |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    table.extend(
        f"| {NAMES[b]} | {cash(base[b]['price_micro'], True)} | {cash(base[b]['income_micro'], True)} "
        f"| {cash(base[b]['charge_micro'])} | {cash(base[b]['end_micro'])} |"
        for b in BOOKS
    )
    lines = [
        "## Почему Келли с бустингом потерял меньше Марковица",
        "",
        f"На участке разработки США с 31.12.2019 по 28.02.2020 Келли с бустингом потерял на "
        f"{cash(end['end_gap_micro'])} USD меньше календарного Марковица при тарифе 10 б.п. за сторону. "
        f"Начальный капитал каждой книги составлял 100 000 USD. Сравнение охватывает два решения и "
        f"40 переходов между закрытиями на сохраненных количествах. Основную часть разрыва объясняет "
        f"переоценка удерживаемых акций",
        "",
        *table,
        "",
        f"Относительно Марковица изменение цен добавило Келли с бустингом {cash(end['price_micro'])} USD. "
        f"Меньшая сумма новых дивидендных прав уменьшила разрыв на {cash(-end['income_micro'])} USD, "
        f"большие расходы на сделки уменьшили его еще на {cash(-end['charge_micro'])} USD. "
        f"Покупка меняет деньги на акции, а зачисление выручки меняет требование к расчету на деньги. "
        f"Например, 06.02 в модельном счете Келли с бустингом {cash(release)} USD перешли из выручки к расчету "
        f"в кассу с равным уменьшением требования. Дивидендный доход возникает при "
        f"начислении права, включая еще открытые требования",
        "",
        "![Цены удерживаемых акций образовали преимущество, а права и расходы его уменьшили](figure.svg)",
        "",
        "*Денежные вклады и месячные разности логарифмического роста при тарифе 10 б.п. за сторону*",
        "",
        f"В январе ценовой вклад в той же паре составлял {cash(month['price_micro'], True)} USD, "
        f"а вклад прав составлял {cash(month['income_micro'], True)} USD. Их сумма меняла знак на "
        f"{cash(month['price_micro'] + month['income_micro'], True)} USD. Добавление только расходов "
        f"к ценам оставляло {cash(month['price_micro'] + month['charge_micro'], True)} USD. "
        f"Фактическая январская разность составила {cash(month['actual_end_gap_micro'], True)} USD. "
        f"К концу февраля одной ценовой части уже достаточно для положительного знака накопленной разности. "
        f"В паре исторического Келли и Марковица февральские расходы сами по себе давали отрицательную "
        f"разность за месяц, однако для разворота положительной январской разности требовалась ценовая часть",
        "",
        f"В логарифмических базисных пунктах за месяц январская разность бустингового Келли и Марковица "
        f"составила {number(jan_log['actual_month_log_gap_bp'], 2, True)}, февральская "
        f"{number(feb_log['actual_month_log_gap_bp'], 2, True)}. Февраль отсчитывается от собственной "
        f"стоимости каждого счета на 31.01. Среднее за два месяца равно {number(end['mean_bp'])} б.п. "
        f"Перенос январских вкладов в новой шкале меняет февральскую часть среднего на "
        f"{number(feb_log['prior_reweight_mean_bp'], 3, True)} б.п. "
        f"При 3 б.п. денежный разрыв был {cash(fee3_gap)} USD. Учет условных расходов полного выхода по "
        f"тем же отметкам при 10 б.п. увеличивает разницу до {cash(exit_gap)} USD",
        "",
        f"Из-за одинакового старта разность конечного капитала равна разности итоговых прибылей за весь срок. "
        f"Келли с бустингом завершил его с потерей {cash(START_NAV - base['B']['end_micro'])} USD, а "
        f"Марковиц с потерей {cash(START_NAV - base['M']['end_micro'])} USD. Преимущество здесь означает "
        f"меньшую потерю. Разложение относится к конкретным составам на двух решениях. Оно оставляет "
        f"открытыми вопросы причинного вклада бустинга, устойчивости за пределами периода и фактической исполнимости полного выхода",
        "",
    ]
    text = "\n".join(lines)
    require(300 <= len(text.split()) <= 550, "Фрагмент главы вне диапазона 300-550 слов")
    return text


def render_defense(tables):
    accounts, pairs, time, signs = chapter_data(tables)
    base = pairs["B-M", 10, "MARK", "WHOLE"]
    end = pairs["B-M", 10, "EXIT", "WHOLE"]
    january = signs["B-M", 10, "MARK", "JAN"]
    hm = signs["H-M", 10, "MARK", "FEB"]
    feb = time["B-M", 10, "MARK", "FEB"]
    b = accounts["B", 10, "MARK", "WHOLE"]
    m = accounts["M", 10, "MARK", "WHOLE"]
    return "\n".join([
        "## Тезис для выступления",
        "",
        f"На двух решениях Келли с бустингом потерял {cash(START_NAV - b['end_micro'])} USD, Марковиц "
        f"{cash(START_NAV - m['end_micro'])} USD. Разница {cash(base['end_gap_micro'])} USD складывается "
        f"из {cash(base['price_micro'], True)} USD переоценки, {cash(base['income_micro'], True)} USD прав "
        f"и {cash(base['charge_micro'], True)} USD расходов. Это разложение результата сохраненных составов",
        "",
        "### Могла ли более удачная динамика цен дать худший итог месяца?",
        "",
        f"Да. В январе относительно Марковица цены дали {cash(january['price_micro'], True)} USD, "
        f"а права {cash(january['income_micro'], True)} USD. После расходов разница составила "
        f"{cash(january['actual_end_gap_micro'], True)} USD. Февральский логарифмический разрыв "
        f"{number(feb['actual_month_log_gap_bp'], 2, True)} б.п. считается от двух собственных январских "
        f"оценок. У исторического Келли и Марковица январский запас {cash(hm['actual_start_gap_micro'], True)} USD "
        f"перешел в {cash(hm['actual_end_gap_micro'], True)} USD к февралю, и для разворота нужна ценовая часть",
        "",
        "### Сохраняется ли преимущество при полной продаже остатка?",
        "",
        f"Условная оценка по тем же отметкам при 10 б.п. дает {cash(end['end_gap_micro'])} USD "
        f"разницы стоимости и {number(end['mean_bp'])} логарифмического б.п. за месяц вместо "
        f"{number(base['mean_bp'])} по отметкам. Исполнимость полного объема и доступность выручки "
        f"остаются открытыми. Причинный вклад прогноза требует отдельного сравнения",
        "",
    ])

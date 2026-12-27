from decimal import Decimal
from html import escape

from attribution import top_preserved


MONTHS = {"01": "Январь", "02": "Февраль", "03": "Март", "04": "Апрель"}
LABELS = {
    "initial": "Перенос", "target": "Цели", "cash_cut": "Касса",
    "rejection": "Отказы", "fee_effect": "Комиссия", "coupled": "Перенос + цели",
}


def signed(value, places=2):
    if value is None:
        return "UNKNOWN"
    if not value:
        return format(0, f".{places}f").replace(".", ",")
    return format(value, f"+.{places}f").replace("-", "−").replace(".", ",")


def money(value):
    return format(value, ",.2f").replace(",", " ").replace(".", ",")


def grouped(row):
    parts = row["parts"]
    return parts["initial"] + parts["target"]


def chapter(numbers, assets):
    end = numbers["monthly"][-1]["end"]
    full = {row["pair"]: row for row in numbers["cumulative"] if row["end"] == end}
    monthly = [r for r in numbers["monthly"] if r["pair"] == "B-M"]
    pair = full["B-M"]
    a = pair["parts"]
    jan, feb, mar, apr = monthly
    omissions = {(r["pair"], r["omitted_end"]): r for r in numbers["omission"]}
    peak = top_preserved(numbers["combined_assets"], "B-M")
    peak_month = top_preserved(numbers["by_asset"], "B-M")
    peak_key = peak_month["security_id"]
    trades = {x["model"]: x for x in assets if x["signal"] == peak_month["signal"] and x["security_id"] == peak_key}
    start_p = trades["B"]["execution_cents"]
    end_p = trades["B"]["end_cents"]
    qty_b, qty_m = trades["B"]["fill"], trades["M"]["fill"]
    gross_difference = Decimal(qty_b - qty_m) * Decimal(end_p - start_p) / 100
    stock_share = 100 * peak["net"] / pair["net"]
    retained_share = 100 * a["old_actual"].value / pair["net"]
    h_flip = omissions["H-M", mar["end"]]["remaining_bp"]
    direct_cut = feb["net"] - feb["parts"]["cash_cut"].value
    march_without_refusals = mar["net"] - mar["parts"]["rejection"].value
    old_rate = a["initial"].terms[0][1] * 1_000_000
    new_rate = a["target"].terms[0][1] * 1_000_000
    lines = [
        "## Откуда взялся разрыв между Келли с бустингом и Марковицем",
        "",
        "Три сравниваемых портфеля начали 31 декабря 2019 года со 100 000 USD и нулевых позиций. Общий участок заканчивается 30 апреля 2020 года. B использовал критерий Келли и прогноз бустинга, H - критерий Келли и исторический прогноз, M - критерий Марковица и исторический прогноз. После первого решения каждый пакет рассчитывался по своему счету. В четырех завершенных интервалах условная цена сделки равна следующему закрытию, комиссия составляет 3 б.п. от номинала исполненной сделки",
        "",
        "Для старой акции в базовом разложении учитываются движение от сигнала до конца месяца и права, возникшие за этот срок. Для изменения количества отсчет идет от цены исполнения, а право в день исполнения относится к входящим позициям. Одно и то же изменение стоимости акции раскладывает переход от цели к поданной заявке и затем к исполнению. Продажа имеет отрицательное количество. Переход начисленного права в кассу оставляет NAV прежним. В каждой книге долларовые вклады делятся на собственный NAV начала месяца. Затем для пары применяется общий коэффициент, равный секущей логарифма по двум множителям роста и умноженный на 10 000. При равных множителях коэффициент равен 10 000, деленным на общий множитель. Поэтому месячные вклады точно складываются в разность логарифмического роста",
        "",
        "| Месяц | Перенос | Цели | Перенос и цели вместе | Касса | Отказы | Комиссия | B−M |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in [*monthly, pair]:
        p = row["parts"]
        label = "Итого" if row is pair else MONTHS[row["end"][5:7]]
        first = "н.д." if p["initial"].terms else signed(p["initial"].value)
        second = "н.д." if p["target"].terms else signed(p["target"].value)
        joint = signed(grouped(row).value) if p["initial"].terms or p["target"].terms else ""
        fields = [label, first, second, joint, *(signed(p[k].value) for k in ("cash_cut", "rejection", "fee_effect")),
                  signed(row["net"])]
        lines.append("| " + " | ".join(fields) + " |")
    lines += [
        "",
        "*Вклады выражены в базисных пунктах логарифмического роста. В марте и в итоге одна общая ячейка заменяет две неизвестные. Округление до двух знаков выполняется после расчета*",
        "",
        f"Январь дал {signed(jan['net'])} б.п. на первой общей базе. В феврале B потерял меньше M. Из {signed(feb['net'])} б.п. февральской разницы {signed(feb['parts']['cash_cut'].value)} б.п. пришлись на размер фактически поданных покупок относительно целей. Если арифметически вычесть этот член, остается {signed(direct_cut)} б.п. В марте лимитные отказы добавили {signed(mar['parts']['rejection'].value)} б.п., смягчив разность с {signed(march_without_refusals)} до {signed(mar['net'])} б.п. при фиксированных исходных счетах. В апреле главным вкладом стали новые цели, {signed(apr['parts']['target'].value)} б.п. Апрель дал {signed(apr['net'])} б.п. всего разрыва",
        "",
        f"В базовом разложении раздельные вклады переноса и целей неизвестны из-за ставки по CUSIP.233331107 от 13 марта. На сигнале у B было 29 акций выпуска, у H и M по 17. Все они проданы 2 марта. Если обозначить ставку на акцию в USD через d, то в накопленном сравнении B−M перенос меняется на {signed(old_rate, 6)} × d б.п., а цели на {signed(new_rate, 6)} × d б.п. Они сокращаются, потому что на дату права фактический остаток каждой книги равен нулю. Поэтому совместный вклад этих членов, {signed(grouped(pair).value)} б.п., и полная разница {signed(pair['net'])} б.п. известны",
        "",
        f"Ближайшая альтернатива - относить ценовое движение и права к старым акциям по фактическому сроку владения. Для проданной части вклад обрывается на закрытии сделки, для сохраненной продолжается до конца месяца. Тогда старые позиции объясняют {signed(a['old_actual'].value)} б.п., или {signed(retained_share).lstrip('+')}% накопленной разницы B−M. Фактические покупки дают {signed(a['new_actual'].value)} б.п., комиссии {signed(a['fee_effect'].value)} б.п. В марте вклад старых позиций по этому правилу равен {signed(mar['parts']['old_actual'].value)} б.п., а стоимостной результат остается прежним. Для этого объяснения ставка права после полной продажи больше не нужна. Раскладка по целям, кассе и отказам сохраняет смысл для отдельного вопроса об исполнении",
        "",
        f"Наибольший по модулю вклад одного выпуска за четыре месяца внес {peak['security_id']}, {signed(peak['net'])} б.п. или {signed(stock_share).lstrip('+')}% общего разрыва B−M. В апреле B купил {qty_b} акций, M купил {qty_m} по {money(Decimal(start_p) / 100)} USD, а месяц закрылся по {money(Decimal(end_p) / 100)} USD. Разница в покупках в {qty_b - qty_m} шт. увеличила ценовой разрыв на {money(gross_difference)} USD до учета комиссии. В логарифмическом вкладе каждой книги учитывается ее собственный начальный капитал",
        "",
        f"За весь показанный участок B−H составил {signed(full['B-H']['net'])} б.п., H−M {signed(full['H-M']['net'])} б.п. Удаление одного готового месячного слагаемого оставляет положительный знак у B−M и B−H во всех четырех вариантах. Если убрать апрельский вклад, у B−M остается {signed(omissions['B-M', apr['end']]['remaining_bp'])} б.п. Если убрать мартовский вклад, знак H−M меняется на положительный, {signed(h_flip)} б.п. Счета и последующие решения в этой диагностике сохранены",
        "",
        "![Вклады в разность логарифмического роста B и M](figure.svg)",
        "",
        "Результат относится к одному условно исполненному пути на данных разработки по США и 83 общим торговым переходам. Открытый вопрос - сохраняется ли механизм после четвертого сигнала на независимом завершенном пути. Разложение само по себе не устанавливает причинного вклада прогноза, торговой ликвидности или годового риска",
        "",
    ]
    return "\n".join(lines)


def figure(monthly):
    data = [row for row in monthly if row["pair"] == "B-M"]
    width, height = 1140, 674
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" role="img" aria-labelledby="title description">',
        '<title id="title">Объяснение разницы логарифмического роста B и M</title>',
        '<desc id="description">Четыре панели с подписанными вкладами. Положительные бары направлены вправо, отрицательные влево. В марте отдельно известна только сумма переноса и целей.</desc>',
        '<rect width="1140" height="674" fill="#ffffff"/>',
        '<g font-family="Arial, DejaVu Sans, sans-serif" fill="#1e293b">',
        '<text x="34" y="46" font-size="29" font-weight="700">Келли с бустингом минус Марковиц</text>',
        '<text x="35" y="80" font-size="17">С января по апрель 2020, США, вклад в логарифмический рост, б.п.</text>',
    ]
    ceiling, floor = Decimal(500), Decimal(-200)
    graph_w = Decimal(315)
    for i, row in enumerate(data):
        x, y = 34 + (i % 2) * 552, 104 + (i // 2) * 251
        axis_left = x + 135
        zero = axis_left + float(-floor * graph_w / (ceiling - floor))
        svg.append(f'<rect x="{x}" y="{y}" width="520" height="234" rx="8" fill="#f7f9fb" stroke="#dedfe5"/>')
        svg.append(f'<text x="{x + 13}" y="{y + 28}" font-size="19" font-weight="700">{MONTHS[row["end"][5:7]]}</text>')
        svg.append(f'<text x="{x + 506}" y="{y + 28}" text-anchor="end" font-size="16" font-weight="700">итог {signed(row["net"])}</text>')
        entries = [(p, row["parts"][p].value) for p in ("initial", "target", "cash_cut", "rejection", "fee_effect")]
        if row["parts"]["initial"].terms:
            entries = [("coupled", grouped(row).value), *entries[2:]]
        for tick in (-200, 0, 200, 400):
            position = axis_left + float((tick - floor) * graph_w / (ceiling - floor))
            tone = "#526175" if tick == 0 else "#d7dce4"
            svg.append(f'<path d="M {position:.2f} {y + 47} v 147" stroke="{tone}" stroke-width="1"/>')
            svg.append(f'<text x="{position:.2f}" y="{y + 215}" text-anchor="middle" font-size="12">{signed(tick, 0).lstrip("+")}</text>')
        for j, (code, value) in enumerate(entries):
            row_y = y + 63 + 28 * j
            svg.append(f'<text x="{x + 13}" y="{row_y + 5}" font-size="14">{escape(LABELS[code])}</text>')
            svg.append(f'<text x="{x + 506}" y="{row_y + 5}" text-anchor="end" font-size="14">{signed(value)}</text>')
            if value:
                w = float(abs(value) * graph_w / (ceiling - floor))
                left = zero if value > 0 else zero - w
                color = "#07716b" if value > 0 else "#a9452c"
                if w < 1:
                    svg.append(f'<line x1="{left:.3f}" y1="{row_y - 6}" x2="{left:.3f}" y2="{row_y + 6}" stroke="{color}" stroke-width="1"/>')
                else:
                    svg.append(f'<rect x="{left:.3f}" y="{row_y - 8}" width="{w:.3f}" height="16" fill="{color}"/>')
    svg += [
        '<text x="35" y="622" font-size="16">Данные разработки США, сохраненные счета и условная цена следующего закрытия</text>',
        '<text x="35" y="649" font-size="15">Мартовский перенос и цели показаны вместе. Неизвестная ставка сокращается в их сумме</text>',
        '</g></svg>',
        '',
    ]
    return "\n".join(svg)

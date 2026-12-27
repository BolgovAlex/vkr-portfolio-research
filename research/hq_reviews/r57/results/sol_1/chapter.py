"""Воспроизводимые текст и рисунок раздела о масштабе и составе"""

from decimal import Decimal, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from math import ceil
from xml.etree import ElementTree as ET


MICRO = 1_000_000
COLORS = ("#594597", "#176d67")


def scaled(value, factor):
    exact = Fraction(value) * factor
    with localcontext(prec=50, rounding=ROUND_HALF_EVEN):
        return (Decimal(exact.numerator) / Decimal(exact.denominator)).quantize(Decimal("0.01"))


def money(value, signed=False):
    amount = scaled(value, Fraction(1, MICRO))
    return format(amount, "+,.2f" if signed and amount else ",.2f").replace(",", " ").replace(".", ",")


def percent(value):
    return format(scaled(value, 100), ".2f").replace(".", ",") + "%"


def element(parent, tag, body=None, **fields):
    child = ET.SubElement(parent, tag, {key.replace("_", "-"): str(value) for key, value in fields.items()})
    child.text = body
    return child


def label(parent, x, y, body, size, **attributes):
    return element(parent, "text", body, x=x, y=y, font_size=size, **attributes)


def figure(mix):
    bands = ((mix["FIRST"]["scale_micro"], mix["FIRST"]["mix_micro"]),
             (mix["SECOND"]["scale_micro"], mix["SECOND"]["mix_micro"]))
    cap = max(200, 200 * ceil(max(float(value / MICRO) for row in bands for value in row) / 200))
    width, height, left, right, top, bottom = 1200, 440, 220, 1100, 165, 363
    root = ET.Element("svg", {
        "xmlns": "http://www.w3.org/2000/svg", "width": str(width), "height": str(height),
        "viewBox": f"0 0 {width} {height}", "role": "img", "aria-labelledby": "title desc",
        "font-family": "Arial, DejaVu Sans, sans-serif",
    })
    element(root, "title", "Откуда взялась разница в ценовом результате", id="title")
    element(root, "desc", "Эффекты масштаба вложений и состава акций по двум удержаниям, разница Келли с бустингом и Марковица",
            id="desc")
    element(root, "rect", x=0, y=0, width=width, height=height, fill="#ffffff")
    label(root, 24, 42, "Откуда взялась разница в ценовом результате", 30, fill="#172533", font_weight=700)
    label(root, 24, 74, "Келли с бустингом минус календарный Марковиц  |  США, 02.01-28.02.2020", 18, fill="#3b5261")
    for anchor, name, color in zip((24, 300), ("Масштаб вложений", "Состав акций"), COLORS, strict=True):
        element(root, "rect", x=anchor, y=111, width=20, height=15, rx=2, fill=color)
        label(root, anchor + 30, 125, name, 18, fill="#253b4a")
    for tick in range(0, cap + 1, 200):
        x = round(left + tick * (right - left) / cap, 2)
        element(root, "line", x1=x, x2=x, y1=top, y2=bottom, stroke="#8ca0af" if not tick else "#d7e2ea")
        label(root, x, bottom + 23, f"{tick:,}".replace(",", " "), 16, text_anchor="middle", fill="#405565")
    for i, (period, row) in enumerate(zip(("02.01-03.02", "03.02-28.02"), bands, strict=True)):
        middle = top + 50 + 95 * i
        label(root, 35, middle + 2, period, 19, fill="#203748", font_weight=700)
        for offset, raw, color in zip((-17, 15), row, COLORS, strict=True):
            length = round(float(raw / MICRO) * (right - left) / cap, 2)
            y = middle + offset
            element(root, "rect", x=left, y=y - 9, width=length, height=18, rx=2, fill=color)
            label(root, left + length + 8, y + 6, money(raw, signed=True), 17, fill=color)
    label(root, left, bottom + 54, "Вклад в разницу ценового результата, USD", 17, fill="#405565")
    ET.indent(root, space="  ")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True) + b"\n"


def render(tables, sample):
    mix = {row["period"]: row for row in tables["mix.csv"] if (row["fee_bp"], row["pair"]) == (10, "B-M")}
    cases = {row["scenario"]: row for row in tables["sequence_cases.csv"]
             if (row["fee_bp"], row["pair"]) == (10, "B-M")}
    bounds = next(row for row in tables["sequence_ranges.csv"] if (row["fee_bp"], row["pair"]) == (10, "B-M"))
    early, late = mix["FIRST"], mix["SECOND"]
    first_order, rearranged = cases["SCALE_FIRST/SCALE_FIRST"], cases["SCALE_FIRST/MIX_FIRST"]
    sub = {row["window"]: row["price_gap_micro"] for row in tables["matched_totals.csv"]
           if (row["fee_bp"], row["pair"], row["period"]) == (10, "B-M", "FIRST") and row["window"] != "FIRST"}
    examples = {(row["period"], row["symbol"]): row for row in tables["mix_issues.csv"]
                if (row["fee_bp"], row["pair"]) == (10, "B-M")}
    size_second = abs(late["left_invested_micro"] - late["right_invested_micro"])
    residual = sample[10] - bounds["price_micro"]
    section = f"""## В первом удержании преобладал состав акций, во втором - меньший объем вложений

Келли с бустингом потерял на {money(sample[10])} USD меньше календарного Марковица на двухмесячном участке разработки США с одинаковым начальным капиталом и тарифом 10 б.п. за сторону. Ценовой вклад составил {money(bounds["price_micro"])} USD. Суммарный вклад начисленных прав и расходов составил {money(residual, signed=True)} USD

Ценовой результат каждого портфеля равен стоимости акций в начале удержания, умноженной на доходность этой акционной части. Чтобы разделить размер вложений и выбор бумаг симметрично, разность вложенных сумм умножаем на среднюю доходность двух акционных частей, а разность доходностей - на средний вложенный капитал. Обе составляющие выражены в долларах и в сумме дают наблюдаемую разность ценового результата

| Интервал удержания | Разность ценового результата, USD | Масштаб, USD | Состав, USD |
|---|---:|---:|---:|
| 02.01-03.02.2020 | {money(early["price_micro"], True)} | {money(early["scale_micro"], True)} | {money(early["mix_micro"], True)} |
| 03.02-28.02.2020 | {money(late["price_micro"], True)} | {money(late["scale_micro"], True)} | {money(late["mix_micro"], True)} |
| Вместе | {money(bounds["price_micro"], True)} | {money(bounds["midpoint_scale_micro"], True)} | {money(bounds["midpoint_mix_micro"], True)} |

![Эффекты масштаба вложений и состава акций в разнице Келли с бустингом и календарного Марковица за два удержания, USD](figure.svg)

К 31.01 ценовая разница составляла {money(sub["THROUGH_31_01"])} USD. Следующий переход, еще на прежних количествах и перед вторым исполнением, прибавил {money(sub["LAST_TRANSITION"])} USD. В первом удержании преимущество состава сложилось из встречных вкладов. Акции AEP, которые были только у Келли с бустингом, добавили {money(examples["FIRST", "AEP"]["mix_micro"], True)} USD. SYY и EVRG были только у Марковица. Падение SYY дало {money(examples["FIRST", "SYY"]["mix_micro"], True)} USD к разнице, рост EVRG дал {money(examples["FIRST", "EVRG"]["mix_micro"], True)} USD. Вклад бумаги измеряется относительно средней доходности двух акционных частей

Во втором удержании акции обеих книг подешевели. Доходность акционной части Келли с бустингом составила {percent(late["left_equity_return"])}, календарного Марковица {percent(late["right_equity_return"])}. При этом у Келли с бустингом в акции было вложено на {money(size_second)} USD меньше. На падающем участке это объясняет {money(late["scale_micro"])} USD разницы, а состав добавляет еще {money(late["mix_micro"])} USD. Выпуск FE, который держал Марковиц, подешевел на {percent(abs(examples["SECOND", "FE"]["asset_return"]))}, дав {money(examples["SECOND", "FE"]["mix_micro"], True)} USD вклада состава в разницу

За два интервала вывод о ведущей причине зависит от порядка подстановки. Если в каждом интервале сначала менять масштаб, ему соответствует {money(first_order["scale_micro"])} USD, составу {money(first_order["mix_micro"])} USD. Если во втором интервале начать с состава, вклады составят {money(rearranged["scale_micro"])} и {money(rearranged["mix_micro"])} USD. Сумма останется {money(bounds["price_micro"])} USD

В сравнении этих книг важно разделять первый выигрыш от состава и второй выигрыш от меньшего объема вложений в акции. Симметричное разложение за весь срок показывает близкие вклады. Оно объясняет результат сохраненных портфелей на этом участке, а эффект самого прогноза при неизменном правиле выбора весов требует отдельного сопоставления
"""
    defense = f"""# Тезис для выступления

На участке разработки США с одинаковым начальным капиталом Келли с бустингом потерял на {money(sample[10])} USD меньше календарного Марковица при 10 б.п. Ценовая часть разницы составила {money(bounds["price_micro"])} USD. В первом удержании ведущим был состав акций, во втором - меньшая сумма вложений в падающие акции

## Почему второй интервал дал преимущество при падении обеих акционных частей?

Келли с бустингом держал в акциях {money(late["left_invested_micro"])} USD, Марковиц {money(late["right_invested_micro"])} USD. Меньший масштаб дал {money(late["scale_micro"])} USD разницы, состав добавил {money(late["mix_micro"])} USD. Вместе это {money(late["price_micro"])} USD по ценам акций

## Есть ли одна главная причина за весь срок?

При замене масштаба первым в обоих интервалах получаем {money(first_order["scale_micro"])} USD масштаба и {money(first_order["mix_micro"])} USD состава. Если во втором интервале сначала менять состав, получаем {money(rearranged["scale_micro"])} и {money(rearranged["mix_micro"])} USD. В обоих случаях итог {money(bounds["price_micro"])} USD. Разложение описывает сохраненные решения и позволяет сравнить причины внутри каждого интервала
"""
    return section, defense, figure(mix)

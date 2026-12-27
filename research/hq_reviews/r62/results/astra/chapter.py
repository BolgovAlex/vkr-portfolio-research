"""Рисунок и текст для рукописи по двум разным горизонтам"""
from fractions import Fraction as Q
from xml.sax.saxutils import escape

from adapter import BP, need


def fmt(value, digits=2, sign=True):
    return format(Q(value), ("+" if sign else "") + f".{digits}f").replace(".", ",")


def figure(lines, total, quarter):
    ink, muted, green, orange = "#122e45", "#3d586b", "#006e6a", "#a44217"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="752" '
           'viewBox="0 0 1180 752" role="img" aria-labelledby="title desc">',
           '<title id="title">Вклад апреля и влияние весов на первых двух интервалах</title>',
           '<desc id="desc">В апреле наибольшая экономия потери пришлась на исходы между '
           'верхними прогнозами. На более ранних входах выбор весов меняет размер разрыва</desc>',
           '<rect width="1180" height="752" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, text, size=18, color=ink, bold=False, align="start"):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{align}" font-size="{size}" '
                   f'font-weight="{700 if bold else 400}" fill="{color}">{escape(text)}</text>')

    def line(x1, y1, x2, y2, color="#ccdbe2"):
        svg.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{color}"/>')

    def bar(y, value, zero, scale):
        tone = green if value < 0 else orange
        edge = zero + value * scale
        need(669 <= edge <= 1045, "axis", "OUT_OF_RANGE")
        svg.append(f'<rect x="{min(Q(zero), edge):.2f}" y="{y - 15}" width="{abs(value) * scale:.2f}" '
                   f'height="17" rx="1" fill="{tone}"/>')
        label(1142, y, fmt(value), 19, tone, True, "end")

    label(30, 42, "Как апрель изменил среднюю потерю за 11 интервалов", 30, bold=True)
    label(30, 76, "Бустинг минус история, б.п. потери. Каждый вклад рассчитан на 174 известных парах и трех уровнях", 19, muted)
    for x, name in [(326, "Случаев"), (482, "Расстояние"), (632, "Асимметрия"), (1142, "Вклад")]:
        label(x, 118, name, 17, muted, True, "end")
    label(30, 118, "Уровень и исход", 17, muted, True)
    line(30, 130, 1145, 130)
    for i, (name, r) in enumerate(lines):
        y = 160 + 39 * i
        label(30, y, name)
        label(326, y, str(r["n"]), align="end")
        label(482, y, fmt(r["symmetric_bp"]), align="end")
        label(632, y, fmt(r["asymmetry_bp"]), align="end")
        bar(y, r["contribution_bp"], 949, 32)
    line(949, 135, 949, 333, "#5c7080")
    line(30, 339, 1145, 339)
    label(30, 371, "Апрель, все уровни", 19, bold=True)
    for x, key in [(482, "symmetric_bp"), (632, "asymmetry_bp")]:
        label(x, 371, fmt(sum(r[key] for _, r in lines)), 19, bold=True, align="end")
    label(1142, 371, fmt(total), 20, green, True, "end")
    svg.append('<rect x="0" y="397" width="1180" height="355" fill="#f3f7fa"/>')
    label(30, 437, "Как меняется оценка при смене весов до апреля", 27, bold=True)
    label(30, 468, "Два полных интервала с 2 января по 2 марта 2020 года. На каждой строке веса обеих моделей одинаковы", 18, muted)
    label(30, 509, "Веса", 17, muted, True)
    for x, name in [(326, "Охват"), (482, "Январь"), (632, "Февраль"), (1142, "Среднее")]:
        label(x, 509, name, 17, muted, True, "end")
    line(30, 521, 1145, 521)
    summary = quarter["summary"]
    for i, (model, name) in enumerate([("EQUAL", "Равные"), ("H", "Келли, история"),
                                        ("B", "Келли, бустинг"), ("M", "Марковиц")]):
        y = 554 + 38 * i
        covered = Q(1) if i == 0 else Q(summary["coverage"][model]["covered"])
        label(30, y, name)
        label(326, y, fmt(covered * 100, 2, False) + "%", align="end")
        values = [r["delta_bp"] for r in quarter["rows"]["effects"] if r["basis"] == model]
        for x, value in zip([482, 632], values, strict=True):
            label(x, y, fmt(value), align="end")
        bar(y, Q(summary["effects"][model]["delta_bp"]), 694, 31)
    line(694, 528, 694, 680, "#5c7080")
    line(30, 692, 1145, 692)
    label(30, 724, "Отрицательные значения означают меньшую потерю бустинга. Охват показывает среднюю долю капитала с известным исходом", 17, muted)
    return "\n".join(svg + ["</g>", "</svg>", ""])


def build(static, quarter):
    april = "2020-04-01"

    def segment(t, zone="all", month=april):
        return next(r for r in static["zones"] if (r["entry"], r["level"], r["zone"]) == (month, t, zone))

    lower, median, upper = [segment(t) for t in ("05", "50", "95")]
    above = segment("95", "above")
    between = segment("95", "between")
    low_all = segment("05", month="ALL")
    total = sum(r["contribution_bp"] for r in (lower, median, upper))
    lines = [("95%   Ниже обеих", segment("95", "below")), ("95%   Между ними", between),
             ("95%   Выше обеих", above), ("50%   Все исходы", median), ("5%     Все исходы", lower)]
    tail = [r for r in static["detail"] if r["entry"] == april and r["level"] == "95" and r["zone"] == "above"]
    need(len(tail) == 1 and upper["up"] == 16 and lower["down"] == 15
         and segment("05", "above")["n"] == 16, april, "FIGURE_INTERPRETATION")
    case = tail[0]
    overall = static["equal"][-1]
    result = quarter["summary"]
    effects = result["effects"]
    composition = result["composition"]["B-EQUAL"]
    contrast = result["composition"]["B-H"]
    assets = quarter["rows"]["assets"]
    jan = {m: {r["security_id"]: r for r in assets if r["model"] == m and r["entry"] == "2020-01-02"}
           for m in "HB"}
    sid = min(jan["H"], key=lambda k: Q(jan["B"][k]["lower_bp"]) - Q(jan["H"][k]["lower_bp"]))
    stock = jan["H"][sid]
    need(not jan["B"][sid]["shares"] and all(Q(v["inactive"]) == 0 for v in result["coverage"].values()),
         "quarter", "HOLDINGS_INTERPRETATION")
    table = []
    for model, name in [("EQUAL", "Равные"), ("H", "Келли с историей"), ("B", "Келли с бустингом"),
                        ("M", "Марковиц")]:
        e = effects[model]
        table.append(f'| {name} | {fmt(e["history_bp"], 2, False)} | {fmt(e["boosted_bp"], 2, False)} '
                     f'| {fmt(e["delta_bp"])} |')
    portion = above["contribution_bp"] * 100
    text = f"""### Почему оценка прогноза зависит от уровня квантили и состава портфеля

На данных разработки США средняя потеря бустинга на трех квантилях оказалась ниже исторической на {fmt(-overall["paired_delta_bp"], 2, False)} б.п. по {overall["known"]} известным парам «выпуск и сигнал». Значительную часть выигрыша дал рост акций с 1 апреля по 1 мая. В среднем за два интервала, которые полностью входят в первый квартал, знак противоположный. Там размер разрыва зависит от того, каким бумагам придан больший вес

**Где возникает разница**

Для доходности y и прогноза q уровня t потеря равна абсолютной ошибке с весом t при y ≥ q и с весом 1 − t при y < q. Пусть b и h обозначают прогнозы бустинга и истории. Тогда разность потерь равна (|y − b| − |y − h|)/2 + (0,5 − t)(b − h). На рисунке первое слагаемое названо расстоянием, второе отражает асимметрию штрафа. Один базисный пункт потери равен 0,0001 в долях доходности. В верхней части рисунка суммы разностей в каждой группе делятся на 3 × {overall["known"]}

![Потери по квантилям в апреле и веса на двух более ранних интервалах](figure.svg)

В апреле бустинг повысил прогноз 95%-й квантили у всех 16 выпусков. Только по одному из них доходность превысила обе верхние границы. У выпуска {case["security_id"]} она составила {fmt(Q(case["y_exact"]) * 100, 2, False)}% при прогнозах {fmt(case["q_history"] * 100, 2, False)}% у истории и {fmt(case["q_boosted"] * 100, 2, False)}% у бустинга. При превышении обеих границ повышение прогноза уменьшает потерю на 0,95 величины сдвига. Вклад этой строки в общее среднее составил {fmt(above["contribution_bp"])} б.п. Это {fmt(portion / upper["contribution_bp"], 1, False)}% чистого апрельского эффекта на верхней квантиле и {fmt(portion / total, 1, False)}% на трех уровнях вместе

Больше дали {between["n"]} исходов между верхними прогнозами ({fmt(between["contribution_bp"])} б.п.). Хотя суммарная абсолютная ошибка бустинга в этой группе выросла, он реже занижал верхнюю границу. На уровне 95% занижение на один процентный пункт стоит 95 б.п. потери, а такое же завышение стоит 5 б.п. На уровне 95% за апрель вклад расстояния составил {fmt(upper["symmetric_bp"])} б.п., асимметрии {fmt(upper["asymmetry_bp"])} б.п.

На уровне 5% все 16 апрельских исходов оказались выше обеих границ. Бустинг снизил прогноз нижней квантили для {lower["down"]} бумаг и повысил для одной. Итоговый вклад составил {fmt(lower["contribution_bp"])} б.п. По всем 11 интервалам на этом уровне вклад расстояния был {fmt(low_all["symmetric_bp"])} б.п., а асимметрии {fmt(low_all["asymmetry_bp"])} б.п. В сумме это ухудшение на {fmt(low_all["contribution_bp"], 2, False)} б.п. общего среднего

Для двух неизвестных доходностей разрешим любые значения от −100% и выше. Исход по выпуску один для обеих моделей и трех уровней. Между шестью прогнозами разность линейна, на крайних участках постоянна. Проверка узлов и хвостов дает на 176 парах среднее от {fmt(overall["lower_bp"])} до {fmt(overall["upper_bp"])} б.п. Декабрьский вход без следующего закрытия в границы не включен

**Что меняют веса на первых двух интервалах**

Для входов 2 января и 3 февраля 2020 года обе модели оценены на одних и тех же акциях до 3 февраля и 2 марта соответственно. Доходность включает изменение цены и начисленные дивиденды на одну акцию относительно входной цены. Вес равен стоимости позиции после исполнения на закрытии входа, деленной на весь капитал книги. Оба интервала имеют одинаковый вес. Вне охвата остались свободные деньги, требования и выручка до расчета. Остатков неактивных бумаг на обоих входах нет. В таблице приведены взвешенные потери в базисных пунктах

| Веса | История | Бустинг | Бустинг минус история |
|---|---:|---:|---:|
{chr(10).join(table)}

При переходе от равных весов к весам Келли с бустингом разность сократилась на {fmt(-Q(composition["total_lower_bp"]), 2, False)} б.п. Если распределить фактическую долю активных акций поровну между 16 выпусками каждого месяца, разрыв уменьшится на {fmt(-Q(composition["scale_lower_bp"]), 2, False)} б.п. Переход от такого распределения к фактическому составу сокращает разрыв еще на {fmt(-Q(composition["selection_lower_bp"]), 2, False)} б.п. В сравнении двух книг Келли изменение за счет доли акций составило {fmt(contrast["scale_lower_bp"])} б.п., за счет состава {fmt(contrast["selection_lower_bp"])} б.п.

Например, 2 января в книге Келли с историей выпуск {sid} занимал {fmt(Q(stock["weight"]) * 100, 2, False)}% капитала и добавил {fmt(stock["lower_bp"], 2, False)} б.п. к январской разности потерь. В книге Келли с бустингом этой бумаги не было. Выбор весов уже зависит от доступного при решении прогноза. Поэтому близость потерь на выбранных бустингом бумагах характеризует отбор. Она не доказывает преимущество по доходности после затрат. Апрельские исходы лежат за пределами квартала и не объясняют его финансовый результат
"""
    return text, figure(lines, total, quarter)

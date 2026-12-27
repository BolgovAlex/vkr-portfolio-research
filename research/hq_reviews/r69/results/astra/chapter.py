"""Раздел главы и иллюстрация на основе опубликованных строк"""

from fractions import Fraction as Q


def fmt(x, digits=2):
    return format(Q(x), f",.{digits}f").replace(",", " ").replace(".", ",")


def usd(micro, digits=6):
    return fmt(Q(int(micro), 10**6), digits)


def select(tables, name, **criteria):
    matches = [r for r in tables[name] if all(r[k] == v for k, v in criteria.items())]
    if len(matches) != 1:
        raise ValueError(f"{name} {criteria}")
    return matches[0]


def figure(tables):
    ink, good, below, pale = "#172b40", "#007676", "#b44018", "#e0e6ea"
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="752" viewBox="0 0 1180 752">',
           '<title>Разность B минус M после исключения ведущих положительных вкладов</title>',
           '<desc>Из годовых 350,15 базисного пункта поочередно исключаются два выпуска или '
           'независимо от этого шесть дат. Оба остатка отрицательны</desc>',
           '<rect width="1180" height="752" fill="white"/>',
           '<g font-family="DejaVu Sans, Arial, sans-serif">']

    def label(x, y, text, size=19, anchor="start", bold=400, color=ink):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-weight="{bold}" '
                   f'font-size="{size}" fill="{color}">{text}</text>')

    def line(x1, y1, x2, y2, color=pale, width=1):
        svg.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                   f'stroke="{color}" stroke-width="{width}"/>')

    def pos(v):
        return format(475 + Q(v) * Q(3, 2), ".3f")

    label(38, 48, "Сколько вкладов меняют знак годовой разности B минус M", 30, bold=700)
    label(38, 88, "В каждом разделе отсчет начинается заново. Вклады исключены по убыванию, все значения в б.п.", 19)
    for axis, name, top, caption in (("security_id", "securities", 146, "По выпускам, CUSIP"),
                                      ("date", "dates", 380, "По датам закрытия")):
        record = select(tables, "concentration", pair="B-M", axis=axis)
        remainder = Q(record["total_bp"])
        points: list[tuple[str, Q | None, Q]] = [("Все вклады", None, remainder)]
        for i, key in enumerate(record["keys"].split(), 1):
            value = Q(select(tables, name, pair="B-M", **{axis: key})["log_gap_bp"])
            remainder -= value
            points.append((str(i) + ".   " + key.removeprefix("CUSIP."), value, remainder))
        label(38, top, caption, 20, bold=700)
        label(336, top, "Вклад", 18, "end", 700)
        label(1134, top, "Остаток", 18, "end", 700)
        for t in (-50, 0, 100, 200, 300, 350):
            x = pos(t)
            label(x, top, t, 16, "middle")
            line(x, top + 16, x, top + 42 * len(points) + 10, ink if t == 0 else pale)
        for i, (key, value, rem) in enumerate(points):
            y = top + 40 + 42 * i
            color = ink if i == 0 else (good if rem > 0 else below)
            line(pos(0), y, pos(rem), y, color, 18)
            label(38, y + 6, key, 19)
            if value is not None:
                label(336, y + 6, fmt(value), 19, "end")
            label(1134, y + 6, fmt(rem), 20, "end", 700, color)
    line(38, 695, 1140, 695)
    label(38, 728, "США, 31.12.2019 - 30.12.2020. Меняется только сумма вкладов. История обоих счетов сохранена", 18)
    return "\n".join(svg + ["</g>", "</svg>", ""])


def section(tables):
    def get(name, **kw):
        return select(tables, name, pair="B-M", **kw)

    day = "2020-08-03"
    transition = get("dates", date=day)
    rights = select(tables, "components", model="M", date=day, security_id="CUSIP.205887102")
    annual = get("periods", period="year")
    completed = get("periods", period="completed_sum")
    lead = get("concentration", axis="security_id")
    dates = get("concentration", axis="date")
    first, second = lead["keys"].split()
    april = get("by_period", security_id=first, period="month", i=4)
    march = get("by_period", security_id=second, period="month", i=3)
    crossover = select(tables, "securities", pair="B-H", security_id="CUSIP.704326107")

    def book(m):
        r = select(tables, "transitions", date=day, model=m)
        fields = ["start_micro", "price_micro", "earned_micro", "fee_micro", "end_micro"]
        return "| " + m + " | " + " | ".join([usd(r[f]) for f in fields] + [fmt(r["log_bp"], 4)]) + " |"

    def year(r):
        keys = ["price_bp", "earned_bp", "fee_bp", "log_gap_bp", "simple_gap_bp"]
        return "| " + r["pair"].replace("-", " − ") + " | " + " | ".join(fmt(r[f]) for f in keys) + " |"

    years = "\n".join(year(r) for r in tables["periods"] if r["period"] == "year")
    return f"""## Как отдельные позиции сформировали годовую разность роста

В условном сравнении на рынке США с 31 декабря 2019 года по 30 декабря 2020 года капитал Келли с бустингом (B) превысил капитал календарного Марковица (M) на {usd(annual["gap_micro"],2)} USD при одинаковом старте в 100 000 USD. Переоценка акций дала {usd(annual["price_micro"],2)} USD разности. У B было меньше начисленных прав на {usd(-annual["earned_micro"],3)} USD и больше расходов на {usd(-annual["fee_micro"])} USD

**Как перевести вклад в логарифмический рост**. Между двумя закрытиями стоимость счета меняется на сумму денежных слагаемых по выпускам. Для переоценки берем количество акций до торгов, для нового права - его сумму в день начисления, для комиссии - расход со знаком минус. Последующая выплата переносит уже учтенное право в кассу. Если начальная и конечная стоимости равны V₀ и V₁, то каждому слагаемому x присваиваем вклад в базисных пунктах

$$
a(x)=10^4 x
\\begin{{cases}}
\\dfrac{{\\ln(V_1/V_0)}}{{V_1-V_0}}, & V_1\\ne V_0, \\\\
1/V_0, & V_1=V_0
\\end{{cases}}
$$

Коэффициент одинаков внутри одного перехода одного счета. Сумма вкладов равна его логарифмическому приросту, а при взаимном погашении слагаемых сохраняются и выигрыш, и потеря. Для сравнения вычитаем вклады двух счетов по одной дате и одному выпуску, затем складываем по времени

**От закрытия 31 июля до закрытия 3 августа**. Первые пять числовых столбцов в USD, последний в б.п.

| Счет | На начало | Переоценка | Новые права | Комиссия | На конец | Рост |
|---|---:|---:|---:|---:|---:|---:|
{book("B")}
{book("M")}

Право M по выпуску 205887102 на {usd(rights["earned_micro"],3)} USD дало ему {fmt(rights["earned_bp"],4)} б.п. В разности B минус M переоценка дала {fmt(transition["price_bp"],4)} б.п., права {fmt(transition["earned_bp"],4)} б.п., комиссия {fmt(transition["fee_bp"],4)} б.п. Итог за переход составил {fmt(transition["log_gap_bp"],4)} б.п. при увеличении денежного отрыва на {usd(transition["gap_micro"])} USD

**Годовые вклады в базисных пунктах**. H обозначает Келли с историческим прогнозом. В последнем столбце каждое слагаемое делится на стоимость своего счета на начало перехода. Это сумма разностей простых дневных доходностей. Значения округлены после сложения

| Пара | Переоценка | Права | Комиссия | Логарифмическая разность | Простое приближение |
|---|---:|---:|---:|---:|---:|
{years}

В основной паре простое приближение занижает разность на {fmt(annual["log_minus_simple_bp"])} б.п. На уровне отдельных позиций может измениться даже знак. Для выпуска 704326107 в сравнении B с H приближение дает {fmt(crossover["simple_gap_bp"],3)} б.п., а логарифмический вклад составляет +{fmt(crossover["log_gap_bp"],3)} б.п. Весь год включает 252 перехода. Между первым и последним исполнениями за 11 полных периодов накоплено {fmt(completed["log_gap_bp"])} б.п. разности B и M. На начальном отрезке получено {fmt(get("periods",period="edge",i=1)["log_gap_bp"],4)} б.п., с 1 по 30 декабря еще {fmt(get("periods",period="edge",i=2)["log_gap_bp"])} б.п.

**Как сосредоточен результат**. На выпуск {first[6:]} приходится {fmt(100 * Q(lead["largest_abs_share"]))}% суммы абсолютных годовых вкладов выпусков. Только за апрель он дал +{fmt(april["log_gap_bp"])} б.п., за весь год +{fmt(lead["largest_abs_bp"])} б.п. У второго выпуска {second[6:]} за март накоплено +{fmt(march["log_gap_bp"])} б.п. Наибольший отрицательный вклад дал выпуск {lead["largest_negative"][6:]} ({fmt(lead["negative_bp"])} б.п.)

Два ведущих выпуска вместе дали {fmt(lead["removed_bp"])} б.п. Это единственная пара, после исключения которой разность перестает быть положительной. Без крупнейшего остается +{fmt(lead["previous_remainder_bp"])} б.п., без обоих {fmt(lead["remainder_bp"])} б.п. При группировке по датам даже пять наибольших положительных вкладов оставляют +{fmt(dates["previous_remainder_bp"])} б.п. Достаточно шести дат, причем таких наборов {fmt(dates["certified_sets"],0)}. На рисунке показаны шесть наибольших вкладов

![Остаток годовой разности при последовательном исключении вкладов](figure.svg)

Исключение меняет только сумму уже рассчитанных вкладов. По ней нельзя восстановить решения портфеля без этих бумаг. Разность B и H описывает две траектории со своими позициями, правами и комиссиями. Выделить причинный эффект прогноза по ней нельзя. Это один год разработки при комиссии 3 б.п. на сторону и трех условных событиях. У B превышен допуск по обороту относительно M. Положительная разность роста в этих условиях не устанавливает преимущества стратегии
"""

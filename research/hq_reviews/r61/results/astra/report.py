"""Воспроизводимые таблица, рисунок и фрагмент главы"""
from fractions import Fraction as Q
from xml.sax.saxutils import escape

from scores import BP, require


def ru(value, digits=2, signed=False):
    return format(value, ("+" if signed else "") + f".{digits}f").replace(".", ",")


def span(row):
    return "[" + ru(row["lower_bp"]) + " … " + ru(row["upper_bp"]) + "]"


def figure(months, removed, all_rows):
    ink, muted, green, orange = "#122e45", "#465d70", "#006e6a", "#a44217"
    names = "Январь Февраль Март Апрель Май Июнь Июль Август Сентябрь Октябрь Ноябрь".split()
    svg = ['<svg xmlns="http://www.w3.org/2000/svg" width="1180" height="752" '
           'viewBox="0 0 1180 752" role="img" aria-labelledby="title desc">',
           '<title id="title">Вклад месяца и разность потерь без него</title>',
           '<desc id="desc">Только исключение апреля меняет знак всего интервала разности '
           'потерь бустинга и истории с отрицательного на положительный</desc>',
           '<rect width="1180" height="752" fill="white"/>',
           '<g font-family="Arial, Helvetica, sans-serif">']

    def label(x, y, message, size=17, color=ink, bold=False, anchor="start"):
        svg.append(f'<text x="{x}" y="{y}" text-anchor="{anchor}" font-size="{size}" '
                   f'font-weight="{700 if bold else 400}" fill="{color}">{escape(message)}</text>')

    def line(x1, y1, x2, y2, color, width=1):
        svg.append(f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" '
                   f'stroke="{color}" stroke-width="{width}"/>')

    label(30, 43, "Только без апреля преимущество переходит к исторической модели", 29, bold=True)
    label(30, 79, "Потеря бустинга минус потеря истории, б.п.   /   США, месяц входа в 2020 году", 20, muted)
    label(30, 126, "Вклад в парное среднее", 21, bold=True)
    label(621, 126, "Разность без указанного месяца", 21, bold=True)
    label(30, 154, f'Сумма за месяц / {all_rows["paired"]} известных исхода', 17, muted)
    label(621, 154, "Границы на оставшихся 160 ключах", 17, muted)
    svg.append('<rect x="17" y="338" width="1146" height="39" rx="4" fill="#fff1df"/>')
    for origin, scale, ticks in [(377, 27, (-8, -6, -4, -2, 0, 2, 4)),
                                 (877, 22, (-10, -8, -6, -4, -2, 0, 2, 4))]:
        for tick in ticks:
            x = origin + tick * scale
            line(x, 201, x, 660, ("#7390a2" if tick == 0 else "#dfe7ed"),
                 2 if tick == 0 else 1)
            label(x, 191, str(tick), 16, muted, anchor="middle")
    line(595, 105, 595, 660, "#ccdae3")
    for i, (month, row) in enumerate(zip(names, months, strict=True)):
        after = removed[row["name"]]
        v = row["contribution_bp"]
        lo, hi = after["lower_bp"], after["upper_bp"]
        require(-9 <= v <= 4 and -11 <= lo <= hi <= 4 and after["calendar"] == 160,
                month, "FIGURE_SCALE")
        y = 232 + i * 42
        label(30, y + 6, month, 18, bold=i == 3)
        color = green if v < 0 else orange
        left = min(Q(377), 377 + v * 27)
        svg.append(f'<rect x="{left:.3f}" y="{y - 9}" width="{abs(v) * 27:.3f}" '
                   f'height="18" rx="1" fill="{color}"/>')
        label(568, y + 6, ru(v, signed=True), 18, color, True, "end")
        color = green if hi < 0 else orange if lo > 0 else ink
        low, high = (f"{877 + v * 22:.3f}" for v in (lo, hi))
        line(low, y, high, y, color, 5)
        for end in (low, high):
            line(end, y - 9, end, y + 9, color, 3)
        label(1143, y + 6, span(after), 17, color, i == 3, "end")
    line(30, 673, 1143, 673, "#ccdae3")
    label(30, 702, "Значения ниже нуля в пользу бустинга. Границы получены при всех допустимых доходностях на месте пропусков", 17)
    label(30, 731, f'Все месяцы вместе на {all_rows["calendar"]} ключах дают {span(all_rows)} б.п. '
          'Для входа в декабре нет даты выхода', 17, muted)
    return "\n".join(svg + ["</g>", "</svg>", ""])

def chapter(panel, keys, comparison, excluded, quantiles):
    overall = comparison[0]
    months = [r for r in comparison if r["group"] == "month" and r["calendar"]]
    removed = {r["removed"]: r for r in excluded if r["group"] == "month"}
    securities = [r for r in excluded if r["group"] == "security_id"]
    nearest = max(securities, key=lambda x: x["upper_bp"])
    top = sorted(months, key=lambda r: -abs(r["contribution_bp"]))[:3]
    april, march, january = [r["contribution_bp"] for r in top]
    without = removed["2020-04"]
    upper = next(r for r in quantiles if r["name"] == "2020-04" and r["level"] == "95")
    data = zip(panel, keys, strict=True)
    example, gain = min(((r, k) for r, k in data if r["month"] == "2020-04"),
                        key=lambda pair: pair[1]["delta"])
    missing = [k for k in keys if k["lower"] is not None and k["delta"] is None]
    require([r["name"] for r in top] == ["2020-04", "2020-03", "2020-01"]
            and [r["removed"] for r in excluded if r["upper_bp"] >= 0] == ["2020-04"]
            and overall["upper_bp"] < 0 < without["lower_bp"]
            and [k["month"] for k in missing] == ["2020-06", "2020-10"], "chapter", "INTERPRETATION")
    table = []
    for r in quantiles:
        if r["group"] == "all":
            table.append(f'| {int(r["level"])}% | {ru(r["history_bp"])} | {ru(r["boosted_bp"])} '
                         f'| {ru(r["delta_bp"], signed=True)} | {ru(100 * r["share_history"], 1)}% '
                         f'| {ru(100 * r["share_boosted"], 1)}% |')
    n = overall["paired"]
    wins = sum(r["month"] == "2020-04" and r["delta"] < 0 for r in keys)
    text = f"""### Точность прогноза по отдельным акциям США

На данных разработки за 2020 год бустинг снизил среднюю квантильную потерю с {ru(overall["history_bp"])} до {ru(overall["boosted_bp"])} б.п. на {n} известных парах. Вывод устойчив к двум неизвестным доходностям, но зависит от одного месяца. Если убрать апрель, меньшую потерю дает историческая модель

На каждую дату сигнала сопоставлены прогнозы двух моделей по одним и тем же 16 активным выпускам. Для каждой акции сравнили первые закрытия после двух соседних сигналов. К изменению цены прибавили дивиденды на акцию с датой возникновения права строго после входа и до выхода включительно, затем разделили сумму на цену входа. Состав задавался на сигнале и сохранялся до выхода независимо от следующего списка. Для 11 интервалов с 2 января по 1 декабря есть {overall["calendar"]} пар прогнозов по {len(securities)} выпускам. Для {overall["no_exit"]} декабрьских входов следующего закрытия по этому правилу в данных нет

При уровне t и прогнозе q потеря равна t × (y − q), если доходность y не ниже q, и (1 − t) × (q − y) в противном случае. У каждой пары «сигнал и выпуск» одинаковый вес, у каждого из трех уровней вес 1/3. Один базисный пункт потери равен 0,0001 в долях доходности. В двух последних столбцах показана доля известных исходов строго ниже соответствующего прогноза

| Уровень | История, б.п. | Бустинг, б.п. | Бустинг минус история, б.п. | Ниже, история | Ниже, бустинг |
|---:|---:|---:|---:|---:|---:|
{chr(10).join(table)}

У бустинга выигрыш на верхней квантиле перевесил ухудшение на нижней. Для медианы разница меньше половины базисного пункта. За апрель {upper["below_boosted"]} из 16 доходностей оказались ниже верхнего прогноза бустинга против {upper["below_history"]} у истории. На уровне 95% средняя апрельская потеря сократилась на {ru(-upper["delta_bp"])} б.п.

Наибольший апрельский вклад в пользу бустинга дал выпуск {example["security_id"]}. С 1 апреля по 1 мая цена поднялась с {ru(example["entry_usd"])} до {ru(example["exit_usd"])} USD, в реестре за интервал нет начисления. Доходность {ru(example["y"] * 100)}% превысила обе верхние квантили, но у бустинга прогноз составил {ru(100 * Q(example["boosted_market_q95"]))}% против {ru(100 * Q(example["history_q95"]))}% у истории. На превышение прогноза приходится вес 0,95. По трем уровням вместе потеря бустинга на этом выпуске была ниже на {ru(-gain["delta"] * BP)} б.п. За апрель бустинг выиграл только на {wins} из 16 выпусков, однако крупные отклонения определили знак среднего

![Вклад каждого месяца в парную потерю и границы после его исключения](figure.svg)

Апрель внес {ru(april)} б.п. при итоговой разности {ru(overall["delta_bp"])} б.п. Март ({ru(march, signed=True)} б.п.) и январь ({ru(january, signed=True)} б.п.) частично компенсировали этот эффект. Вклад учитывает вес месяца в полной выборке. При исключении месяца среднее рассчитывается заново на оставшихся наблюдениях

**Что могут изменить пропуски**

По одному дивиденду в июне и октябре не подтверждены сведения о сумме или платеже. Оба исхода оставлены неизвестными. Пусть по каждому из них возможна любая доходность от −100% и выше, общая для обеих моделей и трех уровней. Между соседними прогнозами разность потерь линейна, а ниже всех прогнозов и выше всех прогнозов наклоны моделей совпадают. Поэтому достаточно проверить шесть узлов и оба хвоста. Для июньской строки разность лежит в пределах {span_values(missing[0])} б.п., для октябрьской в пределах {span_values(missing[1])} б.п. При свободном выборе двух исходов минимумы достижимы одновременно, как и максимумы

После прибавления этих пределов к сумме известных разностей и деления на {overall["calendar"]} получаем {span(overall)} б.п. Без апреля на {without["paired"]} известных парах разность составляет {ru(without["delta_bp"], signed=True)} б.п., а на {without["calendar"]} ключах лежит в пределах {span(without)} б.п. Исключение любого одного выпуска сразу за все месяцы сохраняет преимущество бустинга. Ближе всего к нулю верхняя граница без {nearest["removed"]} ({ru(nearest["upper_bp"])} б.п.)

Границы описывают неопределенность двух меток при заданном реестре. Полнота реестра относительно рынка и время публикации прогнозов неизвестны. Одни выпуски наблюдаются повторно, у бумаг одного месяца общие рыночные движения. Число строк не дает числа независимых испытаний. Результат относится к трем квантилям на данных разработки. Он не устанавливает точность всего распределения, преимущество по капиталу после издержек или устойчивость на новом периоде
"""
    return text, figure(months, removed, overall)


def span_values(row):
    return span({"lower_bp": BP * row["lower"], "upper_bp": BP * row["upper"]})

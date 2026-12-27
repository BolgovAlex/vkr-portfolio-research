from decimal import Decimal
from math import ceil
from xml.sax.saxutils import escape

from adapter import MODELS


NAMES = {"H": "Келли, история", "B": "Келли, бустинг", "M": "Марковиц"}
COLORS = {"H": "#214c84", "B": "#087969", "M": "#a64830"}
DASH = {"H": "", "B": "8 4", "M": "2 4"}


def ru(value, digits=2):
    return f"{Decimal(value):.{digits}f}".replace(".", ",")


def label(when):
    return when[8:] + "." + when[5:7]


def chapter(result):
    rows = result["rows"]
    models = result["summary"]["models"]
    scales = {(r["model"], r["scale"]): r for r in rows["sampling"]}
    pairs = {(r["pair"], r["basis"]): r for r in rows["pairs"]}
    table = []
    for book in MODELS:
        study = models[book]
        points = [scales[book, scale]["max_drawdown_pct"] for scale in ("daily", "weekly", "monthly")]
        daily = scales[book, "daily"]
        metrics = [ru(study["growth_pct"]), *(ru(x) for x in points), str(daily["sessions_to_trough"]),
                   str(daily["elapsed_sessions"]), ru(study["area_pp_sessions"])]
        table.append("| " + NAMES[book] + " | " + " | ".join(metrics) + " |")
    bh_b, bh_h = pairs["B-H", "B"], pairs["B-H", "H"]
    b_windows = [r for r in rows["windows"] if r["model"] == "B"]
    jan, march = b_windows[0], b_windows[-1]
    week_edge = next(r for r in reversed(rows["sample_dates"]) if r["scale"] == "weekly" and r["partial_edge"])
    text = [
        "### Глубина, длительность и концентрация в первом квартале",
        "",
        "На условных дневных счетах США измерим глубину снижения от предшествующего максимума и число торговых сессий до восстановления. "
        "Все три портфеля достигли дна 23 марта. Максимум Келли с бустингом был 14 февраля, а у Келли с историей и у Марковица 28 января. "
        "На общем закрытии 31 марта восстановление последней просадки еще не состоялось",
        "",
        "| Портфель | Рост, % | Дневная глубина, % | Недельная, % | Месячная, % | Сессий до дна | Сессий от пика до 31.03 | Площадь, п.п. × сессии |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
        *table,
        "",
        f"Дневная просадка Келли с бустингом была меньше просадки Келли с историей на {ru(-Decimal(bh_b['gap_pp']))} п.п. "
        f"На интервале от пика бустинга до общего дна разность доходностей в знаке просадки дает {ru(bh_b['same_interval_pp'])} п.п., "
        f"а поправка за выбранные даты {ru(bh_b['timing_pp'])} п.п. "
        f"На интервале Келли с историей эти слагаемые равны {ru(bh_h['same_interval_pp'])} и {ru(bh_h['timing_pp'])} п.п. "
        "Даты максимумов и скорость падения дополняют сопоставление итоговой стоимости",
        "",
        "Недельные и месячные закрытия пропустили минимум 23 марта. На недельной сетке дно приходится на 20 марта, на месячной на 31 марта. "
        f"Измеренная длительность худшей просадки Келли с бустингом меняется с {scales['B','daily']['elapsed_sessions']} "
        f"до {scales['B','monthly']['elapsed_sessions']} торговой сессии при переходе к месячной сетке с другим пиком. "
        f"Последняя неделя представлена закрытием {label(week_edge['last_observed'])} и обрывается до плановой границы "
        f"{label(week_edge['last_in_pinned_calendar'])}",
        "",
        f"В январском окне доля акций Келли с бустингом достигала {ru(jan['stock_max_pct'])}%, выше 80% на "
        f"{jan['closes_stock_over_80']} закрытиях. В марте максимум доли акций составил {ru(march['stock_max_pct'])}%, "
        f"а максимальный вес отдельного выпуска {ru(march['issue_max_pct'])}%. "
        "Эти доли измерены по остаткам и полной стоимости на закрытии, включая переоценку. "
        "Целевые ограничения относятся к весам на сигнале. Расчет относится к условному кварталу с плановыми выплатами в марте, "
        "годовые показатели и фактическое исполнение остаются неизвестны",
        "",
        "![Дневная просадка трех портфелей США](figure.svg)",
        "",
    ]
    return "\n".join(text)


def figure(result):
    rows = result["rows"]
    lines = {model: [r for r in rows["daily"] if r["model"] == model] for model in MODELS}
    start, end = lines["H"][0]["date"], lines["H"][-1]["date"]
    last = lines["H"][-1]["session"]
    limit = max(2, 2 * ceil(max(float(r["drawdown_pct"]) for r in rows["daily"]) / 2))
    left, top, width, height = 82, 102, 814, 305

    def x(i):
        return left + width * i / max(last, 1)

    def y(value):
        return top + height * value / limit

    def caption(xpos, ypos, value, *, size=15, color="#263348", position="start", weight=400):
        return (f'<text x="{xpos:.2f}" y="{ypos:.2f}" text-anchor="{position}" '
                f'font-size="{size}" fill="{color}" font-weight="{weight}">{escape(value)}</text>')

    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="960" height="486" viewBox="0 0 960 486" role="img" aria-labelledby="title description">',
        '<title id="title">Дневная просадка трех портфелей США</title>',
        '<desc id="description">Просадка от исторического максимума по торговым сессиям. Дневное дно трех портфелей пришлось на 23 марта</desc>',
        '<rect width="960" height="486" fill="#ffffff"/>',
        '<g font-family="Arial, Helvetica, sans-serif">',
        caption(46, 37, "Дневная просадка трех портфелей США", size=26, weight=700),
        caption(47, 61, f"Условный расчет, {label(start)}.{start[:4]} - {label(end)}.{end[:4]}", size=14, color="#4d596c"),
        caption(left, 89, "Просадка, %", size=13, weight=700),
    ]
    for tick in range(0, limit + 1, 2):
        at = y(tick)
        svg.append(f'<path d="M {left} {at:.2f} h {width}" stroke="#d7dee8" stroke-width="1"/>')
        svg.append(caption(left - 11, at + 5, str(tick), position="end", size=13))
    stamps = [r["date"] for r in lines["H"]]
    tick_dates = {start, end}
    tick_dates.update(r["last_observed"] for r in rows["sample_dates"] if r["scale"] == "monthly")
    tick_dates.add(result["summary"]["models"]["B"]["trough"])
    for when in sorted(tick_dates):
        at = x(stamps.index(when))
        svg.append(f'<path d="M {at:.2f} {top} v {height + 5}" stroke="#e0e5ed" stroke-dasharray="3 4"/>')
        svg.append(caption(at, top + height + 24, label(when), position="middle", size=13))
    for j, model in enumerate(MODELS):
        color = COLORS[model]
        pattern = DASH[model]
        xy = " ".join(f"{x(r['session']):.2f},{y(float(r['drawdown_pct'])):.2f}" for r in lines[model])
        svg.append(f'<polyline points="{xy}" fill="none" stroke="{color}" stroke-width="2.8" '
                   f'stroke-dasharray="{pattern}" stroke-linecap="round" stroke-linejoin="round"/>')
        summary = result["summary"]["models"][model]
        trough = summary["trough"]
        svg.append(f'<circle cx="{x(stamps.index(trough)):.2f}" cy="{y(float(summary["max_drawdown_pct"])):.2f}" '
                   f'r="4.3" fill="{color}" stroke="#ffffff" stroke-width="1.5"/>')
        lx = 99 + j * 265
        svg.append(f'<path d="M {lx} 459 h 28" stroke="{color}" stroke-width="3" stroke-dasharray="{pattern}"/>')
        svg.append(caption(lx + 38, 464, f"{model}  {NAMES[model]}", size=14))
    svg.extend(["</g>", "</svg>", ""])
    return "\n".join(svg)

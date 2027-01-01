"""Автономные графики по наблюдаемым датам. Визуализация без интерполяции данных."""

from datetime import date
from decimal import Decimal as D
from html import escape
import json
from pathlib import Path
from string import Template

HERE = Path(__file__).resolve().parent
LABELS = {
    "H": ("Келли, история", "#214b80"),
    "B": ("Келли, бустинг", "#007869"),
    "M": ("Марковиц", "#c05624"),
    "M1": ("Марковиц, γ = 1", "#c05624"),
    "M3": ("Марковиц, γ = 3", "#775398"),
    "M10": ("Марковиц, γ = 10", "#007869"),
    "E": ("Равные доли", "#775398"),
}
CONFIG = {
    "R67": dict(
        title="Целые акции",
        dates="31.12.2019 - 30.12.2020",
        tab="2020",
        subtitle="3 б.п. на сторону, 253 оценки, 12 решений",
        cap=[90, 100, 110, 120, 125],
        dd=[0, 5, 10, 15],
        cut="2020-06-12",
        shade="Сценарные данные с 12 июня",
        note="С 12.06.2020 сравнение зависит от сценарных цен, прав и сроков. Последние позиции оценены без продажи.",
    ),
    "M03": dict(
        title="Келли и три варианта Марковица",
        dates="31.03.2017 - 01.04.2019",
        tab="2017-2019",
        subtitle="10 б.п. на сторону, 503 оценки, 24 интервала",
        cap=[95, 100, 110, 120, 125],
        dd=[0, 5, 10, 15, 20],
        cut=None,
        shade="",
        note="Номер у M задает штраф за риск. У M3 и M10 в капитал входит оценка непроданной позиции ISRG. Бустинг здесь не проверялся.",
    ),
    "R133": dict(
        title="Портфели в долях",
        dates="31.12.1996 - 31.12.2021",
        tab="1997-2021",
        subtitle="3 б.п. на сторону, 27 опорных точек за 300 месяцев",
        cap=[0, 150, 300, 450, 600],
        dd=[0, 10, 20, 30, 40],
        cut="2019-06-28",
        shade="После июня 2019",
        note="По июнь 2019 показаны 24 точки. Три следующие относятся к условному продолжению с подстановками. Просадка на графике считается по опорным точкам, в таблице также дана полная месячная оценка.",
    ),
}


def fmt(value, n=2):
    return f"{D(str(value)):,.{n}f}".replace(",", "\u202f").replace(".", ",")


def tickdate(iso, short=False):
    dt = date.fromisoformat(iso)
    return dt.strftime("%d.%m.%Y") if not short else dt.strftime("%m.%y")


def scale(key, chart, w):
    mobile = w < 600
    left, right = (37, w - 13) if mobile else (55, w - 22)
    dates = [date.fromisoformat(d).toordinal() for d in chart["dates"]]
    return [
        round(left + (right - left) * (d - dates[0]) / (dates[-1] - dates[0]), 2)
        for d in dates
    ]


def graph(key, chart, w=970, standalone=False):
    cfg = CONFIG[key]
    mobile = w < 600
    full = key == "R133"
    x = scale(key, chart, w)
    l, r = x[0], x[-1]
    y0, y1, y2, y3 = (45, 199, 255, 353) if mobile else (44, 240, 307, 422)
    chart_h = y3 + 33
    head = 104 if standalone else 0
    height = head + chart_h + (64 if standalone else 0)
    size = 11 if mobile else 14
    out = []
    add = out.append

    def text(px, py, value, fill="#52647a", anchor="start", fs=size, weight=400):
        add(
            f'<text x="{px}" y="{py}" text-anchor="{anchor}" font-size="{fs}" font-weight="{weight}" fill="{fill}">{escape(str(value))}</text>'
        )

    def line(x1, y1, x2, y2, stroke="#dce4e5", extra=""):
        add(
            f'<line x1="{x1}" y1="{y1}" x2="{x2}" y2="{y2}" stroke="{stroke}" {extra}/>'
        )

    add(
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {w} {height}" role="img" aria-label="{cfg["title"]}, динамика капитала и просадка" font-family="Arial, sans-serif">'
    )
    add(f'<rect width="{w}" height="{height}" fill="white"/>')
    if standalone:
        text(14, 32, cfg["title"], "#142e42", fs=25, weight=700)
        text(w - 15, 30, cfg["dates"], anchor="end", fs=16)
        text(15, 57, cfg["subtitle"], fs=15)
        for i, k in enumerate(chart["series"]):
            title, color = LABELS[k]
            pos = 16 + i * 235
            line(pos, 83, pos + 21, 83, color, 'stroke-width="3.5"')
            text(pos + 30, 88, k + "  " + title, fill=color, weight=700)
    add(f'<g transform="translate(0 {head})">')
    cut = chart["dates"].index(cfg["cut"]) if cfg["cut"] else None
    if cut is not None:
        for a, b in ((y0, y1), (y2, y3)):
            add(
                f'<rect x="{x[cut]}" y="{a}" width="{r - x[cut]:.2f}" height="{b - a}" fill="#fdf1dc"/>'
            )
            line(x[cut], a, x[cut], b, "#ba751f", 'stroke-dasharray="4 4"')
        if not mobile:
            text(r, 20, cfg["shade"], "#965313", anchor="end", fs=14, weight=600)

    def y(v, kind):
        if kind == 0:
            s = cfg["cap"]
            return round(y1 - (y1 - y0) * (v / 1000 - s[0]) / (s[-1] - s[0]), 2)
        return round(y2 + (y3 - y2) * v / cfg["dd"][-1], 2)

    for i, axis in enumerate(("cap", "dd")):
        label = (
            "Капитал, тыс. USD"
            if not i
            else "Просадка по опорным точкам, %"
            if full
            else "Просадка от пика, %"
        )
        text(l, 20 if not i else y2 - 20, label, "#193347", fs=size + 1, weight=700)
        for v in cfg[axis]:
            py = y(v if i else v * 1000, i)
            text(l - 9, py + 4, v, anchor="end")
            line(l, py, r, py)
    if full:
        indexes = [0, 8, 16, 26] if mobile else [0, 4, 8, 12, 16, 20, 23, 26]
        labels = [chart["dates"][i][:4] for i in indexes]
        if not mobile:
            labels[-2] = "06.2019"
    else:
        n = 3 if mobile else 6
        indexes = [round(i * (len(x) - 1) / n) for i in range(n + 1)]
        labels = [tickdate(chart["dates"][i], mobile) for i in indexes]
    for j, (idx, label) in enumerate(zip(indexes, labels)):
        anchor = "start" if not j else "end" if j == len(labels) - 1 else "middle"
        text(x[idx], y3 + 23, label, anchor=anchor)
    for k, data in reversed(list(chart["series"].items())):
        color = LABELS[k][1]
        add(f'<g data-book="{k}">')
        for metric in (0, 1):
            values = [(px, y(point[metric], metric)) for px, point in zip(x, data)]
            segments = [values] if not full else [values[: cut + 1], values[cut:]]
            for j, segment in enumerate(segments):
                pts = " ".join(f"{px},{py}" for px, py in segment)
                dash = 'stroke-dasharray="4 4"' if j else ""
                width = 1.5 if mobile else 2.15
                add(
                    f'<polyline points="{pts}" stroke="{color}" fill="none" stroke-width="{width}" stroke-linejoin="round" {dash}/>'
                )
            for px, py in values if full else values[-1:]:
                add(
                    f'<circle cx="{px}" cy="{py}" r="{2.2 if mobile else 3.2}" fill="{color}" stroke="white" stroke-width=".8"/>'
                )
        add("</g>")
    if not standalone:
        add(
            f'<line class="cursor" x1="{r}" x2="{r}" y1="{y0}" y2="{y3}" stroke="#1b344c" stroke-dasharray="3 3" opacity=".65"/>'
        )
    add("</g>")
    if standalone:
        text(
            15,
            height - 40,
            "Опубликованные модельные результаты США. Начальный капитал 100 000 USD",
            fs=14,
        )
        note = {
            "R133": "Опорные точки не показывают месячную глубину просадки. Пунктиром дано условное продолжение",
            "M03": "В оценку M3 и M10 включена непроданная позиция ISRG. Бустинг отсутствует",
            "R67": "Выделенная часть зависит от сценарных цен, прав и сроков PLAN_CLOSE_3",
        }[key]
        text(15, height - 16, note, fs=14)
    add("</svg>")
    return "".join(out)


def table(head, rows):
    return (
        '<div class="scroll"><table><thead><tr>'
        + "".join(f"<th>{v}</th>" for v in head)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{v}</td>" for v in values) + "</tr>"
            for values in rows
        )
        + "</tbody></table></div>"
    )


def details(key, summary, parts, tests):
    if key == "R67":
        row = parts[0]
        names = [
            ("basket_usd", "Результат акций на вложенный доллар"),
            ("capital_usd", "Накопленный капитал"),
            ("weight_usd", "Доля акций"),
            ("earned_usd", "Дивидендные права"),
            ("fee_effect_usd", "Комиссии"),
        ]
        bars = []
        scale = max(abs(D(row[k])) for k, _ in names)
        for k, name in names:
            v = D(row[k])
            pct = abs(v) * 48 / scale
            bars.append(
                f'<div class="part"><span>{name}</span><div class="track"><b class="{"plus" if v > 0 else "minus"}" style="width:{pct:.4f}%"></b></div><strong>{"+" if v > 0 else ""}{fmt(v)}</strong></div>'
            )
        return f'<h3>Откуда взялись {fmt(row["change_usd"])} USD разницы между B и H</h3><div class="bars">{"".join(bars)}</div><p>Суммы в USD за весь период. Результат на доллар включает состав и веса позиций. Выделить из него причинный эффект прогноза по этому счету нельзя</p>'
    if key == "M03":
        rows = [
            [
                r["pair"],
                fmt(r["monthly_log_bp"], 3),
                fmt(r["lower_bp"], 3),
                fmt(r["upper_bp"], 3),
                "Эквивалентны" if r["verdict"] == "EQUIVALENT" else "Не определено",
            ]
            for r in tests
        ]
        return (
            "<h3>Разница среднего логарифмического роста за 24 интервала</h3>"
            + table(
                ["Пара", "Б.п. в месяц", "Нижняя 95%", "Верхняя 95%", "Вывод S01"], rows
            )
            + "<p>Парные интервалы из исходного опыта, границы эквивалентности ±4,156 б.п. в месяц. Сравнение начинается с 03.04.2017 после стартовой операции. Годовой риск адаптивных правил не установлен</p>"
        )
    rows = [
        [
            r["book"],
            fmt(r["checkpoint_drawdown_pct"]),
            fmt(r["drawdown_pct"]),
            fmt(D(r["drawdown_pct"]) - D(r["checkpoint_drawdown_pct"])),
            tickdate(r["trough"]),
        ]
        for r in summary
        if r["scope"] == "STRICT"
    ]
    return (
        "<h3>Сколько теряется при редких наблюдениях</h3>"
        + table(
            ["Ряд", "По точкам, %", "По месяцам, %", "Разница, п.п.", "Дно по месяцам"],
            rows,
        )
        + "<p>На 270 месяцах до подстановки. Дно просадки может приходиться на дату между двумя точками графика. В 65 месяцах правило входа не допускало новый выбор</p>"
    )


def panel(key, chart, summary, parts, tests):
    cfg = CONFIG[key]
    buttons = []
    for k in chart["series"]:
        name, color = LABELS[k]
        buttons.append(
            f'<button class="legend" data-key="{k}" aria-pressed="true" style="--ink:{color}"><b>{k}</b> {name}</button>'
        )
    tables = []
    for scope in ("STRICT", "FLAT") if key == "R133" else (None,):
        rows = []
        for q in summary:
            if q["panel"] != key or scope and q["scope"] != scope:
                continue
            rows.append(
                [
                    q["book"],
                    fmt(q["end_nav_usd"]),
                    fmt(q["return_pct"]),
                    fmt(q["drawdown_pct"]),
                    fmt(q["fees_usd"]),
                    fmt(q["gross_usd"], 0),
                ]
            )
        title = {
            None: "Итог периода",
            "STRICT": "Первые 270 месяцев, до 28.06.2019",
            "FLAT": "Условный итог 300 месяцев, до 31.12.2021",
        }[scope]
        tables.append(
            f"<h3>{title}</h3>"
            + table(
                [
                    "Ряд",
                    "Итог, USD",
                    "Рост, %",
                    "Просадка, %",
                    "Комиссии, USD",
                    "Оборот, USD",
                ],
                rows,
            )
        )
    return f'''<section id="{key}">
    <div class="heading"><div><h2>{cfg["title"]}</h2><p>{cfg["subtitle"]}</p></div><span class="period">{cfg["dates"]}</span></div>
    <div class="legendrow">{"".join(buttons)}</div>
    <div class="plot"><div class="wide">{graph(key, chart)}</div><div class="compact">{graph(key, chart, 360)}</div></div>
    <div class="slider"><output></output><input type="range" min="0" max="{len(chart["dates"]) - 1}" value="{len(chart["dates"]) - 1}" aria-label="Дата на графике"/></div>
    <div class="readout"></div>
    <p class="note">{cfg["note"]}</p>
    {"".join(tables)}
    {details(key, summary, parts, tests)}
    </section>'''


def render(summary, parts, tests, charts):
    pages = []
    nav = []
    out = {}
    for key, cfg in CONFIG.items():
        chart = charts[key]
        pages.append(panel(key, chart, summary, parts, tests))
        nav.append(f'<button data-panel="{key}">{cfg["tab"]}</button>')
        out[key.lower() + ".svg"] = (graph(key, chart, standalone=True) + "\n").encode()
    payload = {
        k: dict(**chart, xwide=scale(k, chart, 970), xcompact=scale(k, chart, 360))
        for k, chart in charts.items()
    }
    text = Template((HERE / "report.html").read_text(encoding="utf-8")).substitute(
        nav="".join(nav),
        pages="\n".join(pages),
        data=json.dumps(payload, ensure_ascii=False, separators=(",", ":")),
    )
    out["us.html"] = text.encode()
    return out

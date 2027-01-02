"""Автономная сводка для чтения и защиты"""

from html import escape
import json
from pathlib import Path
from math import ceil

COLORS = {"H": "#007564", "M": "#244e90", "B": "#bd4d21", "E": "#7859a2"}
LABELS = {
    "H": "Исторический Келли",
    "B": "Келли с бустингом",
    "M": "Марковиц",
    "E": "Равные веса",
}


def chart(case):
    years = case["months"] / 12
    top = (
        ceil(
            max(
                float(z["nav_usd"]) for v in case["books"].values() for z in v["points"]
            )
            / 100000
        )
        * 100
    )

    def x(i):
        return 68 + min(i, years) * 864 / years

    def y(v):
        return 373 - float(v) / 1000 * 265 / top

    s = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="548" viewBox="0 0 1000 548" role="img" aria-label="Оценки капитала на долях в тысячах USD и просадки по месячным данным">',
        '<rect width="1000" height="548" fill="white"/><g font-family="Arial, Helvetica, sans-serif" fill="#152e3d">',
    ]

    def text(a, b, name, size=16, bold=400, align="start", col="#152e3d"):
        s.append(
            f'<text x="{a:.1f}" y="{b:.1f}" font-size="{size}" font-weight="{bold}" text-anchor="{align}" fill="{col}">{escape(str(name))}</text>'
        )

    text(24, 35, "Капитал на конец года и на финише, тыс. USD", 23, 700)
    text(960, 34, case["start"] + " / " + case["end"], 17, 400, "end")
    for idx, k in enumerate(COLORS):
        text(24 + idx * 247, 74, k + "   " + LABELS[k], 17, 700, "start", COLORS[k])
    for v in range(0, top + 1, 100):
        yy = y(v * 1000)
        s.append(f'<path d="M68 {yy:.1f} H932" stroke="#dce4e5"/>')
        text(54, yy + 5, v, 15, 400, "end", "#526b75")
    for i in [0, 4, 8, 12, 16, 20, years]:
        text(x(i), 397, 1996 + int(ceil(i)), 15, 400, "middle", "#526b75")
    for idx, k in enumerate(COLORS):
        b = case["books"][k]
        coords = [(x(i), y(z["nav_usd"])) for i, z in enumerate(b["points"])]
        line = " ".join(f"{a:.1f},{v:.1f}" for a, v in coords)
        s.append(
            f'<polyline points="{line}" stroke="{COLORS[k]}" fill="none" stroke-width="3.1" stroke-linejoin="round"/>'
        )
        for a, v in coords:
            s.append(f'<circle cx="{a:.1f}" cy="{v:.1f}" r="3.2" fill="{COLORS[k]}"/>')
        text(
            24 + idx * 247,
            479,
            k + "    " + ("{:.2f}%".format(float(b["dd_pct"]))).replace(".", ","),
            18,
            700,
            "start",
            COLORS[k],
        )
        s.append(
            f'<rect x="{24 + idx * 247}" y="493" width="205" height="10" rx="3" fill="#e9eff0"/>'
        )
        s.append(
            f'<rect x="{24 + idx * 247}" y="493" width="{float(b["dd_pct"]) * 4.1:.1f}" height="10" rx="3" fill="{COLORS[k]}"/>'
        )
    text(24, 440, "Максимальная просадка по всем месячным оценкам", 20, 700)
    text(
        24,
        532,
        "Полная шкала полос - 50%. Редкие точки сверху не показывают все падения внутри года",
        16,
        400,
        "start",
        "#526b75",
    )
    return "\n".join(s + ["</g></svg>\n"])


def render(data):
    def panel(p):
        def row(cells, elem):
            return (
                "<tr>"
                + "".join(f"<{elem}>{escape(v)}</{elem}>" for v in cells)
                + "</tr>"
            )

        return (
            "<details><summary>"
            + escape(p["title"])
            + "</summary><p>"
            + escape(p["answer"])
            + "</p>"
            + '<div class="scroll"><table><thead>'
            + row(p["columns"], "th")
            + "</thead><tbody>"
            + "".join(row(r, "td") for r in p["rows"])
            + '</tbody></table></div><p class="note">'
            + escape(p["note"])
            + "</p></details>"
        )

    page = Path(__file__).with_name("report_template.html").read_text(encoding="utf-8")
    payload = {k: v for k, v in data.items() if k != "panels"}
    return (
        page.replace("@@PANELS@@", "".join(map(panel, data["panels"])))
        .replace("@@STRICT@@", chart(data["cases"]["STRICT"]))
        .replace("@@FLAT@@", chart(data["cases"]["FLAT"]))
        .replace(
            "@@DATA@@",
            json.dumps(payload, ensure_ascii=False, allow_nan=False).replace(
                "<", "\\u003c"
            ),
        )
    )

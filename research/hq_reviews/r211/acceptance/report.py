from decimal import Decimal as D


def usd(v):
    return f"{D(v):,.2f}".replace(",", " ").replace(".", ",")


def pct(v):
    return usd(D(v) * 100) + "%"


def date(v):
    return ".".join(v.split("-")[::-1])


from html import escape
from datetime import date as Day

NAMES = {
    "H": "Келли по истории",
    "B": "Келли с бустингом",
    "M": "Марковиц",
    "E": "Равные веса",
}
COLORS = {"H": "#076758", "B": "#be481d", "M": "#375bb7", "E": "#87349b"}


def plot(case):
    s = case["summary"]
    rows = case["years"]
    period, pair = s["id"].split("/")
    left, right = pair.split("-")
    years = [
        dict(
            date="1996-12-31", left="100000", right="100000", left_dd="0", right_dd="0"
        )
    ] + rows
    start = Day(1996, 12, 31)
    length = (Day.fromisoformat(s["end"]) - start).days

    def x(day):
        return 86 + 838 * (Day.fromisoformat(day) - start).days / length

    g = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1000" height="566" viewBox="0 0 1000 566" role="img">',
        f"<title>{pair}. Стоимость на концах отрезков и просадка по этим точкам</title>",
        '<rect width="1000" height="566" fill="white" rx="14"/><g font-family="Arial,sans-serif" fill="#1e3c4b" font-size="16">',
    ]

    def text(a, b, caption, attrs=""):
        g.append(f'<text x="{a:.2f}" y="{b:.2f}" {attrs}>{caption}</text>')

    text(18, 33, "Капитал, тыс. USD", 'font-size="21" font-weight="bold"')
    text(
        18, 336, "Просадка по показанным точкам, %", 'font-size="20" font-weight="bold"'
    )
    for i, code in enumerate((left, right)):
        pos = 464 + i * 260
        g.append(
            f'<rect x="{pos}" y="20" width="22" height="7" fill="{COLORS[code]}"/>'
        )
        text(pos + 30, 30, code + " / " + NAMES[code])
    if period == "FLAT":
        edge = x("2019-06-28")
        g.append(
            f'<rect x="{edge:.2f}" y="50" width="{924 - edge:.2f}" height="458" fill="#fff1d3"/>'
        )
        text(edge + 6, 76, "FLAT", 'fill="#855017" font-weight="bold"')
    for dd in (False, True):
        high = 50 if dd else (600 if period == "FLAT" else 450)

        def y(v):
            return (358 + v * 144 / high) if dd else (276 - v * 210 / high)

        for k in range(0, high + 1, 10 if dd else 100):
            yy = y(k)
            g.append(f'<path d="M86 {yy:.2f}H924" stroke="#d1dce0"/>')
            text(70, yy + 5, str(k), 'text-anchor="end"')
        for side, code in (("left", left), ("right", right)):
            points = []
            for row in years:
                val = D(row[side + ("_dd" if dd else "")])
                point = (x(row["date"]), y(float(val) * (100 if dd else 0.001)))
                label = (
                    code
                    + " / "
                    + date(row["date"])
                    + " / "
                    + (pct(val) if dd else usd(val) + " USD")
                )
                points.append((*point, label))
            line = " ".join(f"{a:.2f},{b:.2f}" for a, b, _ in points)
            dash = 'stroke-dasharray="7 4"' if side == "right" else ""
            g.append(
                f'<polyline points="{line}" fill="none" stroke="{COLORS[code]}" stroke-width="3" {dash}/>'
            )
            for a, b, label in points:
                g.append(
                    f'<circle cx="{a:.2f}" cy="{b:.2f}" r="3.8" fill="{COLORS[code]}" stroke="white"><title>{label}</title></circle>'
                )
    for year in range(1996, 2017, 4 if period == "FLAT" else 3):
        text(x(f"{year}-12-31"), 529, str(year), 'text-anchor="middle"')
    text(924, 529, date(s["end"]), 'text-anchor="end"')
    text(
        18,
        558,
        "Оценки на конец года и на последнюю дату. Линии соединяют наблюдения. "
        + (
            "С июля 2019 возможны подстановки"
            if period == "FLAT"
            else "Конец в июне 2019"
        ),
        'font-size="15"',
    )
    return "".join(g) + "</g></svg>\n"


def table(cells, rows):
    cols = "".join("<th>" + escape(x) + "</th>" for x in cells)
    body = "".join(
        "<tr>" + "".join("<td>" + escape(x) + "</td>" for x in r) + "</tr>"
        for r in rows
    )
    return f'<div tabindex="0" class="scroll"><table><thead><tr>{cols}</tr></thead><tbody>{body}</tbody></table></div>'


def page(case, key, initial):
    s = case["summary"]
    code = key.split("/")[1]
    left, right = code.split("-")
    stats = [
        ("Итог", s["delta"]),
        ("Состав бумаг", s["r"]),
        ("Доля акций", s["q"]),
        ("Комиссии", s["fee"]),
    ]
    cards = "".join(
        f'<div>{k}<b class="{"pos" if D(v) > 0 else "neg"}">{usd(v)}</b></div>'
        for k, v in stats
    )
    years = [
        [
            date(y["date"]),
            usd(y["left"]),
            usd(y["right"]),
            usd(y["change"]),
            usd(y["total"]),
            usd(y["r"]),
            usd(y["q"]),
            usd(y["fee"]),
        ]
        for y in case["years"]
    ]
    dd = [
        [book, usd(s[k]), pct(s[k + "_sampled"]), pct(s[k + "_dd"])]
        for book, k in [(left, "left"), (right, "right")]
    ]
    title = (
        "По 28.06.2019 без подстановок по открытым позициям"
        if s["months"] == 270
        else "По 31.12.2021 с условным продолжением. С июля 2019 пропуски заменены нулевым изменением цены"
    )
    return f"""<section id="{key}" {"" if initial else "hidden"}><h2>{title}</h2>
    <p>{s["ready"]} месяцев с выбором из {s["months"]}. Из {left} вычитаем {right}. Вклад в разницу конечного капитала в USD</p>
    <div class="cards">{cards}</div>
    <p>При любом порядке замены отрезков вклад доли акций с учетом комиссий лежит в пределах от <b>{usd(s["q_fee_min"])}</b> до <b>{usd(s["q_fee_max"])}</b> USD. Достижимость краев не гарантирована</p>
    <div class="scroll" tabindex="0">{plot(case)}</div>
    {table(["Счет", "Капитал, USD", "Просадка на графике", "По месяцам"], dd)}
    <p>Чем реже фиксируется стоимость счета, тем проще пропустить падение внутри года. В итогах используем просадку по месяцам</p>
    <h3>Сколько заплатили за сделки</h3>
    <p>Разность платежей {usd(s["paid"])} USD. Различие оборота дало {usd(s["turnover_effect"])} USD, размера торгуемого капитала {usd(s["scale_effect"])} USD. Комиссии вверху показывают вклад в капитал с учетом накопления дохода</p>
    <details><summary>Откуда взялась разница по годам</summary>
    <p>Изменение разницы за сам отрезок и его вклад в конечный результат различаются из-за накопления дохода. Все суммы в USD</p>
    {table(["Дата", "Счет " + left, "Счет " + right, "Изменение разницы за отрезок", "Вклад в итог", "Состав", "Доля", "Комиссия"], years)}</details></section>"""


def render(data, initial):
    pages = "".join(page(c, k, k == initial) for k, c in data["cases"].items())

    def option(k, v):
        return f'<option value="{k}"{" selected" if k in initial else ""}>{v}</option>'

    pairs = "".join(
        option(k, " минус ".join(NAMES[s] for s in k.split("-")))
        for k in ["B-H", "H-M", "H-E"]
    )
    panels = "".join(
        f"<details><summary>{escape(p['title'])}</summary><p>{escape(p['answer'])}</p>{table(p['columns'], p['rows'])}<p>{escape(p['note'])}</p></details>"
        for p in data["panels"]
    )
    return (
        HEAD
        + f"""<main><header><small>США / АКЦИИ В ДОЛЯХ</small><h1>Что изменило итог портфеля</h1>
    <p>Старт 31 декабря 1996 года с 100 000 USD на каждый счет. Комиссия 0,03% на сторону</p>
    <div class="options"><label>Сравнение<select id="pair">{pairs}</select></label><label>Горизонт<select id="period">{option("STRICT", "270 месяцев")}{option("FLAT", "300 месяцев с допущением")}</select></label></div></header>
    {pages}
    <article><h2>Все сравнения и способы расчета</h2>
    <p>Основные вклады усреднены по всем порядкам замены годовых множителей и двум порядкам замены доли и состава. Это разложение сохраненного результата. Вклад состава не устанавливает причинного влияния прогноза</p>
    {panels}</article></main>"""
        + SCRIPT
    )


HEAD = """<!DOCTYPE html><html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>США. Разница капиталов</title>
<style>
*{box-sizing:border-box}body{margin:0;background:#f3f6f7;color:#163444;font:16px/1.48 -apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}main{max-width:1090px;margin:auto;padding:20px}section,header,article{background:white;border-radius:20px;padding:26px 32px;margin-bottom:16px;border:1px solid #dfe7ea}header{background:#122f40;color:white}h1,h2,h3{letter-spacing:-.025em;line-height:1.18;margin:5px 0 13px}h1{font-size:clamp(28px,4vw,40px)}h2{font-size:clamp(20px,3vw,26px)}small{color:#93e5d7;letter-spacing:.1em}p{margin:10px 0 16px}.options,.cards{display:grid;grid-template-columns:1.3fr 1fr;gap:14px}.cards{grid-template-columns:repeat(4,1fr);margin:18px 0}.cards div{font-size:14px;background:#edf3f5;border-radius:12px;padding:14px}.cards div:first-child{background:#dbecf1}.cards b{display:block;font-size:clamp(19px,2.4vw,26px);font-variant-numeric:tabular-nums}.pos{color:#046457}.neg{color:#a63617}select{font:inherit;width:100%;margin-top:5px;border-radius:8px;padding:9px;color:#153646;background:white}label{min-width:0;font-size:15px}.scroll{overflow:auto}svg{width:100%;min-width:670px;height:auto}table{width:100%;border-collapse:collapse;font-variant-numeric:tabular-nums}th,td{font-size:14px;text-align:right;padding:10px 9px;border-bottom:1px solid #dbe5e8}th{background:#ebf3f5}td{white-space:nowrap}th:first-child,td:first-child{text-align:left}details{border-top:1px solid #dbe5e8;margin-top:12px}summary{cursor:pointer;padding:15px 0;font-weight:650}h3{margin-top:20px}
@media(max-width:720px){main{padding:9px}header,section,article{padding:18px 14px}.options{grid-template-columns:1fr}.cards{grid-template-columns:1fr 1fr;gap:6px}.cards div{padding:10px}td:first-child{position:sticky;left:0;background:white}}
@media print{body{background:white}header,section,article{background:white;color:#163444;margin:0;padding:8px;border:0}svg{min-width:0}table{font-size:10px}td,th{font-size:10px;padding:5px}details:not([open]){display:none}article{break-before:page}}
</style></head><body>"""
SCRIPT = """<script>
function choose(){
 const key=document.getElementById('period').value+'/'+document.getElementById('pair').value;
 for(const node of document.querySelectorAll('section')) node.hidden=node.id!==key;
}
document.querySelectorAll('select').forEach(node=>node.onchange=choose);
choose();
</script></body></html>
"""

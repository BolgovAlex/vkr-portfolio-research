"""Автономный отчет по сохраненному этапу учебного решения"""

from html import escape
from pathlib import Path
from fractions import Fraction
from r185 import feed
from r185.results.astra.api import selection
from r185.results.sol_1.api import limits
from r185.results.sol_2.api import account
from r185.results.sol_3.api import wallet
from r185.results.sol_4.api import cost

HERE = Path(__file__).resolve().parent
PHASE = {"plan": "План", "sales": "Продажи", "buys": "Покупки", "close": "Закрытие"}
NAMES = {"H": "Келли по истории", "B": "Келли с бустингом", "M": "Марковиц"}
REASONS = {
    "FULL": "После продаж все покупки были допустимы по ценам сигнала",
    "CUT": "После продаж допущена только часть очереди покупок",
    "BREACH": "Покупки заблокированы из-за превышения после продаж",
}


def collect(s):
    phase = feed.stage(s)
    a = account(s)
    w = wallet(s)
    l = limits(s)
    g = cost(s)
    current = l["signal" if phase == "plan" else phase]
    pending = sum(
        row["amount"] for row in w["rows"].values() if row["status"] == "PENDING"
    )
    feed.require(
        a["nav"] == current["nav"] == a["equity"] + pending + w["available"]
        and a["cash"] == w["available"] == w["free"] + w["reserved"]
        and w["free"] >= 0
        and a["claims_total"] == pending
        and a["equity"] == current["equity"],
        "между отчетами разные остатки",
    )
    feed.require((g is not None) == (phase == "close"), "горизонт")
    if g is not None:
        feed.require(
            g["residual"] == 0
            and g["actual_nav"] == a["nav"]
            and g["benchmark_nav"] - g["gap"] == a["nav"],
            "разложение",
        )
    choice = selection(s)
    feed.require(
        choice["methods"][s["model"]]["selected"] == feed.choice(s)["selected"],
        "состав",
    )
    return dict(
        model=s["model"],
        phase=phase,
        account=a,
        wallet=w,
        limits=l,
        selection=choice,
        cost=g,
    )


def num(x, decimals=2):
    if x is None:
        return "н/д"
    return f"{Fraction(x):,.{decimals}f}".replace(",", " ").replace(".", ",")


def usd(micro, exact=False):
    if micro is None:
        return "н/д"
    return num(Fraction(micro, feed.USD), 6 if exact else 2)


def text(value):
    return escape(str(value), quote=True)


def table(columns, rows):
    head = "".join(f'<th scope="col">{text(label)}</th>' for label in columns)
    body = "".join(
        "<tr>" + "".join(f"<td>{text(v)}</td>" for v in row) + "</tr>" for row in rows
    )
    return f'<div class="scroll" tabindex="0"><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>'


def details(label, content):
    return "<details><summary>" + text(label) + "</summary>" + content + "</details>"


def allocation(a, w):
    parts = [
        ("Акции", a["equity"]),
        ("Свободно", w["free"]),
        ("Резерв покупок", w["reserved"]),
        ("Требования", a["claims_total"]),
    ]
    bar = []
    labels = []
    for i, (name, amount) in enumerate(parts):
        width = 100 * Fraction(amount, a["nav"])
        bar.append(f'<i class="c{i}" style="width:{width:.6f}%"></i>')
        labels.append(
            f'<div><i class="c{i}"></i>{name}<strong>{usd(amount)}</strong><small>{num(width)}%</small></div>'
        )
    return (
        '<div class="bar" aria-hidden="true">'
        + "".join(bar)
        + '</div><div class="legend">'
        + "".join(labels)
        + "</div>"
    )


def risk_block(s, data):
    r = data["limits"]
    now = r["signal" if data["phase"] == "plan" else data["phase"]]
    issues = ", ".join(now["breach10"])
    notices = []
    if issues:
        notices.append("Выше 10% по выпуску - " + issues)
    if now["breach80"]:
        notices.append("Выше 80% по всем акциям")
    title = " / ".join(notices) or "Оба ограничения соблюдены"
    style = "risk" if notices else "clear"
    body = f'<div class="{style}"><strong>{text(title)}</strong>'
    if "sales" in s:
        body += "<p>" + REASONS[s["sales"]["guard"]["status"]] + "</p>"
    if notices:
        body += f"<p>При неизменных позициях для соблюдения обоих лимитов капитал должен быть выше на {usd(now['cash_to_limits'])} USD. Сумма округлена вверх до цента</p>"
    body += "</div>"
    rows = []
    for key, value in r.items():
        if value is None:
            continue
        rows.append(
            [
                PHASE["plan" if key == "signal" else key],
                usd(value["nav"], True),
                num(Fraction(value["margin10_x10"], 10**7), 7),
                num(Fraction(value["margin80_x10"], 10**7), 7),
            ]
        )
    return (
        body
        + table(["Этап", "Капитал", "Запас до 10%", "Запас до 80%"], rows)
        + '<p class="note">Отрицательный запас означает превышение. До закрытия используем цены сигнала</p>'
    )


def positions(s, d):
    sel = d["selection"]["methods"][d["model"]]
    a = d["account"]
    original = s["book"]["old"]
    ticket = feed.choice(s)["ticket"]
    sells = ticket["sells"]
    buys = ticket["buys"]
    allowed = s["sales"]["guard"]["buys"] if "sales" in s else None
    trades = s.get("sales", {}).get("sales", {}) | s.get("buys", {}).get("buys", {})
    rows = []
    for k in sorted(set(original) | set(sel["selected"])):
        pre = sells.get(k, buys.get(k, [0]))
        sent = sells.get(k)
        if k not in sells and allowed is not None:
            sent = allowed.get(k)
        placed = sent[0] if sent else "ждем" if k in buys and allowed is None else 0
        actual = trades.get(k)
        qty = actual["qty"] if actual else 0 if placed == 0 else "ждем"
        mark = a["marks"].get(k)
        rows.append(
            [
                k,
                original.get(k, 0),
                sel["rows"][k]["target"],
                pre[0],
                placed,
                qty,
                a["holdings"].get(k, 0),
                usd(mark * feed.CENT) if mark else "-",
            ]
        )
    return (
        table(
            [
                "Бумага",
                "Было",
                "Цель",
                "Запрос",
                "Подано",
                "Исполнено",
                "Есть",
                "Цена оценки",
            ],
            rows,
        )
        + '<p class="note">Количество в акциях. Продажи со знаком минус. Удерживаемые позиции показаны по ценам текущего этапа</p>'
    )


def selection_block(d):
    pick = d["selection"]
    selected = pick["methods"][d["model"]]
    rows = []
    for m in NAMES:
        entry = pick["methods"][m]
        rows.append(
            [
                m + " / " + NAMES[m],
                usd(entry["equity"]),
                usd(entry["turnover"]),
                usd(entry["negative_value"]),
            ]
        )
    caption = "В первой восьмерке нет отрицательных прогнозов"
    if selected["negative_names"]:
        caption = (
            "Отрицательный прогноз в восьмерке - "
            + ", ".join(selected["negative_names"])
            + ". Сумма целей по ним "
            + usd(selected["negative_value"])
            + " USD"
        )
    content = table(
        ["Метод", "Цель в акциях, USD", "Оборот цели", "Цели с прогнозом < 0"], rows
    )
    content += f'<p>{text(caption)}</p><p class="note">Прогноз определяет отбор. Размер позиции задают учебные сценарии R105. Марковиц использует ранги H</p>'
    ordered = sorted(
        selected["rows"].items(),
        key=lambda z: (z[1]["rank"] is None, z[1]["rank"], z[0]),
    )
    rows = [
        [key, row["rank"] or "-", num(row["score_bp"]), row["target"], row["reason"]]
        for key, row in ordered
    ]
    return content + details(
        "Почему эти бумаги",
        table(["Бумага", "Место", "Прогноз, б.п.", "Цель, шт.", "Основание"], rows),
    )


def costs(c):
    if c is None:
        return "<p>После закрытия здесь появится разница с целевым портфелем и ее причины</p>"
    gap = c["gap"]
    action = "ниже" if gap > 0 else "выше"
    title = (
        f"Результат на {usd(abs(gap), True)} USD {action} ориентира"
        if gap
        else "Результат совпал с ориентиром"
    )
    fields = [
        ("Комиссии", "fees"),
        ("Проскальзывание", "slippage"),
        ("Ограничение кассы", "cash_effect"),
        ("Ограничение подачи", "gate_effect"),
        ("Неполное исполнение", "fill_effect"),
        ("Итого", "gap"),
    ]
    rows = [
        [
            name,
            usd(c[k], True),
            num(c["slippage_nav_bp"] if k == "slippage" else c[k + "_bp"], 4),
        ]
        for name, k in fields
    ]
    slip = (
        num(c["slippage_bp"], 4) + " б.п."
        if c["slippage_bp"] is not None
        else "не определено при нулевом обороте"
    )
    names = [
        [key, usd(v["fees"], True), usd(v["slippage"], True), usd(v["gap"], True)]
        for key, v in sorted(c["rows"].items())
    ]
    return (
        f"<p><strong>{title}</strong></p><p>Ориентир {usd(c['benchmark_nav'], True)} USD предполагает получение всех целевых акций по ценам сигнала без расходов</p>"
        + table(["Причина", "Разрыв, USD", "Б.п. начального капитала"], rows)
        + f'<p class="note">Положительный вклад уменьшает итог относительно ориентира. Проскальзывание к исполненному обороту - {slip}</p>'
        + details(
            "Разрыв по бумагам",
            table(["Бумага", "Комиссия", "Проскальзывание", "Разрыв, USD"], names),
        )
    )


def html(state):
    d = collect(state)
    a = d["account"]
    w = d["wallet"]
    stage = d["phase"]
    current = list(PHASE).index(stage)
    next_action = [
        "Подтвердите продажи",
        "Подтвердите разрешенные покупки",
        "Заполните закрытие",
        "Продолжите из closed/next.json",
    ][current]
    labels = "".join(
        f'<li class="{"done" if i <= current else ""}">{i + 1} {v}</li>'
        for i, v in enumerate(PHASE.values())
    )
    claims = (
        table(
            ["Требование", "Сумма, USD", "Статус"],
            [
                [
                    k,
                    usd(v["amount"], True),
                    "Зачислено" if v["status"] == "PAID" else "Ожидается",
                ]
                for k, v in sorted(w["rows"].items())
            ],
        )
        if w["rows"]
        else "<p>Нет требований на этом этапе</p>"
    )
    title = f"{d['model']} / {NAMES[d['model']]}"
    css = (HERE / "style.css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>Учебный портфель | {title}</title><style>{css}</style></head>
<body><main><header><div class="meta"><span>ВКР / Портфель акций</span><span>TEST &nbsp; / &nbsp; Шаг {a["step"]}</span></div>
<h1>{title}</h1><p>Вымышленные данные, USD &nbsp; / &nbsp; {PHASE[stage]}</p><ol>{labels}</ol></header>
<section><div class="top"><div><p class="label">Капитал</p><b>{usd(a["nav"])}</b></div><div><p class="label">Касса до резерва</p><b>{usd(a["cash"])}</b></div><div><p class="label">Свободно после резерва</p><b>{usd(w["free"])}</b></div></div>{allocation(a, w)}<div class="next">{next_action}</div></section>
<section><h2>Ограничения портфеля</h2>{risk_block(state, d)}</section>
<section><h2>Позиции и заявки</h2>{positions(state, d)}</section>
<section><h2>Как получена цель</h2>{selection_block(d)}</section>
<section><h2>Требования и зачисления</h2>{claims}<p class="note">Зачислено на текущем шаге {usd(w["credited"], True)} USD. Ожидаемые деньги включены в капитал и недоступны для покупок</p></section>
<section><h2>Разница с целью</h2>{costs(d["cost"])}</section>
<footer>Учебный расчет TEST / Без отправки заявок брокеру / Основные суммы округлены до центов, ограничения проверяются до округления</footer>
</main></body></html>"""

"""Короткое решение и подробный автономный отчет по тем же числам"""

from html import escape as esc
from importlib import import_module
from pathlib import Path
from r200 import feed
from r200.feed import require
from r185.acceptance.report import NAMES

HERE = Path(__file__).resolve().parent
SECTIONS = {
    "sol_2": "Действие",
    "sol_3": "Деньги",
    "sol_1": "Лимиты",
    "astra": "Выбор бумаг",
    "sol_4": "Исполнение",
}
PHASES = {
    "plan": "План",
    "sales": "После продаж",
    "buys": "После покупок",
    "close": "Закрытие",
}


def money(x):
    whole, frac = divmod(abs(x), feed.USD)
    return (
        ("−" if x < 0 else "")
        + f"{whole:,}".replace(",", " ")
        + ","
        + f"{frac:06}"[: max(2, len(f"{frac:06}".rstrip("0")))]
    )


def screen(s, v=None):
    if v is None:
        v = feed.frame(s)
    panels = {
        k: feed.validate_panel(import_module(f"r200.results.{k}.api").panel(s, v))
        for k in SECTIONS
    }
    acc = v["account"]
    require(
        acc["cash"] + acc["equity"] + acc["claims_total"] == acc["nav"],
        "равенство счета",
    )
    cash = panels["sol_3"]["facts"]
    current = panels["sol_2"]["facts"]
    require(
        acc["nav"] == panels["sol_1"]["facts"]["nav"]
        and all(current[k] == acc[k] for k in ("nav", "equity", "cash", "claims_total"))
        and cash["cash"] == acc["cash"],
        "состояния разделов",
    )
    phase = v["phase"]
    proposed = v["protection"] if phase == "sales" else None
    blocked = proposed is not None and proposed["ticket"] is None
    if proposed and not blocked:
        require(
            proposed["reserve"] == cash["protected_reserve"]
            and proposed["free"] == cash["protected_free"],
            "резерв разделов",
        )
        cards = panels["sol_2"]["metrics"]
        panels["sol_2"]["metrics"] = [
            ["Касса до резерва" if label == "Свободная касса" else label, value]
            for label, value in cards
        ]
        # Для заявки надо показывать, к какому из двух объемов относятся расходы
        px = panels["sol_4"]
        px["note"] = (
            "Затраты при лимите рассчитаны для исходной очереди до защиты. "
            + px["note"]
        )
    action = {
        "plan": "sales",
        "sales": "skip" if blocked else "buys",
        "buys": "close",
        "close": "plan",
    }[phase]
    if phase == "close":
        active = len(s["close"]["result"]["book"]["history"][-1]["active"])
        if active < 8:
            action = "hold"
            current["next_action"] = None
            current["active_count"] = active
            panels["sol_2"].update(
                status="UNKNOWN",
                summary=f"Шаг закрыт. В списке {active} активных выпусков, для нового плана требуется не менее 8",
                note="Деньги и позиции сохранены. Продолжение по этому списку недоступно",
            )
    prompt = {
        "hold": "Недостаточно активных бумаг для нового плана",
        "sales": "Сначала подтвердите продажи",
        "buys": "Проверьте покупки с защитой ±1%",
        "skip": "Новые покупки заблокированы",
        "close": "Введите платежи и цены закрытия",
        "plan": "Можно открыть следующий шаг",
    }[action]
    command = {
        "hold": "show КАТАЛОГ",
        "plan": "plan НОВЫЙ --book КАТАЛОГ/closed/next.json --model " + s["model"],
        "skip": "skip КАТАЛОГ",
    }.get(action, "template КАТАЛОГ --out ОТВЕТ.json")
    return dict(
        model=v["model"],
        phase=phase,
        step=s["book"]["step"],
        action=action,
        blocked=blocked,
        prompt=prompt,
        command="python3 -ISB tools/vkr.py " + command,
        account={k: acc[k] for k in ("nav", "cash", "equity", "claims_total")},
        panels=panels,
    )


def brief(d):
    panel = d["panels"]["sol_2"]
    a = d["account"]
    rows = [
        f"TEST | Шаг {d['step']} | {NAMES[d['model']]} | {PHASES[d['phase']]}",
        f"Капитал {money(a['nav'])} USD   Касса {money(a['cash'])}   Требования {money(a['claims_total'])}",
        panel["summary"],
    ]
    if panel["columns"]:
        rows.append("  ".join(panel["columns"]))
    rows.extend("  ".join(row) for row in panel["rows"])
    rows.extend([panel["note"], d["panels"]["sol_1"]["summary"]])
    if d["blocked"]:
        rows.append("Только при явном отсутствии покупок можно записать пустой ответ")
    rows.append(d["command"])
    return "\n".join(rows)


def section(k, p):
    metrics = "".join(
        f"<div><dt>{esc(label)}</dt><dd>{esc(value)}</dd></div>"
        for label, value in p["metrics"]
    )
    head = "".join(f'<th scope="col">{esc(c)}</th>' for c in p["columns"])
    rows = "".join(
        "<tr>"
        + "".join(
            f'<td data-col="{esc(column)}">{esc(value)}</td>'
            for column, value in zip(p["columns"], row, strict=True)
        )
        + "</tr>"
        for row in p["rows"]
    )
    table = (
        f'<div class="scroll" tabindex="0"><table><thead><tr>{head}</tr></thead><tbody>{rows}</tbody></table></div>'
        if rows
        else ""
    )
    if table and k != "sol_2":
        table = f"<details><summary>Подробно по строкам ({len(p['rows'])})</summary>{table}</details>"
    label = {"PASS": "", "STOP": "Требует внимания", "UNKNOWN": "Не хватает данных"}[
        p["status"]
    ]
    return f"""<section id="{k}"><h2>{esc(p["title"])}</h2><strong>{label}</strong>
    <p>{esc(p["summary"])}</p><dl>{metrics}</dl>{table}<p class="note">{esc(p["note"])}</p></section>"""


def render(d):
    model = d["model"]
    a = d["account"]
    nav = "".join(f'<a href="#{k}">{v}</a>' for k, v in SECTIONS.items())
    parts = "".join(section(k, p) for k, p in d["panels"].items())
    line = "".join(
        f'<li class="{"active" if key == d["phase"] else ""}">{t}</li>'
        for key, t in PHASES.items()
    )
    holdings = [
        ("Акции", a["equity"]),
        ("Касса до резерва", a["cash"]),
        ("Требования", a["claims_total"]),
    ]
    bar = "".join(
        f'<span style="width:{v * 100 / a["nav"]:.6f}%"></span>' for _, v in holdings
    )
    ledger = "".join(f"<div><dt>{t}</dt><dd>{money(v)}</dd></div>" for t, v in holdings)
    hint = (
        "Запишите нулевой ответ только если покупок действительно не было. Это не устранит превышение."
        if d["blocked"]
        else (
            "Используйте новую папку для следующего шага."
            if d["phase"] == "close"
            else f"Заполните бланк и передайте его через {d['action']} КАТАЛОГ --reply ОТВЕТ.json."
        )
    )
    if d["action"] == "hold":
        hint = "Доступен просмотр итогов закрытого шага."
    style = (HERE / "style.css").read_text(encoding="utf-8")
    return f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Портфель {model} | TEST | {PHASES[d["phase"]]}</title><style>{style}</style></head>
<body><main><header><div class="eyebrow">Учебный портфель TEST / Шаг {d["step"]} / {model}</div><h1>{NAMES[model]}</h1>
<ol>{line}</ol><div class="balance">Капитал, USD <b>{money(a["nav"])}</b></div>
<div class="bar" aria-hidden="true">{bar}</div><dl>{ledger}</dl></header>
<aside class="{"warning" if d["blocked"] else ""}"><h2>{d["prompt"]}</h2><code>{esc(d["command"])}</code>
<p>{hint} Замените имена файлов и папок своими. Отчет отражает сохраненный этап и не отправляет заявок</p></aside>
<nav>{nav}</nav>{parts}<footer>Вымышленные цены и исполнения. Результат относится к одному учебному шагу. Брокер не подключен</footer>
</main></body></html>\n"""

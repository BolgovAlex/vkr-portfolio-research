"""Разметка автономного экрана из проверенных сценариев."""

from decimal import Decimal
from html import escape
from pathlib import Path


def units(value, scale=1_000_000, digits=6, *, signed=False):
    if value is None:
        return "UNKNOWN"
    sign = "-" if value < 0 else "+" if value > 0 and signed else ""
    whole, fraction = divmod(abs(value), scale)
    suffix = f",{fraction:0{digits}d}" if digits else ""
    return f"{sign}{whole}{suffix}"


def money(value):
    return units(value)


def price(value):
    return units(value, 100, 2)


def shares(value):
    return units(value, 1, 0, signed=True)


def relative(order, quote, mark):
    if not order:
        return "-"
    if quote is None:
        return "UNKNOWN"
    direction = 1 if order > 0 else -1
    basis = Decimal(direction * (quote - mark) * 10_000) / Decimal(mark)
    return f"{basis:+.2f}".replace(".", ",")


def order_result(order, fill):
    if not order:
        return "Нет заявки"
    if fill is None:
        return "UNKNOWN"
    return "Исполнено" if fill else "Отказ по лимиту"


def grid(rows):
    return "".join(
        f'<tr><th scope="row">{escape(label)}</th><td>{escape(a)}</td><td>{escape(b)}</td></tr>'
        for label, (a, b) in rows
    )


def facts(rows):
    return "".join(f"<div><dt>{escape(label)}</dt><dd>{escape(value)}</dd></div>" for label, value in rows)


def claim_total(state):
    return None if state is None else sum(state["claims"].values())


def status_text(case):
    if case["detail"] is None:
        return "Цена поданной заявки отсутствует. Пакет известен, учет закрытия остановлен"
    if case["detail"]["status"] == "UNKNOWN":
        return "Исполнение отражено. Для удерживаемой бумаги отсутствует отметка закрытия"
    if case["key"] == "limit_refusal":
        return "Следующая цена 11,72 USD выше лимита 11,71 USD. Покупка не исполнена"
    if case["key"] == "december_refusal":
        return "Следующая цена 23,16 USD ниже лимита 23,17 USD. Продажа не исполнена"
    if case["key"] == "delayed_right":
        return "Выплата за B в 0,200000 USD еще в требованиях. В январский резерв вошли четыре акции"
    if case["key"] == "current_sale":
        return "Покупка профинансирована остатком открытия. Выручка за B станет отдельным требованием"
    return "Отметки закрытия и движение денег сверены"


def mark_rows(case):
    ticket, later = case["ticket"], case["later"]
    state, detail = case["state"], case["detail"]
    orders = ticket["package"]["submitted"]
    quotes = (later["price_a"], later["price_b"])
    closes = (later["close_a"], later["close_b"])
    fills = detail["filled"] if detail else (None, None)
    marks = ticket["marks"]
    return [
        ("Следующая цена, USD", tuple(map(price, quotes))),
        ("Сдвиг цены, б.п.", tuple(relative(order, quote, mark) for order, quote, mark in zip(orders, quotes, marks))),
        ("Исход заявки", tuple(map(order_result, orders, fills))),
        ("Исполнено, шт", tuple(map(shares, fills))),
        ("Акции на закрытии", tuple(map(str, state["old"])) if state else ("UNKNOWN", "UNKNOWN")),
        ("Отметка закрытия, USD", tuple(map(price, closes))),
    ]


def panel(case, selected):
    ticket, before, state = case["ticket"], case["before"], case["state"]
    detail = case["detail"] or {}
    package = ticket["package"]
    nav_after = detail.get("nav_after")
    status = detail.get("status", "UNKNOWN")
    change = None if nav_after is None else nav_after - ticket["nav_before"]
    has_refusal = status == "OK" and package["submitted"] != detail["filled"]
    status_slug = "unknown" if status == "UNKNOWN" else "refused" if has_refusal else "ok"
    status_label = "UNKNOWN" if status == "UNKNOWN" else "Отказ по лимиту" if has_refusal else "Оценка известна"
    posted_cash = None if state is None else state["cash"]
    posted_claims = claim_total(state)
    reserve_release = None if not detail else package["reserve"] - detail["paid"]
    received = ticket["opening"] - before["cash"]
    expected = [
        ("NAV до решения", money(ticket["nav_before"])),
        ("Переоценка конечных акций", units(detail.get("revaluation"), signed=True)),
        ("Эффект цены исполнения", units(-detail["slippage"] if detail else None, signed=True)),
        ("Комиссия", units(-detail["fee"] if detail else None, signed=True)),
        ("Новые права", units(detail.get("earned"), signed=True)),
        ("NAV на закрытии", money(nav_after)),
    ]
    statement = ("Равенство проверено" if status == "OK" else "Равенство пока непроверяемо")
    if status == "OK":
        equity = nav_after - posted_cash - posted_claims
        equation = f"{money(posted_cash)} + {money(posted_claims)} + {money(equity)} = {money(nav_after)} USD"
        reconciliation = f"{money(ticket['nav_before'])} + ({money(change)}) = {money(nav_after)} USD"
    else:
        equation = "Конечная оценка UNKNOWN"
        reconciliation = "Общий эффект UNKNOWN"
    discovery = "Строка учебной ленты" if case["modified"] is None else "Контрольное изменение учебного входа"
    plan_rows = [
        ("Сигнальная отметка, USD", tuple(map(price, ticket["marks"]))),
        ("Акции до решения", tuple(map(str, ticket["old"]))),
        ("Цель, шт", tuple(map(str, ticket["target"]))),
        ("Подано, шт", tuple(map(shares, package["submitted"]))),
        ("Лимит заявки, USD", tuple(price(limit) if limit else "-" for limit in package["limits"])),
    ]
    plan_money = [
        ("Касса до подтверждения", money(before["cash"])),
        ("Подтверждено к сигналу", money(received)),
        ("Расходуемая касса", money(ticket["opening"])),
        ("Требования к расчету", money(sum(ticket["pending"].values()))),
        ("Лимитный резерв", money(package["reserve"])),
    ]
    post_money = [
        ("Оплачено за покупки", money(detail.get("paid"))),
        ("Неиспользованный резерв", money(reserve_release)),
        ("Выручка к расчету", money(detail.get("sale"))),
        ("Новые права", money(detail.get("earned"))),
        ("Свободная касса", money(posted_cash)),
        ("Все требования к расчету", money(posted_claims)),
    ]
    tabhead = '<thead><tr><th scope="col">Показатель</th><th scope="col">TEST_A</th><th scope="col">TEST_B</th></tr></thead>'
    return f"""
    <section class="case" id="{escape(case['key'])}"{' hidden' if not selected else ''}>
      <div class="period">
        <p>Граница сигнала <strong>{escape(before['as_of'])}</strong><br>
           Месяц учета <strong>{escape(ticket['month'])}</strong> <span>{discovery}</span></p>
        <p class="badge {status_slug}">{status_label}</p>
      </div>
      <div class="phases">
        <article class="card">
          <h2>Пакет на сигнале</h2>
          <table aria-label="Поданный пакет">{tabhead}<tbody>{grid(plan_rows)}</tbody></table>
          <h3>Деньги на сигнале, USD</h3>
          <dl>{facts(plan_money)}</dl>
        </article>
        <article class="card after">
          <h2>Исполнение и закрытие</h2>
          <p class="hint">{escape(status_text(case))}</p>
          <table aria-label="Исполнение и закрытие">{tabhead}<tbody>{grid(mark_rows(case))}</tbody></table>
          <h3>Деньги после исполнения, USD</h3>
          <dl>{facts(post_money)}</dl>
        </article>
      </div>
      <article class="card bridge">
        <div class="bridge-title"><h2>Разложение стоимости, USD</h2><span>{statement}</span></div>
        <dl>{facts(expected)}</dl>
        <div class="equations">
          <span>NAV до + изменение</span><strong>{reconciliation}</strong>
          <span>Касса + требования + акции</span><strong>{equation}</strong>
        </div>
      </article>
    </section>
    """.strip()


def render(cases):
    active = "january"
    options = "\n".join(f'<option value="{escape(case["key"])}"{" selected" if case["key"] == active else ""}>'
                        f'{escape(case["title"])}</option>' for case in cases)
    panels = "\n    ".join(panel(case, case["key"] == active) for case in cases)
    template = Path(__file__).with_name("demo_template.html").read_text(encoding="utf-8")
    return template.replace("{{OPTIONS}}", options).replace("{{PANELS}}", panels)

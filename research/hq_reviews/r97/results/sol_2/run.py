"""Разбор сохраненных учебных журналов R93 и изолированные проводки R97"""

import csv
from collections import defaultdict
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from day import process
from r97_sol_2_checks import SYNTHETIC_IDS, ledger
from r97_sol_2_examples import calendars, examples


BASE = "f62772e1ec45a7e602487dc694c29220471c9a5c"
MODELS = ("H", "B", "M")
MICRO = 1_000_000


def archive_check(condition, key):
    if not condition:
        raise ValueError(f"{key}: несогласованный учебный журнал R93")


def archive_reader(root, calendar, year, model):
    path = root / f"research/hq_reviews/r97/shared/{year}_{model}.json"
    raw = path.read_bytes()
    book = json.loads(raw)
    grid = ledger.Calendar(year, calendar)
    dates, signals = grid.trading[1:], set(grid.signals)
    key = f"{year}/{model}"
    archive_check(book["synthetic"] is True and book["year"] == year and book["model"] == model
                  and len(dates) == 252 and book["through"] == dates[-1], key)
    daily = book["daily"]
    archive_check(tuple(row["date"] for row in daily) == dates, f"{key}/dates")
    orders_by_day = defaultdict(list)
    keys = set()
    for order in book["orders"]:
        when, code = order["date"], order["security_id"]
        order_key = (when, code)
        archive_check(when in dates and code in SYNTHETIC_IDS and order_key not in keys, f"{key}/{order_key}")
        keys.add(order_key)
        orders_by_day[when].append(order)

    before_nav = before_cash = ledger.START_NAV
    before_stock = before_rights = before_sales = before_paid = 0
    rows = []
    for row in daily:
        when = row["date"]
        line = f"{key}/{when}"
        orders = orders_by_day[when]
        amounts = order_amounts(orders, row["signal"], line)
        archive_check(amounts["gross_micro"] == row["gross_micro"]
                      and amounts["fees_micro"] == row["fees_micro"]
                      and amounts["reserve_micro"] == row["reserve_micro"]
                      and (row["signal"] is not None or not orders), f"{line}/orders")
        archive_check(amounts["reserve_micro"] <= before_cash - before_paid
                      and amounts["buy_micro"] <= amounts["reserve_micro"], f"{line}/reserve")

        move, earned, paid = row["price_move_micro"], row["earned_micro"], row["paid_micro"]
        nav, cash, stocks = row["nav_micro"], row["cash_micro"], row["stocks_micro"]
        rights, sales, release, fees = row["rights_micro"], row["sales_micro"], row["released_micro"], row["fees_micro"]
        archive_check(all(type(value) is int and value >= 0
                          for value in (nav, cash, stocks, earned, paid, rights, sales, release, fees))
                      and type(move) is int and row["slip_micro"] == 0, f"{line}/units")
        archive_check(stocks - before_stock == move + amounts["at_close_micro"], f"{line}/stocks")
        archive_check(rights == before_rights + earned - paid, f"{line}/rights")
        archive_check(release <= before_sales and sales == before_sales - release + amounts["sale_micro"], f"{line}/sales")
        archive_check(cash == before_cash + release - amounts["buy_micro"] + paid and cash >= paid, f"{line}/cash")
        archive_check(nav == cash + stocks + rights + sales and nav - before_nav == move + earned - fees, f"{line}/nav")

        free_cash = cash - paid
        gap = (nav - stocks) - free_cash
        archive_check(gap == rights + sales + paid, f"{line}/free_cash")
        rows.append(dict(year=year, model=model, date=when, is_signal=int(when in signals),
                         nav_micro=nav, delta_nav_micro=nav - before_nav, stocks_micro=stocks,
                         price_move_micro=move, earned_micro=earned, paid_micro=paid, fees_micro=fees, slip_micro=0,
                         released_micro=release, rights_micro=rights, sales_micro=sales, cash_micro=cash,
                         nav_net_of_stocks_micro=nav - stocks, free_cash_micro=free_cash, cash_gap_micro=gap))

        before_nav, before_cash, before_stock = nav, cash, stocks
        before_rights, before_sales, before_paid = rights, sales, paid

    max_gap = max(rows, key=lambda row: row["cash_gap_micro"])
    signal_rows = [row for row in rows if row["is_signal"]]
    max_signal_gap = max(signal_rows, key=lambda row: row["cash_gap_micro"])
    last = rows[-1]
    return rows, dict(
        year=year, model=model, first_close=rows[0]["date"], through=last["date"], closes=len(rows),
        initial_nav_micro=ledger.START_NAV, end_nav_micro=last["nav_micro"],
        delta_nav_micro=last["nav_micro"] - ledger.START_NAV,
        **{name: sum(row[name] for row in rows) for name in
           ("price_move_micro", "earned_micro", "paid_micro", "fees_micro", "released_micro", "slip_micro")},
        cash_gap_days=sum(row["cash_gap_micro"] > 0 for row in rows),
        max_gap_date=max_gap["date"], max_gap_micro=max_gap["cash_gap_micro"],
        max_gap_rights_micro=max_gap["rights_micro"], max_gap_sales_micro=max_gap["sales_micro"],
        max_gap_paid_micro=max_gap["paid_micro"],
        signal_gap_days=sum(row["cash_gap_micro"] > 0 for row in signal_rows),
        max_signal_gap_date=max_signal_gap["date"] if max_signal_gap["cash_gap_micro"] else None,
        max_signal_gap_micro=max_signal_gap["cash_gap_micro"],
        input_sha256=sha256(raw).hexdigest(),
    )


def order_amounts(orders, signal, line):
    """Суммы по уже записанным количествам R93, без исполнения"""
    gross = fees = reserve = buy = sale = at_close = 0
    for order in orders:
        price, qty, commission = order["price_cents"], order["filled"], order["fee_micro"]
        change, limit = order["order_change"], order["limit_cents"]
        archive_check(all(type(value) is int for value in (price, qty, commission, change, limit))
                      and price > 0 and limit > 0 and change != 0 and qty in (0, change)
                      and price == order["close_cents"] and order["signal"] == signal
                      and commission == ledger.FEE_BP * abs(qty) * price, f"{line}/orders/{order['security_id']}")
        nominal = abs(qty) * price * ledger.CENT
        gross += nominal
        fees += commission
        reserve += max(change, 0) * limit * (ledger.CENT + ledger.FEE_BP)
        at_close += qty * price * ledger.CENT
        if qty > 0:
            buy += nominal + commission
        elif qty < 0:
            sale += nominal - commission
    return dict(gross_micro=gross, fees_micro=fees, reserve_micro=reserve, buy_micro=buy,
                sale_micro=sale, at_close_micro=at_close)


def total(rows):
    return sum(row["amount_micro"] for row in rows)


def isolate(name, request, answer):
    before = request["account"]
    after = answer.get("account")
    end = after or {}
    fill = next(iter(request["close"]["fills"]), {})
    close_marks = request["close"]["prices_cents"]
    decomposition = answer.get("decomposition", {})
    decision = answer.get("decision_account")
    issue = next(iter(answer.get("issues", [])), {})
    return dict(
        example=name, status=answer["status"], date=request["date"], year=request["year"],
        mark_cents=next(iter(close_marks.values()), None), price_cents=fill.get("price_cents"), filled=fill.get("filled"),
        nav_before_micro=before["nav_micro"], nav_after_micro=end.get("nav_micro"),
        delta_nav_micro=None if after is None else end["nav_micro"] - before["nav_micro"],
        cash_before_micro=before["cash_micro"], cash_after_micro=end.get("cash_micro"),
        decision_cash_micro=decision["cash_micro"] if decision is not None else None,
        rights_before_micro=total(before["rights"]), rights_after_micro=total(end["rights"]) if after else None,
        sales_before_micro=total(before["unsettled"]), sales_after_micro=total(end["unsettled"]) if after else None,
        price_move_micro=decomposition.get("price_move_micro"), earned_micro=decomposition.get("earned_micro"),
        paid_micro=decomposition.get("paid_micro"), fees_micro=answer.get("fees_micro"), slip_micro=answer.get("slip_micro"),
        reserve_micro=request["reserve_micro"], buy_with_fee_micro=decomposition.get("buy_with_fee_micro"),
        released_micro=answer.get("released_micro"), sale_release=fill.get("release"),
        blocks_next_signal=bool(answer.get("failed_exits")) if after else None,
        issue_key=issue.get("key"), issue_reason=issue.get("reason"),
    )


def usd(micro, places=6):
    return f"{Decimal(micro) / MICRO:,.{places}f}".replace(",", " ").replace(".", ",")


def chapter(annual, isolated):
    buy = isolated["buy"]
    sale = isolated["sell_and_payment"]
    pay = isolated["payment_at_signal"]
    pending = isolated["refused_required_sale"]
    largest = max(annual, key=lambda row: row["max_gap_micro"])
    largest_signal = max(annual, key=lambda row: row["max_signal_gap_micro"])
    table = "\n".join(
        f"| {r['year']} | {r['model']} | {usd(r['price_move_micro'])} | {usd(r['earned_micro'])} | "
        f"{usd(r['fees_micro'])} | {usd(r['delta_nav_micro'])} | {usd(r['max_gap_micro'])} ({r['max_gap_date']}) |"
        for r in annual
    )
    return f"""### Цена сделки, оценка позиции и доступные деньги

Для сделок с подписанным количеством $q$ проводка использует цену исполнения $P$, стоимость остатка определяется отметкой закрытия $C$. Изменение NAV между закрытиями равно переоценке **входящих** количеств по изменению $C$ плюс новые права минус комиссии и ценовой расход $\\sum q(P-C)$. Слагаемые приведены к микро-USD. При неблагоприятном движении расход положителен и у покупки, и у продажи. Поступление выручки и погашение права меняют состав активов счета. Доход от права относится к дате начисления

Покупка 100 акций на вымышленном счете при $C$ = 10,00 USD и $P$ = 10,01 USD в точности касается лимита. Оплата с комиссией составляет {usd(buy['buy_with_fee_micro'], 4)} USD, столько же было зарезервировано. Касса снижается до {usd(buy['cash_after_micro'], 4)} USD, позиция стоит 1 000 USD, требования и продажи к расчету равны нулю. NAV снижается на {usd(-buy['delta_nav_micro'], 4)} USD, включая {usd(buy['slip_micro'], 2)} USD ценового расхода и {usd(buy['fees_micro'], 4)} USD комиссии

При продаже 100 входящих акций с прежней отметкой 10,00 USD новая отметка 10,02 USD дает переоценку +{usd(sale['price_move_micro'], 2)} USD. Цена исполнения равна лимиту 10,00 USD. Ценовой расход составляет {usd(sale['slip_micro'], 2)} USD, комиссия {usd(sale['fees_micro'], 2)} USD. На старый остаток начислено право 5 USD, ранее начисленное право 12 USD погашается на закрытии. Касса растет с {usd(sale['cash_before_micro'], 2)} до {usd(sale['cash_after_micro'], 2)} USD, требования уменьшаются с 12 до 5 USD, возникает {usd(sale['sales_after_micro'], 2)} USD выручки к расчету. Она доступна с открытия {sale['sale_release']}, NAV растет на {usd(sale['delta_nav_micro'], 2)} USD. При лимите 10,01 USD та же цена P оставляет акции на счете, выручка и расход сделки равны нулю, NAV меняется на {usd(pending['delta_nav_micro'], 2)} USD от переоценки и права. Следующее решение блокируется

Если погашение 12 USD приходится на закрытие даты сигнала, касса закрытия равна {usd(pay['cash_after_micro'], 2)} USD, для решения доступны {usd(pay['decision_cash_micro'], 2)} USD. До открытия следующей сессии сумма включается в NAV на сигнале как денежное требование

#### Разложение по сохраненным учебным журналам R93

Каждый из двух календарей начинается со 100 000 USD и 252 раза переоценивает отдельный счет. Здесь цены сделок равны отметкам, прямой ценовой расход равен нулю. Все суммы в таблице в USD

| Год | Книга | Переоценка | Начисления | Комиссии | Изменение NAV | Максимум разрыва кассы |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{table}

Разрыв кассы равен NAV за вычетом акций и свободных денег. Его дают непогашенные права, выручка к расчету и выплаты текущего закрытия, еще недоступные для решения. Максимум за шесть журналов составил {usd(largest['max_gap_micro'], 6)} USD у {largest['model']} {largest['max_gap_date']}. Из этой суммы {usd(largest['max_gap_sales_micro'], 6)} USD приходилось на выручку к расчету, {usd(largest['max_gap_rights_micro'], 6)} USD на открытые права и {usd(largest['max_gap_paid_micro'], 6)} USD на выплаты текущего закрытия. На датах сигналов наибольшая разность составила {usd(largest_signal['max_signal_gap_micro'], 6)} USD у {largest_signal['model']} {largest_signal['max_signal_gap_date']}

Числа покупки, продажи и платежа относятся к изолированным учебным примерам. Годовые суммы и разрывы кассы получены статической сверкой уже сохраненных условных счетов R93. Перенос изменения кассы в последующие решения R97 остается UNKNOWN до совместной сборки. Рыночное исполнение и годовой рыночный риск вне области сравнения
"""


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, output):
    tape = calendars(root)
    annual, daily, isolated = [], [], []
    for year in ledger.YEARS:
        for model in MODELS:
            rows, summary = archive_reader(root, tape[year], year, model)
            daily.extend(rows)
            annual.append(summary)
        for name, request in examples(year, tape[year]).items():
            isolated.append(isolate(name, request, process(request)))
    examples_2019 = {row["example"]: row for row in isolated if row["year"] == "2019"}
    summary = dict(
        base_sha=BASE, role="sol_2", archive_status="OK", archive_closes=len(daily),
        annual=annual, examples=isolated,
        adaptive={"status": "UNKNOWN", "issues": [{"key": "r97/path", "reason": "Совместная сборка у штаба"}]},
        market={"status": "STOP", "issues": [{"key": "admission", "reason": "Разрешены только учебные входы"}]},
    )
    output.mkdir(parents=True)
    write_csv(output / "archive_daily_cash.csv", daily)
    write_csv(output / "archive_annual.csv", annual)
    write_csv(output / "isolated_day.csv", isolated)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(chapter(annual, examples_2019), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]), Path(sys.argv[2]))

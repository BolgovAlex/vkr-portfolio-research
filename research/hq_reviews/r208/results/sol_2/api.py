from collections import Counter, defaultdict
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r208 import feed


BALANCES = ("cash", "pending", "rights", "equity")
PARTS = ("movement", "gap", "earned", "fee", "net")
FEE_BP = 3
UNKNOWN = "UNKNOWN"


def _sum_known(values):
    total = 0
    for value in values:
        if value is None:
            return None
        total += value
    return total


def _value(shares, price):
    return 0 if shares == 0 else shares * price if price is not None else None


def _day_asset(row, execution_day):
    h, l, sent, q, fee, earned, paid = (
        row[k] for k in ("h", "l", "sent", "q", "fee", "earned", "paid")
    )
    m, p, v = (row[k] for k in ("m", "p", "v"))
    feed.require(
        all(type(x) is int for x in (h, l, sent, q, fee, earned, paid))
        and min(h, l, fee, earned, paid) >= 0 and h + q == l and min(0, sent) <= q <= max(0, sent),
        "количество или денежная статья выпуска",
    )
    feed.require(execution_day or not (q or sent), "приказ вне сессии исполнения")
    feed.require(all(x is None or (type(x) is int and x > 0) for x in (m, p, v)), "отметка")
    if q == 0:
        feed.require(p is None and fee == 0, "комиссия или цена без исполнения")
    elif p is not None:
        feed.require(fee * 10_000 == abs(q) * p * FEE_BP, "комиссия исполнения")

    opening, closing, traded = _value(h, m), _value(l, v), _value(q, p)
    movement = _value(l, v - m if v is not None and m is not None else None)
    gap = _value(q, p - m if p is not None and m is not None else None)
    net = closing - opening - traded + earned - fee if None not in (opening, closing, traded) else None
    if movement is not None and gap is not None:
        feed.require(net == movement - gap + earned - fee, "чистый вклад выпуска")
    return {
        "movement": movement, "gap": gap, "earned": earned, "fee": fee, "net": net, "paid": paid,
        "equity_open": opening, "equity_end": closing,
        "buy_debit": (None if traded is None else traded + fee) if q > 0 else 0,
        "sale_net": (None if traded is None else -traded - fee) if q < 0 else 0,
    }


def _events(events, assets, field):
    amounts = Counter()
    for event in events:
        key, amount = event["security_id"], event["amount_micro"]
        feed.require(key in assets and type(amount) is int and amount >= 0, "событие по выпуску")
        amounts[key] += amount
    feed.require(all(row[field] == amounts[key] for key, row in assets.items()), "сумма событий по выпуску")
    return {"count": len(events), "zero": sum(e["amount_micro"] == 0 for e in events)}


def _account(c, rows, parts):
    opening, closing = c["opening"], c
    for state in (opening, closing):
        feed.require(
            all(type(state[k]) is int for k in (*BALANCES, "nav"))
            and state["nav"] == sum(state[k] for k in BALANCES),
            "состав NAV",
        )
    for field, state in (("equity_open", opening), ("equity_end", closing)):
        equity = _sum_known(r[field] for r in rows.values())
        if equity is not None:
            feed.require(equity == state["equity"], "оценка позиций")

    buy = _sum_known(r["buy_debit"] for r in rows.values())
    sale = _sum_known(r["sale_net"] for r in rows.values())
    paid = sum(r["paid"] for r in rows.values())
    settled, buy_debit, cash_change = (c[key] for key in ("settled_sales_net", "buy_debit", "cash_change"))
    feed.require(
        all(type(c[key]) is int for key in ("earned", "fee", "price_change", "paid_net",
                                           "settled_sales_net", "buy_debit", "cash_change"))
        and min(settled, buy_debit) >= 0 and paid == c["paid_net"]
        and parts["earned"] == c["earned"] and parts["fee"] == c["fee"],
        "дневные итоги проводок",
    )
    if buy is not None:
        feed.require(buy == buy_debit, "списание покупок")
    if sale is not None:
        feed.require(closing["pending"] - opening["pending"] == sale - settled, "продажи к расчету")
    movement, gap = parts["movement"], parts["gap"]
    if movement is not None and gap is not None:
        feed.require(movement - gap == c["price_change"], "ценовая часть NAV")
    feed.require(closing["rights"] - opening["rights"] == parts["earned"] - paid, "невыплаченные права")
    feed.require(
        closing["cash"] - opening["cash"] == cash_change == paid + settled - buy_debit,
        "движение свободной кассы",
    )
    start, final = opening["nav"], closing["nav"]
    if parts["net"] is not None:
        feed.require(final - start == parts["net"], "сверка NAV")
    return {
        "start": start, "final": final, "nav_change": final - start,
        "balances": {k: {"open": opening[k], "end": closing[k]} for k in BALANCES},
        "cash_change": cash_change, "buy_debit": buy_debit, "sale_net": sale,
        "paid_net": paid, "settled_sales_net": settled,
    }


def daily(c):
    """Дневной вклад выпусков, сверка NAV и переходы между статьями счета"""
    date, previous, signal, trading = (c[k] for k in ("date", "previous", "signal", "execution_day"))
    feed.require(type(trading) is bool and previous < date and (not trading or signal < date), "порядок дат")
    phase = feed.LATE if date >= feed.FIRST_SCENARIO else feed.EARLY
    feed.require(c["phase"] == phase and c["id"] == f"{c['book']}/{date}", "ключ или фаза")
    assets = c["assets"]
    rows = {k: _day_asset(row, trading) for k, row in sorted(assets.items())}
    accruals = _events(c["accruals"], rows, "earned")
    payments = _events(c["payments"], rows, "paid")
    after_exit = [
        {"security": e["security_id"], "origin": e["origin"], "planned": e["planned"], "amount": e["amount_micro"]}
        for e in c["payments"]
        if assets[e["security_id"]]["h"] == assets[e["security_id"]]["l"] == 0
    ]
    parts = {k: _sum_known(r[k] for r in rows.values()) for k in PARTS}
    account = _account(c, rows, parts)
    return {
        "id": c["id"], "book": c["book"], "date": date, "previous": previous, "signal": signal,
        "phase": phase, "execution_day": trading,
        **account, **parts,
        "status": "PASS" if all(value is not None for value in parts.values()) else UNKNOWN,
        "assets": {k: {field: r[field] for field in PARTS} for k, r in rows.items()},
        "accrual_events": accruals, "payment_events": payments, "payments_after_exit": after_exit,
    }


def _usd(value):
    if value is None:
        return UNKNOWN
    amount = f"{Decimal(value) / feed.USD:,.6f}".rstrip("0").rstrip(".")
    return amount.replace(",", " ").replace(".", ",") + " USD"


def render(result):
    """Ведомость одной даты с крупнейшими вкладами и расчетами"""
    r = result
    kind = "сессия исполнения" if r["execution_day"] else "день без сделок"
    b = r["balances"]
    lines = [
        f"{r['book']}, {r['date']} - {kind}, {r['phase']}",
        f"NAV {_usd(r['start'])} → {_usd(r['final'])}, изменение {_usd(r['nav_change'])}",
        f"Переоценка конечных акций {_usd(r['movement'])}, отклонение цены исполнения {_usd(r['gap'])}, "
        f"начисления {_usd(r['earned'])}, комиссия {_usd(r['fee'])}, чистый вклад {_usd(r['net'])}",
        f"Акции {_usd(b['equity']['open'])} → {_usd(b['equity']['end'])}",
        f"Касса {_usd(b['cash']['open'])} → {_usd(b['cash']['end'])}, изменение {_usd(r['cash_change'])}. "
        f"Списано за покупки {_usd(r['buy_debit'])}, получено выплат {_usd(r['paid_net'])}, "
        f"зачислено от продаж {_usd(r['settled_sales_net'])}",
        f"Продажи к расчету {_usd(b['pending']['open'])} → {_usd(b['pending']['end'])}, "
        f"новая выручка {_usd(r['sale_net'])}",
        f"Невыплаченные права {_usd(b['rights']['open'])} → {_usd(b['rights']['end'])}, "
        f"записей о начислении {r['accrual_events']['count']}, о выплате {r['payment_events']['count']}",
    ]
    ranked = sorted(
        ((k, x) for k, x in r["assets"].items() if x["net"] is not None and x["net"] != 0),
        key=lambda item: (-abs(item[1]["net"]), item[0]),
    )
    for key, asset in ranked[:3]:
        lines.append(
            f"{key} - чистый вклад {_usd(asset['net'])}, переоценка {_usd(asset['movement'])}, "
            f"отклонение исполнения {_usd(asset['gap'])}, начислено {_usd(asset['earned'])}, "
            f"комиссия {_usd(asset['fee'])}"
        )
    for event in r["payments_after_exit"]:
        lines.append(
            f"{event['security']} - выплата после выхода {_usd(event['amount'])}, "
            f"начисление {event['origin']}, плановая дата {event['planned']}"
        )
    if r["status"] == UNKNOWN:
        lines.append("Сверка вкладов UNKNOWN из-за недостающей отметки")
    return "\n".join(lines)


def _totals(rows):
    return {"days": len(rows), **{k: _sum_known(r[k] for r in rows) for k in PARTS}}


def _window(rows):
    opening, closing = rows[0]["start"], rows[-1]["final"]
    totals = _totals(rows)
    if totals["net"] is not None:
        feed.require(closing - opening == totals["net"], "сверка окна")
    return {
        **totals, "opening": opening, "closing": closing, "change": closing - opening,
        "execution": _totals([r for r in rows if r["execution_day"]]),
        "ordinary": _totals([r for r in rows if not r["execution_day"]]),
    }


def _windows(rows):
    return {w: _window([r for r in rows if w == feed.ALL or r["phase"] == w]) for w in feed.WINDOWS}


def _difference(left, right):
    feed.require(
        all(left[k] == right[k] for k in ("previous", "date", "phase", "execution_day")),
        "календарь пары",
    )
    return {
        "date": left["date"], "phase": left["phase"], "execution_day": left["execution_day"],
        "start": left["start"] - right["start"], "final": left["final"] - right["final"],
        **{k: left[k] - right[k] if None not in (left[k], right[k]) else None for k in PARTS},
    }


def study():
    cases, by_book, by_date = {}, defaultdict(list), defaultdict(dict)
    marks = {}
    for c in feed.cases():
        result = daily(c)
        book, date = c["book"], c["date"]
        if by_book[book]:
            last = by_book[book][-1]
            feed.require(
                c["previous"] == last["date"] and result["start"] == last["final"]
                and all(result["balances"][k]["open"] == last["balances"][k]["end"] for k in BALANCES),
                "перенос счета",
            )
        for security, row in c["assets"].items():
            for field in ("m", "v"):
                value = row[field]
                if value is not None:
                    key = date, security, field
                    feed.require(value == marks.setdefault(key, value), "отметка выпуска между книгами")
        feed.require(book not in by_date[date], "повтор дня книги")
        cases[c["id"]] = result
        by_book[book].append(result)
        by_date[date][book] = result
    feed.require(all(set(rows) == set(feed.BOOKS) for rows in by_date.values()), "календарь книг")
    comparisons = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        comparisons[pair] = [_difference(rows[left], rows[right]) for _, rows in sorted(by_date.items())]
    return {
        "cases": cases,
        "summary": {
            "days": len(cases), "asset_rows": sum(len(r["assets"]) for r in cases.values()),
            "by_book": {book: _windows(rows) for book, rows in sorted(by_book.items())},
            "by_pair": {pair: _windows(rows) for pair, rows in comparisons.items()},
            "bh_by_date": {r["date"]: r for r in comparisons["B-H"]},
        },
    }

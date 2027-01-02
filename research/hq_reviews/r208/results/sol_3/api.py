"""Денежный учет дневных состояний и перенос требований R67"""

from collections import Counter
from pathlib import Path
import sys


reviews = str(Path(__file__).resolve().parents[3])
if reviews not in sys.path:
    sys.path.insert(0, reviews)

from r208 import feed


PASS, UNKNOWN = "PASS", "UNKNOWN"
BALANCE = ("cash", "pending", "rights", "equity", "nav")
FLOWS = ("earned", "paid", "sale_net", "settled", "buy_debit")


def _int(row, key):
    value = row.get(key)
    if value is None:
        raise ValueError("UNKNOWN не хватает денежной записи")
    feed.require(type(value) is int, "единицы денежной записи")
    return value


def _events(rows, date, is_accrual):
    by_asset = Counter()
    zero = 0
    for event in rows:
        issuer, origin, planned = (event[k] for k in ("security_id", "origin", "planned"))
        amount = _int(event, "amount_micro")
        feed.require(
            all(type(value) is str and value for value in (issuer, origin, planned))
            and origin <= date and origin <= planned and (not is_accrual or origin == date)
            and amount >= 0,
            "дата или сумма права",
        )
        by_asset[issuer] += amount
        zero += amount == 0
    return by_asset, zero


def _balances(c):
    opening = {key: _int(c["opening"], key) for key in BALANCE}
    end = {key: _int(c, key) for key in BALANCE}
    for balances in (opening, end):
        feed.require(
            min(balances.values()) >= 0
            and balances["nav"] == sum(balances[key] for key in BALANCE if key != "nav"),
            "состав капитала",
        )
    return opening, end


def ledger(c):
    """Сверяет денежный переход одной сессии по исполнению и событиям"""
    feed.require(type(c) is dict, "формат дня")
    result = dict.fromkeys((
        "earned", "paid", "rights_open", "rights_end", "sale_net", "settled",
        "pending_end", "cash_end", "buy_debit",
    ))
    try:
        feed.require(c["previous"] < c["date"], "порядок дат")
        opening, end = _balances(c)
        earned, paid = _int(c, "earned"), _int(c, "paid_net")
        settled, buy_debit = _int(c, "settled_sales_net"), _int(c, "buy_debit")
        result.update(
            earned=earned, paid=paid, settled=settled, buy_debit=buy_debit,
            rights_open=opening["rights"], rights_end=end["rights"],
            pending_end=end["pending"], cash_end=end["cash"],
        )
        accrual_rows, payment_rows, assets = (c.get(key) for key in ("accruals", "payments", "assets"))
        if accrual_rows is None or payment_rows is None or assets is None:
            raise ValueError("UNKNOWN нет подтверждения событий дня")
        accruals, zero_accruals = _events(accrual_rows, c["date"], True)
        payments, zero_payments = _events(payment_rows, c["date"], False)
        feed.require(accruals.keys() <= assets.keys() and payments.keys() <= assets.keys(), "выпуск права")
        sale_net = debit = fee_total = 0
        for key, asset in assets.items():
            qty, fee = _int(asset, "q"), _int(asset, "fee")
            held, left = _int(asset, "h"), _int(asset, "l")
            feed.require(
                held >= 0 and left >= 0 and left == held + qty and fee >= 0
                and _int(asset, "earned") == accruals[key] and _int(asset, "paid") == payments[key],
                "количество или денежный вклад выпуска",
            )
            if qty == 0:
                feed.require(fee == 0 and asset.get("p") is None, "проводка без сделки")
                continue
            price = _int(asset, "p")
            feed.require(price > 0, "цена исполнения")
            fee_total += fee
            if qty > 0:
                debit += qty * price + fee
            else:
                net_sale = -qty * price - fee
                feed.require(net_sale >= 0, "чистая выручка")
                sale_net += net_sale

        change = -debit + settled + paid
        nav_change = end["nav"] - opening["nav"]
        equity_change = end["equity"] - opening["equity"]
        feed.require(
            settled >= 0 and earned == sum(accruals.values()) and paid == sum(payments.values())
            and debit == buy_debit and fee_total == _int(c, "fee")
            and change == _int(c, "cash_change") == end["cash"] - opening["cash"]
            and end["rights"] == opening["rights"] + earned - paid
            and end["pending"] == opening["pending"] + sale_net - settled
            and nav_change == equity_change + sale_net - debit + earned,
            "дневное денежное равенство",
        )
        return dict(
            result,
            status=PASS,
            sale_net=sale_net,
            cash_change=change,
            equity_change=equity_change,
            nav_change=nav_change,
            zero_accruals=zero_accruals,
            zero_payments=zero_payments,
        )
    except KeyError:
        return dict(result, status=UNKNOWN, reason="не хватает поля дневной сверки")
    except ValueError as exc:
        status, _, reason = str(exc).partition(" ")
        if status != UNKNOWN:
            raise
        return dict(result, status=status, reason=reason)


def _origin(event):
    return "/".join(event[key] for key in ("security_id", "origin", "planned"))


def _outstanding(links):
    return {key: row["balance"] for key, row in links.items() if row["balance"] or not row["payments"]}


def _link_rights(days):
    feed.require(days[0]["opening"]["rights"] == 0, "нет источников начальных прав")
    links, exits = {}, {}
    at_boundary = None
    cross = []
    example = None
    after_exit = 0
    for c in days:
        date = c["date"]
        if date == feed.FIRST_SCENARIO:
            at_boundary = _outstanding(links)
        feed.require(sum(link["balance"] for link in links.values()) == c["opening"]["rights"], "права на входе")
        for sec, row in c["assets"].items():
            if row["h"] > 0 and row["l"] == 0 and row["q"] < 0:
                exits[sec] = date
        for event in c["accruals"]:
            key = _origin(event)
            link = links.setdefault(key, dict(earned=0, balance=0, accrual_rows=0, zero_accrual_rows=0, payments=[]))
            value = event["amount_micro"]
            link["earned"] += value
            link["balance"] += value
            link["accrual_rows"] += 1
            link["zero_accrual_rows"] += value == 0
        for event in c["payments"]:
            key = _origin(event)
            value = event["amount_micro"]
            feed.require(key in links and value <= links[key]["balance"], "платеж без достаточного права")
            links[key]["balance"] -= value
            links[key]["payments"].append({"date": date, "amount": value})
            if event["origin"] < feed.FIRST_SCENARIO <= date:
                cross.append({"key": key, "date": date, "amount": value})
            issuer = event["security_id"]
            exit_date = exits.get(issuer)
            asset = c["assets"][issuer]
            if value > 0 and exit_date and event["origin"] <= exit_date < date and asset["h"] == asset["l"] == 0:
                after_exit += 1
                if example is None:
                    example = {"key": key, "exit": exit_date, "paid_on": date, "amount": value}
        feed.require(sum(link["balance"] for link in links.values()) == c["rights"], "права на закрытии")
    feed.require(at_boundary is not None, "нет границы фаз")
    return {
        "by_origin": links,
        "at_scenario_start": at_boundary,
        "cross_window": {
            "payments": len(cross),
            "zeros": sum(row["amount"] == 0 for row in cross),
            "paid": sum(row["amount"] for row in cross),
            "records": cross,
        },
        "at_path_end": _outstanding(links),
        "after_exit_payments": after_exit,
        "after_exit_example": example,
    }


def _window(days, info):
    opening = days[0]["opening"]
    end = {key: days[-1][key] for key in BALANCE}
    flows = {key: sum(info[day["id"]][key] for day in days) for key in FLOWS}
    change = {key: end[key] - opening[key] for key in BALANCE}
    feed.require(
        change["cash"] == -flows["buy_debit"] + flows["paid"] + flows["settled"]
        and change["rights"] == flows["earned"] - flows["paid"]
        and change["pending"] == flows["sale_net"] - flows["settled"]
        and change["nav"] == change["equity"] + flows["sale_net"] - flows["buy_debit"] + flows["earned"],
        "баланс периода",
    )
    return {
        "sessions": len(days),
        "first": days[0]["date"],
        "last": days[-1]["date"],
        "opening": opening.copy(),
        "end": end,
        "change": change,
        "flows": flows,
        "zero_accruals": sum(info[day["id"]]["zero_accruals"] for day in days),
        "zero_payments": sum(info[day["id"]]["zero_payments"] for day in days),
    }


def _sign(amount):
    return "POS" if amount > 0 else "NEG" if amount < 0 else "ZERO"


def _error_case(change, end, error):
    return {
        "error": error,
        "wrong_change": change + error,
        "wrong_end_spread": end + error,
        "change_sign_changed": _sign(change) != _sign(change + error),
        "end_sign_changed": _sign(end) != _sign(end + error),
    }


def _pair(left, right):
    def difference(section, keys):
        return {key: left[section][key] - right[section][key] for key in keys}

    changes = difference("change", BALANCE)
    flows = difference("flows", FLOWS)
    start_spread = left["opening"]["nav"] - right["opening"]["nav"]
    end_spread = left["end"]["nav"] - right["end"]["nav"]
    change = changes["nav"]
    return {
        "start_spread": start_spread,
        "end_spread": end_spread,
        "net": change,
        "sign": _sign(change),
        "balance_changes": changes,
        "flows": flows,
        "paid_instead_of_earned": _error_case(change, end_spread, flows["paid"] - flows["earned"]),
        "paid_twice": _error_case(change, end_spread, flows["paid"]),
    }


def study():
    records = list(feed.cases())
    cases = {c["id"]: ledger(c) for c in records}
    feed.require(len(cases) == len(records), "повтор дневного ключа")
    books = {book: [c for c in records if c["book"] == book] for book in feed.BOOKS}
    timeline = [(c["previous"], c["date"], c["phase"]) for c in books[feed.BOOKS[0]]]
    for days in books.values():
        calendar = [(c["previous"], c["date"], c["phase"]) for c in days]
        feed.require(len(days) == 252 and calendar == timeline, "общий календарь")
        feed.require(
            all(c["phase"] == (feed.EARLY if c["date"] < feed.FIRST_SCENARIO else feed.LATE) for c in days)
            and all(a["date"] == b["previous"] and all(a[k] == b["opening"][k] for k in BALANCE)
                    for a, b in zip(days, days[1:])),
            "перенос счета",
        )
    failed = [key for key, row in cases.items() if row["status"] != PASS]
    if failed:
        return {"cases": cases, "summary": {"status": UNKNOWN, "unverified_days": failed}}

    links = {book: _link_rights(days) for book, days in books.items()}
    windows = {
        window: {
            book: _window([c for c in days if window in (c["phase"], feed.ALL)], cases)
            for book, days in books.items()
        }
        for window in feed.WINDOWS
    }
    pairs = {}
    for pair in feed.PAIRS:
        left, right = pair.split("-")
        pairs[pair] = {window: _pair(group[left], group[right]) for window, group in windows.items()}
    return {
        "cases": cases,
        "summary": {"status": PASS, "windows": windows, "pairs": pairs, "rights_links": links},
    }

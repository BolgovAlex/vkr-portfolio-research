"""Построение строк R97 из входящих позиций с независимой сверкой денег"""

import sys
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1] / "r93/acceptance"))
from first import check_first
from reconcile import CENT, START, amounts, check, funded, indexed, limit_price, lots

sys.path.pop(0)


def price(c, qty):
    """Проверка сдвига через целую часть точной непрерывной цены"""
    return -(-1001 * c // 1000) if qty > 0 else 999 * c // 1000


def packet(case, model, step, account, posted, initial, proofs):
    day, s = step["date"], step["signal"]
    month = case["signals"][s]
    marks = month["marks_cents"]
    stock = account["stock"]
    ans = step["decision"]
    check((ans is not None) == (month["next_session"] == day), day, "signal")
    if ans is None:
        check(not step["orders"] and not step["reserve_micro"], day)
        return [], {}
    check(s == account["date"] and account["marks_cents"] == {i: marks[i] for i in stock}, s)
    nav = account["nav_micro"]
    rows = []
    if s == initial["date"]:
        delta = check_first(case, model, s, initial, ans, dict(first=[], lots=rows))
    else:
        delta = lots(case["year"], model, s, month, stock, nav, ans, rows)
    sent, reserve = funded(delta, account["cash_micro"], posted, marks)
    check(reserve == step["reserve_micro"], s, "reserve")
    for mode, r in sorted(ans["proof"].items()):
        capital = str(Fraction(r["capital"] if "capital" in r else r["A"]))
        proofs.append(
            dict(
                year=case["year"],
                model=model,
                signal=s,
                mode=mode,
                capital=capital,
                request_sha256=ans["request_sha256"],
            )
        )
        if mode == "once/exact":
            for item in rows:
                i = item["security_id"]
                del item["year"], item["model"]
                item.update(
                    date=day, submitted=sent[i], mark_cents=marks[i], nav_micro=nav, capital=capital
                )
    return rows, {i: q for i, q in sent.items() if q}


def project(case, grid, path, proofs):
    year, model = case["year"], path["model"]
    sessions = [r["date"] for r in grid if r["trading"] == "1"]
    settle = [r["date"] for r in grid if r["settlement"] == "1"]
    initial = path["initial"]
    check(path["calendar"] == grid and path["year"] == year and model in ("H", "B", "M"), year, model)
    check(
        initial
        == dict(
            model=model,
            date=sessions[0],
            nav_micro=START,
            cash_micro=START,
            stock={},
            marks_cents={},
            rights=[],
            unsettled=[],
        ),
        year,
        model,
    )
    n = len(path["days"])
    check(
        0 <= n <= 252 == len(sessions) - 1 and path["status"] in ("OK", "STOP", "UNKNOWN"), year, model, n
    )
    check(
        (path["status"] == "OK" and n == 252 and not path["issues"])
        or (path["status"] != "OK" and bool(path["issues"])),
        year,
        model,
        "limit",
    )
    acct = initial
    posted = 0
    due, claims, orders, targets, daily = [], [], [], [], []
    failed = set()
    for t, step in zip(sessions[1 : n + 1], path["days"], strict=True):
        s = step["signal"]
        obs = case["sessions"][t]
        check(step["date"] == t and step["observation"] == obs and obs["signal"] == s, t)
        check(not (failed and step["decision"]), t, "required exit")
        rows, sent = packet(case, model, step, acct, posted, initial, proofs)
        stock = acct["stock"].copy()
        c = obs["prices_cents"]
        close = step["close"]
        check(close["prices_cents"] == {i: c[i] for i in stock.keys() | sent.keys()}, t)
        move = sum(q * (c[i] - acct["marks_cents"][i]) * CENT for i, q in stock.items())
        events = []
        for e in obs["events"]:
            i = e["security_id"]
            rate = Fraction(e["cash_usd"]) * 1_000_000
            check(e["kind"] == "dividends" and rate.denominator == 1, t, i)
            if i in stock:
                events.append(
                    dict(security_id=i, origin=t, amount_micro=stock[i] * int(rate), planned=e["scheduled"])
                )
        claims.extend(events)
        new = [r for r in acct["rights"] + events if r["planned"] > t]
        paid = [r for r in acct["rights"] + events if r["planned"] <= t]
        actions = step["actions"]
        for name, val in (("rights", new), ("earned", events), ("paid", paid)):
            check(indexed(actions[name]) == indexed(val), name, t)
        earned, posted = amounts(events), amounts(paid)
        check((earned, posted) == (actions["earned_micro"], actions["paid_micro"]), t)
        released = amounts([r for r in due if r["release"] == t])
        due = [r for r in due if r["release"] != t]
        submitted = {r["security_id"]: r for r in step["orders"]}
        fills = {r["security_id"]: r for r in close["fills"]}
        check(
            len(sent) == len(step["orders"]) == len(close["fills"])
            and sent.keys() == submitted.keys() == fills.keys(),
            t,
        )
        fees = gross = slip = paid_buys = 0
        missed = set()
        for i, q in sorted(sent.items()):
            month = case["signals"][s]
            limit = limit_price(month["marks_cents"][i], q)
            force = i not in month["active"]
            check(
                submitted[i]
                == dict(
                    security_id=i, change=q, held=stock.get(i, 0), limit_cents=limit, required_exit=force
                ),
                t,
                i,
                "order",
            )
            p = price(c[i], q)
            check(p > 0 and stock.get(i, 0) + q >= 0, t, i)
            z = q if (p - limit) * q <= 0 else 0
            fee = 3 * abs(z) * p
            gross += abs(z) * p * CENT
            fees += fee
            slip += z * (p - c[i]) * CENT
            release = None
            if z > 0:
                paid_buys += z * p * CENT + fee
            elif z < 0:
                later = [day for day in settle if day > t]
                release = next((x for x in sessions if len(later) >= 2 and x > later[1]), "OUTSIDE")
                due.append(dict(security_id=i, origin=t, release=release, amount_micro=-z * p * CENT - fee))
            elif force:
                missed.add(i)
            check(
                fills[i]
                == dict(
                    security_id=i,
                    change=q,
                    filled=z,
                    price_cents=p,
                    fee_micro=fee,
                    required_exit=force,
                    release=release,
                ),
                t,
                i,
                "fill",
            )
            orders.append(
                dict(
                    signal=s,
                    date=t,
                    security_id=i,
                    price_cents=p,
                    order_change=q,
                    filled=z,
                    limit_cents=limit,
                    close_cents=c[i],
                    fee_micro=fee,
                )
            )
            stock[i] = stock.get(i, 0) + z
            if not stock[i]:
                del stock[i]
        for item in rows:
            item["filled"] = fills.get(item["security_id"], {}).get("filled", 0)
        targets.extend(rows)
        account = step["day"]["account"]
        check(
            sorted(missed) == sorted(step["day"]["failed_exits"]) and paid_buys <= step["reserve_micro"],
            t,
            "reserve/exit",
        )
        failed.update(missed)
        value = sum(q * c[i] * CENT for i, q in stock.items())
        cash = acct["cash_micro"] + released - paid_buys + posted
        nav = value + cash + amounts(due) + amounts(new)
        check(cash >= 0 and nav == acct["nav_micro"] + move + earned - fees - slip, t, "NAV")
        check(
            (released, fees, slip)
            == tuple(step["day"][field + "_micro"] for field in ("released", "fees", "slip")),
            t,
            "flow",
        )
        decision = step["day"]["decision_account"]
        check((decision is not None) == (t in case["signals"]), t)
        for actual, cut in [(account, False)] + ([(decision, True)] if decision else []):
            check(
                actual["model"] == model
                and actual["date"] == t
                and actual["nav_micro"] == nav
                and actual["cash_micro"] == cash - (posted if cut else 0)
                and actual["stock"] == stock
                and actual["marks_cents"] == {i: c[i] for i in stock}
                and indexed(actual["unsettled"]) == indexed(due)
                and indexed(actual["rights"]) == indexed(new + (paid if cut else [])),
                t,
                model,
                "position",
            )
        check(indexed(account.get("paid_at_close", [])) == indexed(paid), t, "paid")
        daily.append(
            dict(
                date=t,
                signal=s if rows else None,
                slip_micro=slip,
                nav_micro=nav,
                cash_micro=cash,
                stocks_micro=value,
                sales_micro=amounts(due),
                rights_micro=amounts(new),
                price_move_micro=move,
                reserve_micro=step["reserve_micro"],
                earned_micro=earned,
                paid_micro=posted,
                released_micro=released,
                gross_micro=gross,
                fees_micro=fees,
            )
        )
        acct = account
    for claim in claims:
        planned = claim.pop("planned")
        claim["pay_close"] = next((r["date"] for r in daily if r["date"] >= planned), None)
    return dict(
        year=year,
        model=model,
        synthetic=True,
        through=acct["date"],
        daily=daily,
        lots=targets,
        orders=orders,
        claims=claims,
    )

"""Независимый контроль счета для постоянной учебной цены 10 USD в R84"""

from decimal import Decimal, localcontext
from fractions import Fraction as Q

P = 10_000_000
START = 100_000_000_000
FEE = Q(3, 10_000)
MODES = {f"{i}/{r}" for i in ("once", "separate") for r in ("exact", "binary64")}


def check(condition, *key):
    if not condition:
        raise ValueError(key)


def amounts(rows):
    return sum(row["amount_micro"] for row in rows)


def indexed(rows):
    return sorted(
        (r["security_id"], r["origin"], r["amount_micro"], r.get("planned", r.get("release"))) for r in rows
    )


def lots(year, model, date, snapshot, portfolio, nav, answer, table):
    """Проверяем знаки бюджетной невязки на границах лота без поиска капитала"""
    active = snapshot["active"]
    keys = active + sorted(set(portfolio) - set(active))
    top = {active[j - 1] for j in ((2, 3, 4, 5) if model == "B" else (1, 2, 3, 16))}
    targets = answer["targets"]
    check(set(keys) == targets.keys() and MODES == answer["proof"].keys(), year, model, date)
    check(
        all(
            t["rule"] == "CELL" and type(t["shares"]) is int and t["shares"] >= 0 for t in targets.values()
        ),
        "cell",
        date,
    )
    exact = {s: Q(P * portfolio.get(s, 0), nav) for s in keys}
    for mode, proof in answer["proof"].items():
        current = exact if mode.endswith("/exact") else {s: Q(float(v)) for s, v in exact.items()}
        fixed = sum(c for s, c in current.items() if s not in top)

        def residual(a, fixed=fixed, current=current):
            turnover = fixed + sum(abs(a / 10 - current[s]) for s in top)
            return a + FEE * turnover - 1

        a = Q(proof["capital" if model == "M" else "A"])
        check(0 < a <= 1 and residual(a) == 0, date, mode, "capital")
        for code in keys:
            q = targets[code]["shares"]
            if code in top:
                check(
                    residual(Q(10 * q * P, nav)) <= 0 < residual(Q(10 * (q + 1) * P, nav)), date, mode, code
                )
            else:
                check(q == 0, date, mode, code)
    for code in keys:
        held, target = portfolio.get(code, 0), targets[code]["shares"]
        table.append(
            {
                "year": year,
                "model": model,
                "signal": date,
                "security_id": code,
                "held": held,
                "target": target,
                "desired": target - held,
                "forced": int(code not in active),
            }
        )
    return {s: targets[s]["shares"] - portfolio.get(s, 0) for s in keys}


def funded(delta, cash, posted):
    """Резерв со счета на сигнале, до начисления выплаты на закрытии"""
    check(0 <= posted <= cash, "paid_at_close")
    free = cash - posted
    raw = sum(v for v in delta.values() if v > 0) * 1050 * 10003
    sent = {s: (v * free // raw if v > 0 and raw > free else v) for s, v in delta.items()}
    reserve = sum(v for v in sent.values() if v > 0) * 1050 * 10003
    check(reserve <= free, "reserve")
    return sent, reserve


def check_book(case, grid, path, book, claims, trades, tables):
    model, year = path["model"], case["year"]
    sessions = [r["date"] for r in grid if r["trading"] == "1"]
    settle = [r["date"] for r in grid if r["settlement"] == "1"]
    initial = path["initial"]
    check(
        initial
        == {
            "model": model,
            "date": sessions[0],
            "cash_micro": START,
            "nav_micro": START,
            "stock": {},
            "marks_cents": {},
            "rights": [],
            "unsettled": [],
        },
        "initial",
        year,
        model,
    )
    check(len(path["days"]) == len(sessions) - 1 == 252, "calendar")
    stock, due, rights = {}, [], []
    cash = nav = peak = START
    posted = 0
    accrued = paid = fees = gross = error = slippage = order_count = count = 0
    worst = Q(0)
    earn_bp = cost_bp = Decimal(0)
    for n, row in enumerate(path["days"], 1):
        day = sessions[n]
        obs = case["sessions"][day]
        signal = obs["signal"]
        key = (year, model, day)
        check(row["date"] == day and row["signal"] == signal and row["observation"] == obs, *key)
        month = case["signals"][signal]
        first = day == month["next_session"]
        check(first == (row["decision"] is not None), *key, "decision")
        before = stock.copy()
        delta = {}
        if first:
            count += 1
            check(signal == sessions[n - 1] and set(month["marks_cents"].values()) == {1000}, *key)
            delta = lots(year, model, signal, month, stock, nav, row["decision"], tables["lots"])
        sent, reserve = funded(delta, cash, posted)
        check(reserve == row["reserve_micro"], *key, "reserve")
        orders = {r["security_id"]: r for r in row["orders"]}
        fills = {r["security_id"]: r for r in row["close"]["fills"]}
        check(
            len(orders) == len(row["orders"]) == len(row["close"]["fills"])
            and orders.keys() == fills.keys() == {s for s, q in sent.items() if q},
            *key,
            "orders",
        )
        check(row["close"]["prices_cents"] == {s: 1000 for s in set(before) | set(orders)}, *key)
        old_nav = nav
        released = amounts([r for r in due if r["release"] == day])
        due = [r for r in due if r["release"] != day]
        check(released == row["day"]["released_micro"], *key, "release")
        cash += released
        new = []
        for e in obs["events"]:
            s = e["security_id"]
            rate = Q(e["cash_usd"]) * 1_000_000
            check(e["kind"] == "dividends" and rate.denominator == 1, *key, s)
            error += int(rate) * sent.get(s, 0)
            if s in before:
                new.append(
                    {
                        "security_id": s,
                        "origin": day,
                        "planned": e["scheduled"],
                        "amount_micro": int(rate) * before[s],
                    }
                )
        rights.extend(new)
        today = [r for r in rights if r["planned"] <= day]
        rights = [r for r in rights if r["planned"] > day]
        actions = row["actions"]
        check(
            indexed(new) == indexed(actions["earned"])
            and indexed(today) == indexed(actions["paid"])
            and indexed(rights) == indexed(actions["rights"]),
            *key,
            "rights",
        )
        e_day, p_day = amounts(new), amounts(today)
        check((e_day, p_day) == (actions["earned_micro"], actions["paid_micro"]), *key)
        cost = nominal = 0
        for s, order in orders.items():
            size = sent[s]
            limit = 1050 if size > 0 else 950
            exit_ = s not in month["active"]
            check(
                order
                == {
                    "security_id": s,
                    "held": before.get(s, 0),
                    "change": size,
                    "limit_cents": limit,
                    "required_exit": exit_,
                }
                and obs["prices_cents"][s] == 1000,
                *key,
                s,
            )
            tax = abs(size) * 3000
            nominal += abs(size) * P
            cost += tax
            slippage += abs(size) * 500000 + size * 150
            release = None
            if size > 0:
                cash -= size * P + tax
            else:
                t = [d for d in settle if d > day]
                release = next((d for d in sessions if len(t) >= 2 and d > t[1]), "OUTSIDE")
                due.append(
                    {"security_id": s, "origin": day, "release": release, "amount_micro": -size * P - tax}
                )
            check(
                fills[s]
                == {
                    "security_id": s,
                    "change": size,
                    "filled": size,
                    "price_cents": 1000,
                    "fee_micro": tax,
                    "required_exit": exit_,
                    "release": release,
                },
                *key,
                s,
                "execution",
            )
            q = before.get(s, 0) + size
            check(q >= 0, *key, s)
            if q:
                stock[s] = q
            else:
                stock.pop(s)
        if first:
            for r in tables["lots"][-len(delta) :]:
                s = r["security_id"]
                r.update(submitted=sent[s], filled=fills[s]["filled"] if s in fills else 0)
        order_count += len(orders)
        cash += p_day
        posted = p_day
        accrued += e_day
        paid += p_day
        gross += nominal
        fees += cost
        nav = cash + P * sum(stock.values()) + amounts(rights) + amounts(due)
        check(cash >= 0 and nav == old_nav + e_day - cost and cost == row["day"]["fees_micro"], *key)
        out = row["day"]["account"]
        decision = row["day"]["decision_account"]
        if day in case["signals"]:
            check(
                decision["cash_micro"] == cash - posted
                and decision["nav_micro"] == nav
                and indexed(decision["rights"]) == indexed(rights + today),
                *key,
                "decision_account",
            )
        else:
            check(decision is None, *key, "unexpected decision_account")
        check(
            out["date"] == day
            and out["model"] == model
            and out["nav_micro"] == nav
            and out["cash_micro"] == cash
            and stock == out["stock"]
            and out["marks_cents"] == {s: 1000 for s in stock}
            and indexed(due) == indexed(out["unsettled"])
            and indexed(rights) == indexed(out["rights"])
            and indexed(today) == indexed(out.get("paid_at_close", [])),
            *key,
            "balance",
        )
        peak = max(nav, peak)
        worst = max(worst, Q(peak - nav, peak))
        with localcontext(prec=50):
            coeff = Decimal(10000) * (
                (Decimal(nav) / old_nav).ln() / (nav - old_nav) if nav != old_nav else Decimal(1) / old_nav
            )
            earn_bp += coeff * e_day
            cost_bp -= coeff * cost
        tables["daily"].append(
            {
                "year": year,
                "model": model,
                "date": day,
                "nav_micro": nav,
                "cash_micro": cash,
                "stocks_micro": nav - cash - amounts(due) - amounts(rights),
                "sales_micro": amounts(due),
                "rights_micro": amounts(rights),
                "earned_micro": e_day,
                "paid_micro": p_day,
                "released_micro": released,
                "gross_micro": nominal,
                "fees_micro": cost,
            }
        )
    check(
        count == 12
        and book["nav_micro"] == nav
        and book["executed_nominal_micro"] == gross
        and book["turnover_bp"] == float(Q(10000 * gross, START))
        and book["max_drawdown_bp"] == float(10000 * worst)
        and book["log_growth_bp"] == float(earn_bp + cost_bp)
        and book["attribution_bp"]["earned"] == float(earn_bp)
        and book["attribution_bp"]["fees"] == float(cost_bp),
        year,
        model,
        "metrics",
    )
    check(
        claims["earned_micro"] == accrued
        and claims["paid_micro"] == paid
        and claims["open_micro_at_boundary"] == amounts(rights)
        and claims["basis_error"]["net_nav_error_micro"] == error
        and claims["double_income_error"]["nav_micro"] == paid,
        year,
        model,
        "cash events",
    )
    check(
        trades["gross_micro"] == gross
        and trades["fees_micro"] == fees
        and Q(trades["first_refusal"]["any"]["bp"]) == 510
        and trades["loss_before_first_refusal"]["total_loss_micro"] == slippage,
        year,
        model,
        "limits",
    )
    return {
        "year": year,
        "model": model,
        "orders": order_count,
        "earned_micro": accrued,
        "paid_micro": paid,
        "open_micro": amounts(rights),
        "fees_micro": fees,
        "gross_micro": gross,
        "nav_micro": nav,
        "log_growth_bp": book["log_growth_bp"],
        "max_drawdown_bp": book["max_drawdown_bp"],
        "turnover_bp": book["turnover_bp"],
        "after_trade_error_micro": error,
        "first_rejection_bp": 510,
        "cost_at_500bp_micro": slippage,
    }

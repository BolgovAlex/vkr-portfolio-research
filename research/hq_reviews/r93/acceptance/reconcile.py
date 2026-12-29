"""Независимый контроль R93 на основе R84 с отдельными ценами и переоценкой по выпускам"""

from decimal import Decimal, localcontext
from fractions import Fraction as Q

CENT = 10_000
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
    values = {s: snapshot["marks_cents"][s] * CENT for s in keys}
    exact = {s: Q(values[s] * portfolio.get(s, 0), nav) for s in keys}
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
                P = values[code]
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


def limit_price(mark, change):
    return 105 * mark // 100 if change > 0 else (95 * mark + 99) // 100


def funded(delta, cash, posted, marks):
    """Резерв со счета на сигнале, до начисления выплаты на закрытии"""
    check(0 <= posted <= cash, "paid_at_close")
    free = cash - posted

    def required(amounts):
        return sum(q * limit_price(marks[k], q) * 10003 for k, q in amounts.items() if q > 0)

    raw = required(delta)
    sent = {s: (v * free // raw if v > 0 and raw > free else v) for s, v in delta.items()}
    reserve = required(sent)
    check(reserve <= free, "reserve")
    return sent, reserve


def check_book(case, grid, path, book, claims, trades, tables):
    from first import check_first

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
    check(0 < len(path["days"]) <= len(sessions) - 1 == 252, "calendar")
    stock, due, rights = {}, [], []
    cash = nav = peak = START
    posted = 0
    accrued = paid = fees = gross = error = change = signal_gross = signal_move = filled_move = (
        order_count
    ) = count = 0
    worst = Q(0)
    move_bp = earn_bp = cost_bp = Decimal(0)
    previous = {}
    evidence = {(v["date"], v["security_id"]): v for v in claims["valuation"]}
    cross = {(v["date"], v["security_id"]): v for v in trades["orders"]}
    check(len(cross) == len(trades["orders"]) and len(evidence) == len(claims["valuation"]), year, model)
    cancellation = end_error = 0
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
            check(
                signal == sessions[n - 1] and all(month["marks_cents"][s] == previous[s] for s in stock),
                *key,
            )
            delta = (
                check_first(case, model, signal, initial, row["decision"], tables)
                if n == 1
                else lots(year, model, signal, month, stock, nav, row["decision"], tables["lots"])
            )
        sent, reserve = funded(delta, cash, posted, month["marks_cents"])
        check(reserve == row["reserve_micro"], *key, "reserve")
        orders = {r["security_id"]: r for r in row["orders"]}
        fills = {r["security_id"]: r for r in row["close"]["fills"]}
        check(
            len(orders) == len(row["orders"]) == len(row["close"]["fills"])
            and orders.keys() == fills.keys() == {s for s, q in sent.items() if q},
            *key,
            "orders",
        )
        prices = obs["prices_cents"]
        check(row["close"]["prices_cents"] == {s: prices[s] for s in set(before) | set(orders)}, *key)
        moves = {s: before[s] * (prices[s] - previous[s]) * CENT for s in before}
        move = sum(moves.values())
        cancel = sum(map(abs, moves.values())) - abs(move)
        cancellation += cancel
        change += move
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
            error += int(rate) * (fills[s]["filled"] if s in fills else 0)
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
            mark = month["marks_cents"][s]
            limit = limit_price(mark, size)
            price = prices[s]
            value = price * CENT
            filled = size if (price - limit) * size <= 0 else 0
            filled_move += filled * (price - mark) * CENT
            exit_ = s not in month["active"]
            check(
                order
                == {
                    "security_id": s,
                    "held": before.get(s, 0),
                    "change": size,
                    "limit_cents": limit,
                    "required_exit": exit_,
                },
                *key,
                s,
            )
            tax = abs(filled) * price * 3
            nominal += abs(filled) * value
            cost += tax
            direction = 1 if size > 0 else -1
            signal_gross += abs(size) * mark * CENT
            signal_move += size * (price - mark) * CENT
            order_check = cross.pop((day, s))
            check(
                (mark, price, filled, limit, tax)
                == tuple(
                    order_check[k]
                    for k in ("signal_mark_cents", "close_cents", "filled", "limit_cents", "fee_micro")
                )
                and Q(order_check["adverse_close_bp_from_signal"])
                == Q(direction * (price - mark) * 10000, mark)
                and Q(order_check["first_reject_bp_from_signal"])
                == Q((abs(limit - mark) + 1) * 10000, mark),
                *key,
                s,
                "shift",
            )
            tables["orders"].append(order_check)
            release = None
            if filled > 0:
                cash -= filled * value + tax
            elif filled < 0:
                t = [d for d in settle if d > day]
                release = next((d for d in sessions if len(t) >= 2 and d > t[1]), "OUTSIDE")
                due.append(
                    {
                        "security_id": s,
                        "origin": day,
                        "release": release,
                        "amount_micro": -filled * value - tax,
                    }
                )
            check(
                fills[s]
                == {
                    "security_id": s,
                    "change": size,
                    "filled": filled,
                    "price_cents": price,
                    "fee_micro": tax,
                    "required_exit": exit_,
                    "release": release,
                },
                *key,
                s,
                "execution",
            )
            q = before.get(s, 0) + filled
            check(q >= 0, *key, s)
            if q:
                stock[s] = q
            else:
                stock.pop(s, None)
        if first:
            for r in tables["lots"][-len(delta) :]:
                s = r["security_id"]
                r.update(submitted=sent[s], filled=fills[s]["filled"] if s in fills else 0)
        check(
            sorted(row["day"]["failed_exits"])
            == sorted(s for s, v in fills.items() if v["required_exit"] and not v["filled"]),
            *key,
            "failed exits",
        )
        order_count += len(orders)
        cash += p_day
        posted = p_day
        accrued += e_day
        paid += p_day
        gross += nominal
        fees += cost
        nav = cash + sum(q * prices[s] * CENT for s, q in stock.items()) + amounts(rights) + amounts(due)
        audit = book["daily"][n - 1]["revaluation"]
        per_code = {item["security_id"]: item for item in audit["by_security"]}
        check(
            len(per_code) == len(audit["by_security"]) and per_code.keys() == before.keys() | orders.keys(),
            *key,
            "position",
        )
        wrong = 0
        for code in sorted(per_code):
            begin, end = before.get(code, 0), stock.get(code, 0)
            item = per_code[code]
            alt = previous.get(code, month["marks_cents"].get(code))
            check(alt is not None, *key, code, "previous")
            effect = (end - begin) * (prices[code] - alt) * CENT
            wrong += effect
            check(
                (begin, end, moves.get(code, 0))
                == (item["opening_qty"], item["closing_qty"], item["price_move_micro"]),
                *key,
                code,
                "move",
            )
            # При отказе первой покупки в оценке прав нет позиции ни до, ни после
            if begin or end:
                other = evidence.pop((day, code))
                check(
                    (begin, end, moves.get(code, 0))
                    == (other["quantity_before"], other["quantity_after"], other["price_change_micro"])
                    and other["previous_mark_cents"] == previous.get(code)
                    and other["close_cents"] == prices[code],
                    *key,
                    code,
                    "valuation",
                )
            tables["positions"].append(
                dict(
                    year=year,
                    model=model,
                    date=day,
                    **item,
                    basis_for_diagnostic_cents=alt,
                    post_trade_error_micro=effect,
                )
            )
        end_error += wrong
        check(
            move == audit["price_move_micro"] and cancel == audit["cancellation_micro"], *key, "components"
        )
        check(
            nav == claims["days"][n - 1]["closing_nav_micro"]
            and move == claims["days"][n - 1]["price_change_micro"]
            and p_day == claims["days"][n - 1]["paid_micro"]
            and cost == trades["days"][n - 1]["fee_micro"],
            *key,
            "cross",
        )
        previous = {s: prices[s] for s in stock}
        check(cash >= 0 and nav == old_nav + move + e_day - cost and cost == row["day"]["fees_micro"], *key)
        out = row["day"]["account"]
        decision = row["day"]["decision_account"]
        if day in case["signals"]:
            check(
                decision["cash_micro"] == cash - posted
                and decision["nav_micro"] == nav
                and indexed(decision["rights"]) == indexed(rights + today)
                and decision["stock"] == stock
                and decision["marks_cents"] == previous
                and indexed(decision["unsettled"]) == indexed(due),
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
            and out["marks_cents"] == previous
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
            move_bp += coeff * move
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
                "price_move_micro": move,
                "post_trade_error_micro": wrong,
                "cancellation_micro": cancel,
                "reserve_micro": reserve,
                "earned_micro": e_day,
                "paid_micro": p_day,
                "released_micro": released,
                "gross_micro": nominal,
                "fees_micro": cost,
            }
        )
    expected = sum(month["next_session"] <= day for month in case["signals"].values())
    check(count == expected and not evidence and not cross, year, model, "coverage")
    check(
        nav == START + accrued - fees + change == book["nav_micro"]
        and book["executed_nominal_micro"] == gross
        and book["turnover_bp"] == float(Q(10000 * gross, START))
        and book["max_drawdown_bp"] == float(10000 * worst)
        and book["log_growth_bp"] == float(earn_bp + cost_bp + move_bp)
        and book["attribution_bp"]
        == dict(earned=float(earn_bp), fees=float(cost_bp), price_move=float(move_bp))
        and book["price_audit"]["daily_cancellation_sum_micro"] == cancellation,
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
        "rights",
    )
    weighted = trades["signal_weighted"]["any"]
    check(
        trades["gross_micro"] == gross
        and trades["fees_micro"] == fees
        and weighted["priced_signal_nominal_micro"] == signal_gross
        and weighted["quote_move_micro_at_order_size"] == signal_move
        and Q(weighted["weighted_adverse_close_bp_from_signal"]) == Q(signal_move * 10000, signal_gross)
        and (
            Q(weighted["fee_bp_of_executed_nominal"]) == 3
            if gross
            else weighted["fee_bp_of_executed_nominal"] is None
        ),
        year,
        model,
        "trades",
    )
    return dict(
        year=year,
        model=model,
        through=day,
        transitions=n,
        orders=order_count,
        price_move_micro=change,
        earned_micro=accrued,
        paid_micro=paid,
        open_micro=amounts(rights),
        gross_micro=gross,
        fees_micro=fees,
        nav_micro=nav,
        signal_nominal_micro=signal_gross,
        quote_move_at_order_size_micro=signal_move,
        quote_move_filled_micro=filled_move,
        adverse_bp=weighted["weighted_adverse_close_bp_from_signal"],
        log_growth_bp=book["log_growth_bp"],
        max_drawdown_bp=book["max_drawdown_bp"],
        turnover_bp=book["turnover_bp"],
        post_trade_move_error_micro=end_error,
        post_trade_right_error_micro=error,
        daily_cancellation_sum_micro=cancellation,
    )

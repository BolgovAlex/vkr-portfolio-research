from collections import defaultdict
from fractions import Fraction

from adapter import MODELS, CENT, process, need, unpack_account


MICRO = 1_000_000
R25 = "research/hq_reviews/r25"
R57 = "research/hq_reviews/r57"
R58 = "research/hq_reviews/r58"
CONTROL_SIGNALS = (("2019-12-31", "2020-01-02"), ("2020-01-31", "2020-02-03"))


def units(text, scale):
    amount = Fraction(text) * scale
    need(amount.denominator == 1, str(text), "Исходная сумма требует округления")
    return amount.numerator


def example_request():
    days = ["2020-02-03", "2020-02-04", "2020-02-05", "2020-02-06",
            "2020-02-07", "2020-02-10", "2020-02-11"]
    sale_day, previous, today, release = days[0], days[2], days[3], days[-1]
    paid = {"security_id": "SYN.EXIT", "origin": sale_day, "planned": today, "amount_micro": 2_500_000}
    earned = {"security_id": "SYN.SELL", "origin": today, "planned": release, "amount_micro": 1_600_000}
    orders = [
        {"security_id": "SYN.BUY", "held": 0, "change": 3, "limit_cents": 5250, "required_exit": False},
        {"security_id": "SYN.EXIT", "held": 2, "change": -2, "limit_cents": 4750, "required_exit": True},
        {"security_id": "SYN.SELL", "held": 4, "change": -2, "limit_cents": 9500, "required_exit": False},
    ]
    return {
        "op": "advance", "scope": "SYNTHETIC_ONLY", "model": "H", "date": today,
        "signal": previous, "days": days,
        "account": {
            "model": "H", "date": previous, "cash_micro": 1_000_000_000,
            "unsettled": [{"security_id": "SYN.OLD", "origin": sale_day, "release": today,
                           "amount_micro": 99_970_000}],
            "rights": [paid], "stock": {"SYN.EXIT": 2, "SYN.SELL": 4},
            "marks_cents": {"SYN.EXIT": 5000, "SYN.SELL": 10000}, "nav_micro": 1_602_470_000,
        },
        "orders": orders,
        "market": {
            "status": "OK", "prices_cents": {"SYN.BUY": 5200, "SYN.EXIT": 4700, "SYN.SELL": 10200},
            "fills": [
                {"security_id": "SYN.BUY", "change": 3, "filled": 3, "price_cents": 5200,
                 "fee_micro": 46_800, "required_exit": False, "release": None},
                {"security_id": "SYN.EXIT", "change": -2, "filled": 0, "price_cents": 4700,
                 "fee_micro": 0, "required_exit": True, "release": None},
                {"security_id": "SYN.SELL", "change": -2, "filled": -2, "price_cents": 10200,
                 "fee_micro": 61_200, "required_exit": False, "release": release},
            ],
        },
        "income": {"status": "OK", "rights": [earned], "earned": [earned], "paid": [paid],
                   "earned_micro": earned["amount_micro"], "paid_micro": paid["amount_micro"]},
    }


def event_rows_on(archive, scheduled, signal):
    result = []
    for row in archive:
        ex = row["ex"]
        if ex <= signal and (not row["paid_conditional_date"] or signal < row["paid_conditional_date"]):
            key = row["security_id"], ex
            result.append({
                "security_id": key[0], "origin": ex, "planned": scheduled[key],
                "amount_micro": int(row["grant_micro"]),
            })
    return sorted(result, key=lambda row: (row["security_id"], row["origin"]))


def control_income(archive, scheduled, signal, trade_date):
    old = event_rows_on(archive, scheduled, signal)
    earned = [r for r in event_rows_on(archive, scheduled, trade_date) if r["origin"] == trade_date]
    closed_today = {r["event_key"] for r in archive if r["paid_conditional_date"] == trade_date}
    for r in archive:
        if r["ex"] == trade_date and r["event_key"] in closed_today:
            earned.append({"security_id": r["security_id"], "origin": trade_date,
                           "planned": scheduled[r["security_id"], trade_date],
                           "amount_micro": int(r["grant_micro"])})
    earned.sort(key=lambda r: (r["security_id"], r["origin"]))
    paid = sorted((r for r in old + earned if f"{r['origin']}/{r['security_id']}" in closed_today),
                  key=lambda r: (r["security_id"], r["origin"]))
    return old, {
        "status": "OK", "rights": event_rows_on(archive, scheduled, trade_date),
        "earned": earned, "paid": paid,
        "earned_micro": sum(r["amount_micro"] for r in earned),
        "paid_micro": sum(r["amount_micro"] for r in paid),
    }


def control_checks(root, read, session_days, settlement):
    control_dates = {d for pair in CONTROL_SIGNALS for d in pair}
    positions = defaultdict(dict)
    for row in read(root / R57 / "inputs/positions.csv"):
        key = row["model"], row["date"]
        if key[1] in control_dates:
            positions[key][row["security_id"]] = (int(row["shares"]), int(row["cents"]))
    rights = defaultdict(list)
    for row in read(root / R57 / "inputs/rights.csv"):
        if row["ex"] <= "2020-02-03":
            rights[row["model"]].append(row)
    scheduled = {
        (r["security_id"], r["date"]): r["scheduled_date"]
        for r in read(root / R25 / "results/terra_b/final/events.csv")
        if r["date"] <= "2020-02-03" and r["event_type"] == "dividends"
    }
    active = {(r["signal"], r["security_id"]) for r in read(root / R25 / "inputs/universe.csv")
              if r["signal"] in dict(CONTROL_SIGNALS) and r["active"] == "1"}
    result = []
    for model in MODELS:
        home = root / R25 / f"pilot/nominal/{model}"
        archive = {row["date"]: row for row in read(home / "daily.csv") if row["date"] in control_dates}
        submitted, archived_fills = [read(home / name) for name in ("submitted.csv", "fills.csv")]
        for signal, today in CONTROL_SIGNALS:
            orders, fills = [], []
            before, after = archive[signal], archive[today]
            prior_hold = positions[model, signal]
            closing_hold = positions[model, today]
            prices = {k: v[1] for k, v in closing_hold.items()}
            for row in submitted:
                if row["signal"] != signal:
                    continue
                security = row["security_id"]
                held, change = int(row["held_at_signal"]), int(row["signed_order"])
                orders.append({
                    "security_id": security, "held": held, "change": change,
                    "limit_cents": units(row["order_limit_usd"], 100),
                    "required_exit": change < 0 and (signal, security) not in active,
                })
            ordered = {order["security_id"]: order for order in orders}
            for row in archived_fills:
                if row["signal"] != signal:
                    continue
                security = row["security_id"]
                filled = int(row["archived_fill"])
                price = units(row["fill_price_usd"], 100)
                need(price == prices.setdefault(security, price), security, "Расходятся цены архивного закрытия")
                fills.append({
                    "security_id": security, "change": ordered[security]["change"], "filled": filled,
                    "price_cents": price, "fee_micro": units(row["commission_usd"], MICRO),
                    "required_exit": ordered[security]["required_exit"],
                    "release": settlement[today]["first_open_strictly_after"] if filled < 0 else None,
                })

            old, income = control_income(rights[model], scheduled, signal, today)
            need(units(before["archive_unsettled_usd"], MICRO) == 0,
                 f"{model}/{signal}", "В контрольном состоянии осталась выручка к расчету")
            account = {
                "model": model, "date": signal, "cash_micro": units(before["archive_settled_usd"], MICRO),
                "unsettled": [], "rights": old,
                "stock": {k: v[0] for k, v in prior_hold.items()}, "marks_cents": {k: v[1] for k, v in prior_hold.items()},
                "nav_micro": units(before["archive_nav_usd"], MICRO),
            }
            response = process({
                "op": "advance", "model": model, "date": today, "signal": signal, "days": session_days,
                "account": account, "orders": orders, "market": {"status": "OK", "prices_cents": prices, "fills": fills},
                "income": income,
            })
            need(response["status"] == "OK", f"{model}/{today}", f"Контрольный переход: {response.get('issues')}")
            own = response["account"]
            expected = [units(after[f"archive_{f}_usd"], MICRO)
                        for f in ("settled", "unsettled", "rights", "equity", "nav")]
            actual = [
                own["cash_micro"], sum(row["amount_micro"] for row in own["unsettled"]),
                sum(row["amount_micro"] for row in own["rights"]),
                sum(q * own["marks_cents"][s] * CENT for s, q in own["stock"].items()), own["nav_micro"],
            ]
            need(actual == expected and own["stock"] == {k: p[0] for k, p in closing_hold.items()}
                 and own["marks_cents"] == {k: p[1] for k, p in closing_hold.items()},
                 f"{model}/{today}", "Не совпали условный счет или позиции контрольной сессии")
            result.append({
                "scope": "R25_ISOLATED_CONTROL", "model": model, "signal": signal, "date": today,
                "archived_fills": len(fills), "cash_micro": actual[0], "pending_micro": actual[1],
                "rights_micro": actual[2], "equity_micro": actual[3], "nav_micro": actual[4], "status": "PASS",
            })
    return result


def march_controls(root, load_json, session_days):
    result = []
    for model in MODELS:
        ref = load_json(root / R58 / f"inputs/annual/{model}.json")
        when, cash, stock, marks, pending, rights, nav = unpack_account(ref, model, session_days)
        need(when == "2020-03-31", model, "Неверная граница штабного счета")
        result.append({
            "scope": "HQ_MARCH_SNAPSHOT_CONTROL_ONLY", "model": model, "date": when, "cash_micro": cash,
            "pending_micro": sum(r["amount_micro"] for r in pending.values()),
            "rights_micro": sum(r["amount_micro"] for r in rights.values()),
            "equity_micro": sum(q * marks[k] * CENT for k, q in stock.items()),
            "nav_micro": nav, "status": "PASS",
        })
    return result

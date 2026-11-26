"""Сверка номинального счета, серий незавершенных продаж и парных воздействий H54."""

import argparse
from bisect import bisect_right
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction as Q
import gzip
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
INPUTS = {
    "h54": "3468a9c41ba7c4f079ca4904cddb687c1e34d16ce643f5e239e8875ae46164ce",
    "h53": "966bdd7db148f86d6f131e0f09fde41a8cae4ba2ea3498a0925e035117e5aa51",
    "strict": "808276dc70489abb91ccff4fefabad32dd318ef77a12003b6011831d1d6a748a",
}
FIELDS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")
EXECUTION_STATES = ("filled", "partial", "masked_unfilled", "unmasked_unfilled")
SYSTEMS = ("moderate/kelly", "moderate/markowitz", "conservative/kelly", "conservative/markowitz")
START, END = "2019-12-31", "2020-12-30"
TERMINAL_SHOCK = Q(1, 5)


def read_archive(path, expected=None):
    data = path.read_bytes()
    digest = sha256(data).hexdigest()
    if expected is not None and digest != expected:
        raise ValueError(f"Хеш не совпал: {path.name}")
    return json.loads(gzip.decompress(data)), digest


def money(amount):
    with localcontext() as ctx:
        ctx.prec = 40
        return format(Decimal(amount.numerator) / Decimal(amount.denominator), "f")


def before(account, cutoff, *, inclusive=False):
    included = (lambda day: day <= cutoff) if inclusive else (lambda day: day < cutoff)
    return {
        "daily_common": [row for row in account["daily_common"] if included(row["date"])],
        "orders_common": [row for row in account["orders_common"] if included(row[0])],
        "fills_common": [row for row in account["fills_common"] if included(row[0])],
    }


def parity(current, reference):
    expected = before(reference, END, inclusive=True)
    assert current["orders_common"] == expected["orders_common"]
    assert current["fills_common"] == expected["fills_common"]
    for actual, prior in zip(current["daily_common"], expected["daily_common"], strict=True):
        assert actual.keys() == prior.keys() and actual["date"] == prior["date"]
        for key, value in actual.items():
            if key == "date" or value == prior[key]:
                continue
            assert value is not None and prior[key] is not None and Q(value) == Q(prior[key])
    return {"marks": len(current["daily_common"]), "signals": len(current["orders_common"]),
            "fills": len(current["fills_common"])}


def audit_account(account, denied, loss_limit):
    daily = account["daily_common"]
    clocks = [row["date"] for row in daily]
    assert len(clocks) == 253 and clocks == sorted(set(clocks)) and (clocks[0], clocks[-1]) == (START, END)
    for row in daily:
        assert sum(Q(row[field]) for field in FIELDS) == Q(row["nav_usd"])
    orders = {}
    batches = account["orders_common"]
    scheduled = []
    assert len(batches) == 12
    for signal, requests in batches:
        execution = clocks[bisect_right(clocks, signal)]
        scheduled.append(execution)
        for issue, qty, price in requests:
            key = execution, issue
            assert key not in orders and Q(qty) != 0
            orders[key] = Q(qty), Q(price)
    assert scheduled == sorted(set(scheduled))

    fills, fees, turnover = {}, Q(0), Q(0)
    for execution, issue, qty, price, charge in account["fills_common"]:
        key = execution, issue
        assert key not in fills and key not in denied and key in orders
        req, limit = orders[key]
        qty, price, charge = Q(qty), Q(price), Q(charge)
        assert qty * req > 0 and abs(qty) <= abs(req)
        assert (price <= limit) if qty > 0 else (price >= limit)
        trade_value = abs(qty) * price
        assert charge == trade_value * Q(3, 10_000)
        fills[key] = qty
        fees += charge
        turnover += trade_value

    states = {side: Counter() for side in ("buy", "sell")}
    incomplete_sales = Counter()
    masked_orders = {day: Counter() for day in sorted({day for day, _ in denied})}
    for key, (qty, _) in orders.items():
        side = "buy" if qty > 0 else "sell"
        if key in fills:
            status = "filled" if fills[key] == qty else "partial"
        else:
            status = "masked_unfilled" if key in denied else "unmasked_unfilled"
        states[side][status] += 1
        if key in denied:
            masked_orders[key[0]][side] += 1
        if side == "sell" and status != "filled":
            incomplete_sales[key[1]] += 1

    opening, terminal = Q(daily[0]["nav_usd"]), Q(daily[-1]["nav_usd"])
    assert opening == 100_000
    equity = Q(daily[-1]["marked_positions_usd"])
    floor = opening * (1 - loss_limit)
    loss = opening - terminal
    threshold = (terminal - floor) / equity if equity else None
    shifted = terminal - TERMINAL_SHOCK * equity
    return {
        "marks": len(daily), "signals": len(batches), "orders": len(orders), "fills": len(fills),
        "terminal_nav_usd": money(terminal), "terminal_loss_usd": money(loss),
        "terminal_limit_fraction": str(loss_limit), "terminal_breach": terminal < floor,
        "fees_usd": money(fees), "turnover_usd": money(turnover), "terminal_equity_usd": money(equity),
        "denied_issue_sessions": len(denied), "denied_without_order": len(denied - orders.keys()),
        "executions": {side: {status: states[side][status] for status in EXECUTION_STATES} for side in states},
        "masked_orders_by_date": {day: {side: counts[side] for side in states} for day, counts in masked_orders.items()},
        "maximum_incomplete_sales_per_issue": max(incomplete_sales.values(), default=0),
        "first_mark_below_limit": next((d["date"] for d in daily if Q(d["nav_usd"]) < floor), None),
        "terminal_haircut_at_equality": str(threshold) if threshold is not None else None,
        "terminal_nav_at_20pct_equity_shock_usd": money(shifted),
        "terminal_breach_at_20pct_equity_shock": shifted < floor,
    }


def masks(report):
    result = {}
    for name, spec in report["setup"].items():
        keys = {tuple(key) for key in spec["denied_rows"]}
        assert len(keys) == len(spec["denied_rows"])
        assert {day for day, _ in keys} == set(spec["selected_execution_dates"])
        result[name] = keys
    return result


def audit_factors(factorial, published):
    assert factorial["study"] == "M05-H54-two-close-factorial"
    protocol_hash = sha256((HERE / "factorial_protocol.json").read_bytes()).hexdigest()
    assert factorial["source_sha256"] == {**published["source_sha256"], "stress_protocol": protocol_hash}
    current = masks(factorial)
    assert current["original"] == set()
    august, september = current["august_only"], current["september_only"]
    assert august and september and not august & september
    assert {d for d, _ in august} == {"2020-08-03"}
    assert {d for d, _ in september} == {"2020-09-01"}
    assert august | september == current["consecutive_issue_denial"] == masks(published)["consecutive_issue_denial"]
    result = {}
    assert set(factorial["traces"]) == {tag for tag in SYSTEMS if tag.startswith("conservative/")}
    for method, accounts in factorial["traces"].items():
        assert accounts["original"] == published["traces"][method]["original"]
        assert accounts["consecutive_issue_denial"] == published["traces"][method]["consecutive_issue_denial"]
        assert before(accounts["original"], "2020-08-03") == before(accounts["august_only"], "2020-08-03")
        boundary = "2020-09-01"
        assert before(accounts["original"], boundary) == before(accounts["september_only"], boundary)
        assert before(accounts["august_only"], boundary) == before(accounts["consecutive_issue_denial"], boundary)
        rows = {case: audit_account(account, current[case], Q(1, 10)) for case, account in accounts.items()}
        original = Q(rows["original"]["terminal_nav_usd"])
        only_august = Q(rows["august_only"]["terminal_nav_usd"]) - original
        only_september = Q(rows["september_only"]["terminal_nav_usd"]) - original
        both = Q(rows["consecutive_issue_denial"]["terminal_nav_usd"]) - original
        result[method] = {"books": rows, "august_effect_usd": money(only_august),
                          "september_effect_usd": money(only_september), "joint_effect_usd": money(both),
                          "interaction_usd": money(both - only_august - only_september)}
    return result


def analyze(args):
    h54, h53, strict = (read_archive(getattr(args, key), INPUTS[key])[0] for key in INPUTS)
    assert set(h54["traces"]) == set(SYSTEMS)
    denied = masks(h54)
    original_rows, archive_rows = {}, {}
    for tag, accounts in h54["traces"].items():
        profile, method = tag.split("/")
        reference = (h53["outcomes"][method]["arms"]["original"]["ledger"] if profile == "moderate"
                     else strict["traces"]["control"][method])
        original_rows[tag] = parity(accounts["original"], reference)
        limit = Q(1, 4) if profile == "moderate" else Q(1, 10)
        archive_rows[tag] = {case: audit_account(account, denied[case], limit) for case, account in accounts.items()}
        for case, row in archive_rows[tag].items():
            original_report = h54["outcomes"][tag][case]
            assert Q(row["terminal_nav_usd"]) == Q(original_report["terminal_nav_usd"])
            assert row["terminal_breach"] == original_report["observed_term_breach"]
            assert row["fills"] == original_report["fills"]

    result = {"inputs_sha256": INPUTS, "opening": START, "terminal": END, "intervals": 252,
              "parity_with_h53_and_strict": original_rows, "h54": archive_rows}
    if args.replay:
        result["replay_sha256"] = read_archive(args.replay, INPUTS["h54"])[1]
    if args.factorial:
        factorial, digest = read_archive(args.factorial)
        result["factorial_sha256"] = digest
        result["factorial"] = audit_factors(factorial, h54)
    return result


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in INPUTS:
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--factorial", type=Path)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    report = analyze(args)
    if args.check:
        saved = json.loads((HERE / "evidence.json").read_text())
        if any(saved[key] != value for key, value in report.items()):
            raise SystemExit("Сохраненный расчет отличается")
        print("Номинальный аудит совпал", sorted(report))
    else:
        print(json.dumps(report, indent=2, ensure_ascii=False))

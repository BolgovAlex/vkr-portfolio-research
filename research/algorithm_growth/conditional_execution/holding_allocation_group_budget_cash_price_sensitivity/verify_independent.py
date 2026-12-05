"""Exact money-flow and common-price interval check for fixed P17 books. Standard library only."""
import argparse
from collections import defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path


def exact(x):
    if isinstance(x, F):
        return str(x)
    if isinstance(x, dict):
        return {k:exact(v) for k,v in x.items()}
    if isinstance(x, (tuple, list)):
        return [exact(v) for v in x]
    return x


def formatted(x):
    with localcontext() as ctx:
        ctx.prec = 35
        return format(Decimal(x.numerator) / Decimal(x.denominator), ".12f")


def checked(p, digest):
    source = p.read_bytes()
    assert sha256(source).hexdigest() == digest
    return json.loads(source)


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--repo", required=True, type=Path)
    ap.add_argument("--output", required=True, type=Path)
    args = ap.parse_args()
    root = args.repo / "research/algorithm_growth/conditional_execution"
    pred = root / "holding_allocation_group_budget_cash_second"
    study = root / "holding_allocation_group_budget_cash_price_sensitivity"
    protocol = checked(study / "protocol.json", "7af97c5122d913cd46a50cfc3ddc67353db36562d482111fc5d513de35e42148")
    checked(pred / "protocol.json", protocol["p17_protocol_sha256"])
    original = checked(pred / "result.json", protocol["p17_result_sha256"])
    assert protocol["comparison_direction"] == "p15_minus_p5"
    terminal = protocol["terminal_date"]
    rate = F(protocol["fee_bps"], 10000)
    books = original["books"]
    # Match signed cash paid or received per traded coordinate directly from original fill events.
    cashflows, prices, thresholds, cash_batches = defaultdict(lambda: F(0)), {}, [], []
    rights, cash_only, total_orders, non_price = {}, {}, 0, []
    for arm, sign in [("p15", 1), ("p5", -1)]:
        book = books[arm]
        end = book["checkpoints"][terminal]
        start_day = min(book["checkpoints"])
        start_cash = F(book["checkpoints"][start_day]["settled_cash_usd"])
        assert start_cash == 100000
        prior_buys = F(0)
        noninvestment = start_cash
        paid_buys = defaultdict(lambda: F(0))
        for day, paper, signed, price, fee in book["fills"]:
            qty, p, charge = F(signed), F(price), F(fee)
            key = day, paper
            assert p == prices.setdefault(key, p)
            assert charge == abs(qty) * p * rate
            flow = -(qty * p) - charge
            cashflows[key] += sign * flow
            noninvestment += flow
            if qty > 0:
                paid_buys[day] -= flow
        dividend = F(0)
        for right in book["dated_rights"]:
            assert right["event_type"] == "dividends" and right["date"] <= terminal
            dividend += F(right["opening_lots"]) * F(right["cash_per_share_usd"])
        rights[arm] = dividend
        cash_only[arm] = noninvestment + dividend
        assert cash_only[arm] == F(end["nav_usd"]) - F(end["marked_positions_usd"])
        for signal, batch in sorted(book["execution"].items()):
            day = batch["scheduled_close"]
            reserve = F(0)
            for order in batch["orders"]:
                total_orders += 1
                paper = order["security_id"]
                qty, p, limit = F(order["lots"]), F(order["modeled_close_usd"]), F(order["limit_usd"])
                assert qty and p > 0 and limit > 0 and p == prices.setdefault((day,paper), p)
                if qty > 0:
                    reserve += qty * limit * (1 + rate)
                if order["status"] not in ("filled", "outside_presubmitted_limit"):
                    non_price.append((day,arm,paper,order["status"]))
                    continue
                assert order["native_trade_access"] and not order["source_halt"]
                at_base = (p <= limit) if qty > 0 else (p >= limit)
                filled = order["status"] == "filled"
                assert at_base == filled
                distance = abs(limit - p) / p
                thresholds.append((distance, filled, arm, day, paper, order["status"], p, limit, qty))
            cash_batches.append(dict(arm=arm, day=day, signal=signal, initial=start_cash, prior_buys=prior_buys, current_reserve=reserve))
            prior_buys += paid_buys[day]

    terminal_lots = [{k:F(v) for k,v in books[arm]["checkpoints"][terminal]["positions"].items()} for arm in ("p5", "p15")]
    assert terminal_lots[0] == terminal_lots[1]
    delta = cash_only["p15"] - cash_only["p5"]
    dividend_delta = rights["p15"] - rights["p5"]
    assert delta == F(protocol["observed_nav_delta_usd"]) == dividend_delta + sum(cashflows.values()) < 0
    l1 = sum(map(abs,cashflows.values()))
    sign_t = -delta / l1
    status_t = min(x[0] for x in thresholds)
    tight_orders = [x for x in thresholds if x[0] == status_t]
    status_inclusive = all(x[1] for x in tight_orders)
    assert not non_price, non_price
    def cash_slack(row,t):
        return row["initial"] - (1+t) * row["prior_buys"] - row["current_reserve"]
    assert all(cash_slack(row,F(0)) >= 0 for row in cash_batches)
    cashlimits = [(row["initial"] - row["current_reserve"])/row["prior_buys"] - 1 for row in cash_batches if row["prior_buys"]]
    cash_t = min(cashlimits) if cashlimits else None
    bounds = [(F(1), False), (sign_t, False), (status_t, status_inclusive)]
    if cash_t is not None:
        bounds.append((cash_t, True))
    joint = min(t for t, _ in bounds)
    joint_inclusive = all(inclusive for t,inclusive in bounds if t == joint)

    def check(t):
        lower, upper = delta - t*l1, delta + t*l1
        # Construct cash flows at each independently attained endpoint for the common quotes.
        worst = dividend_delta + sum(a*(1+t if a<0 else 1-t) for a in cashflows.values())
        best = dividend_delta + sum(a*(1+t if a>0 else 1-t) for a in cashflows.values())
        assert (lower,upper) == (worst,best)
        # Check both opposite price moves explicitly on every submitted order.
        def unchanged(row,factor):
            _,filled,_,_,_,_,p,limit,qty = row
            return ((p*factor <= limit) if qty>0 else (p*factor >= limit)) == filled
        all_status = all(unchanged(row,1-t) and unchanged(row,1+t) for row in thresholds)
        assert all_status == (t < status_t or (t == status_t and status_inclusive))
        slack = min(cash_slack(row,t) for row in cash_batches)
        return dict(lower_nav_delta=lower, upper_nav_delta=upper, strict_negative=(upper<0),
                    unchanged_price_status=all_status, budget_covered=(slack>=0),
                    all_three=upper<0 and all_status and slack>=0, smallest_cash_slack=slack)

    row = dict(p17_protocol=protocol["p17_protocol_sha256"],p17_result=protocol["p17_result_sha256"],
               comparison="P15 minus P5; each execution-session/security has one common price",
               fixed_terminal_lots_match=True, submitted_orders=total_orders,
               unique_order_price_coordinates=len(prices), filled_coordinates=len(cashflows),
               nonzero_cash_flow_differences=sum(bool(x) for x in cashflows.values()),
               other_order_statuses=non_price, dividend_delta_usd=dividend_delta, base_nav_delta_usd=delta,
               absolute_flow_differences_usd=l1, strict_sign_radius_bps=sign_t*10000,
               strict_sign_radius_bps_decimal=formatted(sign_t*10000), sign_endpoint_included=False,
               price_status_radius_bps=status_t*10000, price_status_radius_bps_decimal=formatted(status_t*10000),
               price_status_endpoint_included=status_inclusive, tightest_order_rows=tight_orders,
               conservative_cash_unrestricted_radius_bps=None if cash_t is None else cash_t*10000,
               conservative_cash_slack_at_domain_supremum=min(cash_slack(r,F(1)) for r in cash_batches),
               joint_radius_bps=joint*10000, joint_endpoint_included=joint_inclusive,
               conditional_cash_batches=cash_batches,
               endpoint_checks={"sign":check(sign_t),"status":check(status_t)},
               diagnostics={str(bps):check(F(bps,10000)) for bps in protocol["diagnostic_t_bps"]},
               scope="Fixed orders, rights, cash-flow bridge and common terminal valuation, for two modeled batches only")
    candidate_hash = "a9d8c83d984738b7853604c8f8e2aeac9a6b78046c3ad9ba03f80449e1db058f"
    report = checked(study / "result.json", candidate_hash)
    assert report["protocol_sha256"] == "7af97c5122d913cd46a50cfc3ddc67353db36562d482111fc5d513de35e42148"
    assert (report["p17_result_sha256"], report["comparison_direction"]) == (protocol["p17_result_sha256"], "p15_minus_p5")
    def checked_value(obj, value):
        assert F(obj["exact"]) == value and obj["decimal"] == formatted(value)
    checked_value(report["base_nav_delta_usd"], delta)
    checked_value(report["coefficient_l1_usd_per_unit_epsilon"], l1)
    observed = {(c["execution"], c["security_id"]):c["coefficient_usd"] for c in report["nonzero_coordinates"]}
    expected = {k:a for k,a in cashflows.items() if a}
    assert expected.keys() == observed.keys() and len(observed) == len(report["nonzero_coordinates"])
    for key, value in expected.items():
        checked_value(observed[key], value)
    for name, bound, inclusive in (("strict_negative_nav_radius", sign_t, False), ("price_status_radius", status_t, status_inclusive),
                                   ("conservative_cash_radius", cash_t, True), ("joint_radius", joint, joint_inclusive)):
        assert report[name]["boundary_included"] == inclusive
        checked_value(report[name]["relative"], bound)
        checked_value(report[name]["bps"], bound*10000)
    assert set(report["joint_binding_constraints"]) == {"price_status"}
    binding = {(x["arm"],x["execution"],x["security_id"],x["status"],F(x["modeled_close_usd"]),F(x["limit_usd"]),F(x["lots"])) for x in report["binding_price_status_orders"]}
    assert binding == {(x[2],x[3],x[4],x[5],x[6],x[7],x[8]) for x in tight_orders}
    heads = {(x["arm"],x["signal"]):x for x in report["cash_headroom_at_price_status_boundary"]}
    assert len(heads) == len(cash_batches) == len(report["cash_headroom_at_price_status_boundary"])
    for budget in cash_batches:
        item = heads[budget["arm"],budget["signal"]]
        checked_value(item["previous_actual_buys_with_fee_usd"], budget["prior_buys"])
        checked_value(item["all_submitted_limit_reserve_usd"], budget["current_reserve"])
        checked_value(item["conservative_remaining_after_reserve_usd"], cash_slack(budget,status_t))
    assert [d["radius_bps"] for d in report["diagnostics"]] == protocol["diagnostic_t_bps"]
    for d in report["diagnostics"]:
        obj = row["diagnostics"][str(d["radius_bps"])]
        checked_value(d["formal_min_nav_delta_usd"],obj["lower_nav_delta"])
        checked_value(d["formal_max_nav_delta_usd"],obj["upper_nav_delta"])
        assert (d["negative_with_fixed_fills"],d["all_price_statuses_preserved"],d["conservative_cash_sufficient"]) == (obj["strict_negative"],obj["unchanged_price_status"],obj["budget_covered"])
        assert d["applicable_to_frozen_execution"] == (obj["unchanged_price_status"] and obj["budget_covered"])
        assert d["negative_under_all_checks"] == obj["all_three"]
    # A positive perturbation beyond the exact closed fill edge changes a submitted limit decision.
    step = F(1, 10**12)
    assert check(status_t)["unchanged_price_status"] and not check(status_t+step)["unchanged_price_status"]
    assert check(sign_t-step)["upper_nav_delta"] < 0 == check(sign_t)["upper_nav_delta"] < check(sign_t+step)["upper_nav_delta"]
    row.update(candidate_result_sha256=candidate_hash, candidate_exact_fields_verified=True,
               terminal_distinct_positions=len(terminal_lots[0]), price_status_outside_edge_fails=True,
               fixed_flow_upper_nav_at_sign_radius=check(sign_t)["upper_nav_delta"])
    args.output.write_text(json.dumps(exact(row), indent=2, sort_keys=True) + "\n")


if __name__ == "__main__":
    main()

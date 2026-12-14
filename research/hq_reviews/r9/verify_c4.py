"""Offline reconciliation of published C4 aggregates. No archive or market feed."""
import argparse
import hashlib
import json
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from pathlib import Path

DIGESTS = {
    "c4-result.json": "6fe5d5d641b11e2f7dd7e8863a6ba607bb86bb7400510b7274f6138d5612b06b",
    "independent-ledger.json": "1f6fa67e909065e83523921e86c600dae66d1ad0e124b426b2bf6ef46adf1a48",
}
FEE = Q(3, 10000)


def check(test, name):
    if not test:
        raise ValueError(name)


def dec(v):
    return D(v.numerator) / v.denominator


def verify(folder):
    raw = {f: (folder / "evidence" / f).read_bytes() for f in DIGESTS}
    for f, data in raw.items():
        check(hashlib.sha256(data).hexdigest() == DIGESTS[f], "SHA-256 " + f)
    result = json.loads(raw["c4-result.json"])
    outcome = json.loads(raw["independent-ledger.json"])["outcome"]
    check(result["late_request_count"] == result["late_issue_count"] == 1, "receipt")
    check(result["status"] == "complete" and result["confirmed_through"] == "2021-08-31", "dates")
    check(Q(result["july_nav_usd"]) == Q(outcome["july"]["nav"]) == Q("99883.429057"), "July")
    check(outcome["rights_to_cash_tamper_rejected"], "cash control")
    check(set(result["roles"]) == set(outcome["branches"]) == set("JFMS"), "roles")
    gross, nav, payoff = {}, {}, {}
    for k in "JFMS":
        row, ref = outcome["branches"][k], result["roles"][k]
        check(row["calendar_rows"] == 44 and ref["daily_mark_count_after_signal"] == 22, k)
        check(row["august_orders"] == row["august_fills"] == ref["orders_filled"]
              == ref["orders_submitted"] and not row["august_refusals"], k)
        check(Q(row["august_ordered_buy_units"]) == Q(row["august_filled_buy_units"])
              == Q(ref["lots_filled"]) == Q(ref["lots_submitted"]), k)
        check(row["august_ordered_sale_units"] == row["august_filled_sale_units"]
              == ref["sell_fills"] == 0, k)
        check(ref["risk_passed"] and outcome["risk_passed"][k]["passed"], k)
        gross[k] = b = Q(row["august_turnover"])
        check(b == Q(ref["gross_buys_usd"]) == Q(row["gross_buys"]) > 0, k)
        check(b * FEE == Q(row["august_fees"]) == Q(ref["buy_fees_usd"]), k)
        proceeds = Q(0)
        for src, dst in (("bought_payments", "payments_on_bought_lots_usd"),
                         ("bought_claims", "receivables_on_bought_lots_usd"),
                         ("bought_closing_value", "marked_bought_lots_usd")):
            check(Q(row[src]) == Q(ref[dst]), k + " " + src)
            proceeds += Q(row[src])
        payoff[k] = proceeds - b * (1 + FEE)
        check(payoff[k] == Q(row["purchase_payoff"]) == Q(ref["purchase_payoff_usd"]), k)
        for part, value in row["components"].items():
            check(Q(value) == Q(ref["nav_components_usd"][part]), k + " " + part)
        nav[k] = sum(map(Q, row["components"].values()))
        check(nav[k] == Q(row["nav"]) == Q(ref["nav_components_usd"]["nav_usd"]), k)
    common = {nav[k] - payoff[k] for k in nav}
    check(common == {Q("99814.361557")}, "common terminal value")
    print("common NAV excluding new basket payoff (USD)", dec(common.pop()))
    passed = True
    for k in "FMS":
        key = "J-" + k
        x, y = result["contrasts"][key], outcome["contrasts"][key]
        delta = nav["J"] - nav[k]
        comp = min(gross["J"], gross[k]) * (payoff["J"] / gross["J"] - payoff[k] / gross[k])
        vol = delta - comp
        log = dec(nav["J"] / nav[k]).ln()
        check(delta == payoff["J"] - payoff[k] == Q(x["nav_delta_usd"]) == Q(y["delta_nav_usd"]), key)
        check(comp == Q(x["composition_usd"]) == Q(y["composition_usd"]), key)
        check(vol == Q(x["volume_usd"]) == Q(y["volume_usd"]), key)
        check(abs(log - D(x["log_growth_delta"])) < D("1e-48")
              and abs(log - D(y["delta_log"])) < D("1e-48"), key)
        check(x["different_execution"] == y["different_execution"], key)
        passed &= x["different_execution"] and delta > 0 and (k != "M" or comp > 0)
        print(f"{key} NAV={dec(delta):+.6f} log={log:+.12f} composition={dec(comp):+.6f} volume={dec(vol):+.6f}")
    # Algebra at fixed fills and all later flows, without running a different policy.
    db = gross["J"] - gross["F"]
    intercept = nav["J"] - nav["F"] + FEE * db
    check((intercept, db) == (Q("-1.5175"), Q("3.89")), "fee identity")
    check(passed is False and result["extension_review_criteria_met"] is False, "J1 section 4")
    print(f"J-F at fixed fills in USD = {dec(intercept)} - {dec(db)} * fee_rate")
    print("PASS aggregates, extension blocked")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("c4", type=Path)
    with localcontext() as ctx:
        ctx.prec = 70
        verify(parser.parse_args().c4)

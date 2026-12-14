"""Rebuild cash, positions, rights and returns from a previously delivered C4 slice."""

import argparse
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date
from decimal import Decimal as D, localcontext
from fractions import Fraction
from hashlib import file_digest
import json
from pathlib import Path
import pickle

import pandas as pd


FIRST, SECOND, END = (date.fromisoformat(x) for x in ("2021-06-30", "2021-07-30", "2021-08-31"))
TRADE = {
    date(2021, 7, 1): FIRST,
    date(2021, 8, 2): SECOND,
}
AUGUST = date(2021, 8, 2)
FEE = D("0.0003")
MARK = "nominal_close_candidate_usd"
PARTS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")
ROLES = ("J", "M", "S", "F")


def require(condition, label):
    if not condition:
        raise ValueError(label)


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def json_at(path):
    return json.loads(path.read_bytes())


def position_update(positions, name, amount):
    require(amount >= 0, "negative inventory")
    if amount:
        positions[name] = amount
    else:
        positions.pop(name, None)


def payoff(held, prices, gross, commission, paid, claims):
    marked = sum((held[name] * prices[name] for name in sorted(held)), D(0))
    receivables = sum(claims.values(), D(0))
    return marked + paid + receivables - gross - commission, marked, receivables


def replay(tape, orders, book, end):
    marks, events, _, calendar, releases, _, halts, tradable, *_ = tape
    sessions = tuple(day for day in calendar if FIRST <= day <= end)
    if end == END:
        require(sum(day > SECOND for day in sessions) == 22 and sum(day > AUGUST for day in sessions) == 21, "C4 calendar")
    rows = {date.fromisoformat(row["date"]): row for row in book["daily"]}
    require(tuple(rows) == sessions, "reported calendar")
    cash, peak = D(100000), D(100000)
    window_peak, peak_to_trough = None, D(0)
    positions, pending, rights = {}, defaultdict(D), {}
    sale_log, event_log, fill_log = defaultdict(list), [], []
    cohort, cohort_payment = {}, {}
    gross = buy_fees = paid_cohort = D(0)
    recent_turnover = recent_fees = D(0)
    recent_refused = Counter()
    initial_buys = {}
    achieved = None
    for day in sessions:
        day_s = str(day)
        cash_open = cash
        pending_open = sum(pending.values(), D(0))
        released = pending.pop(day, D(0))
        cash += released
        prices = {name: D(str(v)) for name, v in marks.loc[pd.Timestamp(day), MARK].dropna().items()}
        events_today = events.get(day, {})
        accrued = D(0)
        for name in sorted(positions.keys() & events_today.keys()):
            event = events_today[name]
            require(not (event.basis_failure or event.cash_failure), "unresolved right")
            opening = positions[name]
            ratio = D(str(event.split_ratio))
            rate = D(str(event.cash_usd)) if event.cash_usd else D(0)
            pay_day = pd.Timestamp(event.payable_on).date() if rate else None
            require(ratio > 0 and rate >= 0 and (ratio == 1 or not rate), "unsupported corporate event")
            event_log.append({
                "date": day_s, "security_id": name, "event_type": event.event_type,
                "status": event.event_status, "opening_lots": opening,
                "cash_per_share_usd": rate, "payable_on": str(pay_day) if rate else None,
                "split_ratio": ratio,
            })
            position_update(positions, name, opening * ratio)
            if name in cohort:
                position_update(cohort, name, cohort[name] * ratio)
            if rate:
                key = (name, day, pay_day)
                require(pay_day is not None and key not in rights, "missing or duplicated rights date")
                rights[key] = opening * rate
                accrued += rights[key]
                if name in cohort:
                    cohort_payment[key] = cohort[name] * rate
        require(positions.keys() <= prices.keys(), "missing position close")
        buy_outflow = sales_receivable = D(0)
        diagnostics = []
        if day in TRADE and TRADE[day] in orders:
            signal = TRADE[day]
            for name, q, limit in orders[signal]:
                price = prices.get(name)
                event = events_today.get(name)
                halt = (day, name) in halts
                access = (day, name) in tradable
                fee = None
                if halt:
                    reason = "source_halt_at_close"
                elif not access:
                    reason = "no_independent_positive_volume_on_session"
                elif price is None or (event is not None and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
                    reason = "unknown_price_or_event"
                elif (q > 0 and price > limit) or (q < 0 and price < limit):
                    reason = "outside_presubmitted_limit"
                elif q > 0 and q * price * (1 + FEE) > cash:
                    reason = "insufficient_settled_cash"
                else:
                    require(q and price > 0 and int(q) == q, "invalid nominal fill")
                    reason = "filled"
                    fee = abs(q) * price * FEE
                    fill_log.append((day_s, name, q, price, fee))
                    position_update(positions, name, positions.get(name, D(0)) + q)
                    if day == AUGUST:
                        recent_turnover += abs(q) * price
                        recent_fees += fee
                    if q > 0:
                        outflow = q * price + fee
                        cash -= outflow
                        buy_outflow += outflow
                        if day == AUGUST:
                            require(name not in cohort, "duplicate August buy")
                            initial_buys[name] = cohort[name] = q
                            gross += q * price
                            buy_fees += fee
                    else:
                        release = releases[day]
                        require(release > day, "sale release at or before execution")
                        net = -q * price - fee
                        pending[release] += net
                        sales_receivable += net
                        sale_log[str(release)].append({
                            "execution_day": day_s, "security_id": name,
                            "net_sale_receivable_usd": net,
                        })
                diagnostics.append({
                    "security_id": name, "lots": q, "limit_usd": limit, "modeled_close_usd": price,
                    "native_trade_access": access, "source_halt": halt, "fee_usd": fee, "status": reason,
                })
                if day == AUGUST and reason != "filled":
                    recent_refused[reason] += 1
            expected_counts = dict(Counter(line["status"] for line in diagnostics))
            recorded = book["execution"][str(signal)]
            same_entries(diagnostics, recorded["orders"], "submitted order outcomes")
            require(recorded["scheduled_close"] == day_s and recorded["status_counts"] == expected_counts, "execution totals")
        due = tuple(key for key in rights if key[2] <= day)
        paid = sum((rights.pop(key) for key in due), D(0))
        paid_cohort += sum((cohort_payment.pop(key, D(0)) for key in due), D(0))
        cash += paid
        unsettled = sum(pending.values(), D(0))
        claims = sum(rights.values(), D(0))
        marked = sum((positions[name] * prices[name] for name in sorted(positions)), D(0))
        nav = cash + unsettled + claims + marked
        peak = max(peak, nav)
        if day >= SECOND:
            window_peak = max(window_peak, nav) if window_peak is not None else nav
            peak_to_trough = max(peak_to_trough, 1 - nav / window_peak)
        daily = {
            "date": day_s, **dict(zip(PARTS, (cash, unsettled, claims, marked), strict=True)),
            "nav_usd": nav, "position_count": len(positions), "receivable_count": len(rights),
            "drawdown": 1 - nav / peak,
        }
        if day == AUGUST:
            achieved = {
                "positions": dict(positions),
                "weights": {name: float(q * prices[name] / nav) for name, q in positions.items()},
                "nav_after_marked_cost": nav,
                "settled_cash_after": cash,
            }
        same_entries([daily], [rows[day]], f"daily cash classification {day}")
        if day_s in book["checkpoints"]:
            checkpoint = book["checkpoints"][day_s]
            same_entries([daily], [{f: checkpoint[f] for f in daily}], f"checkpoint values {day}")
            require({name: D(q) for name, q in checkpoint["positions"].items()} == positions, f"checkpoint positions {day}")
        movements = {
            "prior_settled_cash_usd": cash_open, "prior_unsettled_sales_usd": pending_open,
            "new_sale_receivable_usd": sales_receivable, "sale_proceeds_released_at_open_usd": released,
            "settled_cash_at_open_after_release_usd": cash_open + released,
            "buy_cash_outflow_usd": buy_outflow, "dividends_accrued_usd": accrued,
            "dividends_paid_usd": paid, "settled_cash_at_close_usd": cash,
            "unsettled_sales_at_close_usd": unsettled, "dividend_receivables_at_close_usd": claims,
            "marked_positions_at_close_usd": marked, "nav_at_close_usd": nav,
        }
        same_entries([movements], [book["cash_transitions"][day_s]], f"cash posting {day}")
    expected_claim_log = [
        {"security_id": name, "ex_date": str(ex), "payable_on": str(pay), "receivable_usd": value}
        for (name, ex, pay), value in sorted(rights.items())
    ]
    same_entries(event_log, book["dated_rights"], "dated rights")
    same_entries(expected_claim_log, book["open_dividends"], "open claims")
    require(len(fill_log) == len(book["fills"]), "fill count")
    for one, two in zip(fill_log, book["fills"], strict=True):
        require(one[:2] == tuple(two[:2]) and one[2:] == tuple(D(v) for v in two[2:]), "fill tape")
    actual_sale = book["sale_proceeds_by_release"]
    require(sale_log.keys() == actual_sale.keys(), "sale schedule")
    for day in sale_log:
        same_entries(sale_log[day], actual_sale[day], "sale postings")
    v, cohort_value, cohort_claims = payoff(cohort, prices, gross, buy_fees, paid_cohort, cohort_payment)
    aug_orders = orders.get(SECOND, ())
    aug_fills = [row for row in fill_log if row[0] == str(AUGUST)]
    return {
        "calendar_rows": len(rows), "nav": nav, "components": {field: daily[field] for field in PARTS},
        "gross_buys": gross, "purchase_payoff": v,
        "bought_closing_value": cohort_value, "bought_claims": cohort_claims, "bought_payments": paid_cohort,
        "bought_lots": initial_buys, "terminal_lots": cohort,
        "buy_fees": buy_fees, "august_turnover": recent_turnover, "august_fees": recent_fees,
        "august_refusals": recent_refused, "window_drawdown": peak_to_trough,
        "august_orders": len(aug_orders), "august_fills": len(aug_fills),
        "august_ordered_buy_units": sum(q for _, q, _ in aug_orders if q > 0),
        "august_ordered_sale_units": sum(-q for _, q, _ in aug_orders if q < 0),
        "august_filled_buy_units": sum(q for _, _, q, _, _ in aug_fills if q > 0),
        "august_filled_sale_units": sum(-q for _, _, q, _, _ in aug_fills if q < 0),
        "achieved": achieved,
    }


def same_entries(reconstructed, supplied, label):
    require(len(reconstructed) == len(supplied), label)
    for expected, observed in zip(reconstructed, supplied, strict=True):
        require(expected.keys() == observed.keys(), label)
        for key, value in expected.items():
            raw = observed[key]
            actual = D(raw) if isinstance(value, D) and raw is not None else raw
            require(actual == value, f"{label} / {key}")


def saved_orders(first, second=None):
    rows_by_day = {FIRST: first}
    if second is not None:
        rows_by_day[SECOND] = second
    return {day: [(name, D(size), D(limit)) for name, size, limit in rows] for day, rows in rows_by_day.items()}


def reclassify(book, day):
    modified = deepcopy(book)
    point = next(row for row in modified["daily"] if row["date"] == day)
    original_nav = point["nav_usd"]
    require(D(point["dividend_receivables_usd"]) >= D("0.01"), "test needs at least one cent of rights")
    point["dividend_receivables_usd"] = str(D(point["dividend_receivables_usd"]) - D("0.01"))
    point["settled_cash_usd"] = str(D(point["settled_cash_usd"]) + D("0.01"))
    require(point["nav_usd"] == original_nav and sum(D(point[key]) for key in PARTS) == D(original_nav), "mutation preserves NAV")
    return modified


def contrast(candidate, control, basis):
    left, right = candidate["nav"], control["nav"]
    nav = Fraction(left) - Fraction(right)
    value = Fraction(candidate["purchase_payoff"]) - Fraction(control["purchase_payoff"])
    require(nav == value, "NAV contrast versus purchase payoff")
    left_gross, right_gross = (Fraction(record["gross_buys"]) for record in (candidate, control))
    composition = None
    if left_gross and right_gross:
        composition = min(left_gross, right_gross) * (
            Fraction(candidate["purchase_payoff"]) / left_gross
            - Fraction(control["purchase_payoff"]) / right_gross
        )
    component_deltas = {part: candidate["components"][part] - control["components"][part] for part in PARTS}
    require(sum(component_deltas.values()) == nav, "NAV contrast versus posting components")
    with localcontext() as precision:
        precision.prec = 50
        log_gap = (left / basis).ln() - (right / basis).ln()
    return {
        "delta_nav_usd": nav, "delta_log": log_gap, "component_deltas": component_deltas,
        "composition_usd": composition, "volume_usd": nav - composition if composition is not None else None,
        "different_execution": candidate["bought_lots"] != control["bought_lots"],
    }


def reached_risk(frozen, decision, common, achieved, recorded):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import review
    from threadpoolctl import threadpool_limits

    archive, signal = review.load_signal(frozen, decision, common)
    require(not archive.tape and signal.day == SECOND and signal.seed == 21869, "risk uses only frozen design cutoff")
    positions = achieved["positions"]
    require(positions == {name: D(q) for name, q in recorded["positions"].items()}, "risk attained positions")
    weights = achieved["weights"]
    require(weights == recorded["weights"] and achieved["nav_after_marked_cost"] == D(recorded["nav_usd"]), "risk attained weights and NAV")
    require(recorded["execution_session"] == str(AUGUST), "risk reference close")
    state = {key: value for key, value in achieved.items() if key != "positions"}
    with threadpool_limits(limits=1):
        names, history, law, covariance, *_ = archive.design_at(SECOND)
        require(archive.scenarios[str(SECOND)] == decision["scenarios"], "risk design provenance")
        model = review.run.p19.cash_prefix.DEVELOPMENT
        outcome = model.active_independent_assess(
            names, history, law, covariance, {"achieved": state},
            archive.profile, archive.config, 21869,
        )["achieved"]
    require(outcome == recorded["independent_risk"], "independent attained risk aggregates")
    thresholds = {
        "expected_shortfall": archive.profile["annual_loss_limit"],
        "var_upper_95": archive.profile["annual_loss_limit"],
        "tail_drawdown_constraint_value": archive.profile["drawdown_limit"],
        "annualized_volatility": archive.profile["annual_volatility_limit"],
        "risky_weight": archive.config["max_equity_fraction"],
        "largest_weight": archive.config["max_name_fraction"],
    }
    passes = all(outcome[field] <= bound + 1e-8 for field, bound in thresholds.items())
    require(passes == recorded["fixed_target_passed"], "attained risk threshold decision")
    return {"passed": passes, "profile_thresholds": thresholds, "metrics": outcome, "seed": 21869,
            "paths": archive.config["evaluation_paths"], "attained_positions": len(positions)}


def run(slice_file, expected_slice, frozen, books, july_only, review_risk=False):
    require(digest(slice_file) == expected_slice, "saved slice external hash")
    with slice_file.open("rb") as source:
        data = pickle.load(source)
    require(digest(slice_file) == expected_slice, "saved slice hash changed")
    tape = data.tape if hasattr(data, "tape") else data
    first = json_at(frozen / "first-decision.json")["package"]["orders"]
    common = json_at(frozen / "common-book.json")
    early = replay(tape, saved_orders(first), common, SECOND)
    if july_only:
        return {"july": {key: value for key, value in early.items() if not key.endswith("lots") and key != "achieved"}}
    decision = json_at(frozen / "second-decision.json")
    role_outputs = {}
    risk = {}
    tamper = None
    tests = []
    for role in ROLES:
        book = json_at(books / f"book-{decision['order_sha256_by_role'][role]}.json")
        orders = saved_orders(first, decision["orders"][role])
        role_outputs[role] = replay(tape, orders, book, END)
        executed = book["decisions"][str(SECOND)]["after_trade"]
        if review_risk:
            risk[role] = reached_risk(frozen, decision, common, role_outputs[role]["achieved"], executed)
        else:
            risk[role] = bool(executed["fixed_target_passed"])
        for row in reversed(book["daily"]):
            if D(row["dividend_receivables_usd"]) >= D("0.01"):
                tests.append((row["date"], role, book, orders))
                break
    if tests:
        day, role, book, orders = max(tests, key=lambda test: test[0])
        try:
            replay(tape, orders, reclassify(book, day), END)
        except ValueError as exc:
            require(f"daily cash classification {day}" in str(exc), "classification tamper failure elsewhere")
            tamper = {"day": day, "role": role}
        else:
            raise ValueError("rights-to-cash tamper accepted")
    basis = early["nav"]
    contrasts = {f"J-{role}": contrast(role_outputs["J"], role_outputs[role], basis) for role in ("F", "M", "S")}
    aggregate = {
        role: {key: value for key, value in outcome.items() if not key.endswith("lots") and key != "achieved"}
        for role, outcome in role_outputs.items()
    }
    return {"july": {"nav": basis, "marks": early["calendar_rows"]}, "branches": aggregate,
            "risk_passed": risk, "contrasts": contrasts,
            "rights_to_cash_tamper_rejected": tamper is not None, "rights_to_cash_control": tamper}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--slice", required=True, type=Path)
    parser.add_argument("--slice-sha256", required=True)
    parser.add_argument("--frozen", required=True, type=Path)
    parser.add_argument("--books", required=True, type=Path)
    parser.add_argument("--july-only", action="store_true")
    parser.add_argument("--risk", action="store_true")
    args = parser.parse_args()
    with localcontext() as precision:
        precision.prec = 40
        result = run(args.slice, args.slice_sha256, args.frozen, args.books, args.july_only, args.risk)
    print(json.dumps(result, sort_keys=True, default=str))

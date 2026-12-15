from collections import defaultdict
from copy import deepcopy
from decimal import Decimal as D, localcontext
from datetime import date
from hashlib import sha256
from pathlib import Path
import json
import sys

ZERO = D(0)
INITIAL = D(100000)
THRESHOLD = D(10000)
EFFECTIVE_HAIRCUT = D(".208")
RATE = D(".0003")


def require(ok, label):
    if not ok:
        raise ValueError(label)


def digest(value):
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def group(rows):
    by_day = defaultdict(list)
    for row in rows:
        by_day[row["day"]].append(row)
    return by_day


def set_quantity(held, name, value):
    require(value >= 0, "negative position")
    if value:
        held[name] = value
    else:
        held.pop(name, None)


def verify(trace, wire):
    marks = trace["daily_common"]
    dates = wire["dates"]
    require(dates == sorted(set(dates)) == [row["date"] for row in marks], "calendar")
    require((len(dates), dates[0], dates[-1]) == (253, "2018-04-30", "2019-05-01"), "window")
    day_set = set(dates)
    events = group(wire["events"])
    spinoffs = group(wire["spin_offs"])
    fractions = {(row["day"], row["parent"]): row["child"] for row in wire["split_fractions"]}
    for day in set(events) | set(spinoffs) | {day for day, _ in fractions}:
        require(day in day_set, "source outside date window")
    filled = defaultdict(list)
    for day, name, qty, price, fee in trace["fills_common"]:
        require(day in day_set, "fill outside date window")
        filled[day].append((name, D(qty), D(price), D(fee)))
    require(set(wire["releases"]) == {day for day, fills in filled.items() if any(qty < 0 for _, qty, _, _ in fills)}, "sales release coverage")

    held = {}
    open_claims = {}
    all_claims = {}
    sales = defaultdict(D)
    acq, paid, buys, gross_sales, fees, cash = ZERO, ZERO, ZERO, ZERO, ZERO, INITIAL
    paid_count = 0
    for day, row in zip(dates, marks, strict=True):
        cash += sales.pop(day, ZERO)
        for event in sorted(events[day], key=lambda item:item["id"]):
            name = event["id"]
            if name not in held:
                continue
            require(not (event["basis_failure"] or event["cash_failure"]), "unresolved held action")
            ratio = D(event["split_ratio"])
            amount = D(event["cash_usd"] or 0)
            require(ratio > 0 and not (ratio != 1 and amount), "split vs cash")
            qty = held[name] * ratio
            if (day, name) in fractions:
                lots, fractional = divmod(qty, D(1))
                if fractional:
                    identifier = fractions[day, name]
                    set_quantity(held, identifier, held.get(identifier, ZERO) + fractional)
                qty = lots
            set_quantity(held, name, qty)
            if amount:
                due = event["payable_on"]
                require(qty > 0 and amount > 0 and isinstance(due, str) and due >= day, "cash terms")
                require(str(date.fromisoformat(due)) == due, "cash payable date")
                tag = (day, name)
                require(tag not in all_claims, "duplicate entitlement")
                claim = {"due": due, "value": qty * amount, "paid": None}
                open_claims[tag] = all_claims[tag] = claim
                acq += claim["value"]
        for grant in sorted(spinoffs[day], key=lambda item:item["parent"]):
            parent, child = grant["parent"], grant["child"]
            if parent not in held:
                continue
            units = held[parent] * D(grant["numerator"]) / D(grant["denominator"])
            set_quantity(held, child, held.get(child, ZERO) + units)
        for name, qty, price, fee in filled[day]:
            value = qty * price
            require(qty != 0 and price > 0 and fee == abs(value)*RATE, "fill commission")
            fees += fee
            set_quantity(held, name, held.get(name, ZERO) + qty)
            if qty > 0:
                require(cash >= value+fee, "buy exceeds settled cash")
                buys += value
                cash -= value+fee
            else:
                release = wire["releases"][day]
                require(release > day, "sale financing date")
                gross_sales -= value
                sales[release] += -value-fee
        for tag, claim in list(open_claims.items()):
            if claim["due"] <= day:
                cash += claim["value"]
                paid += claim["value"]
                claim["paid"] = day
                del open_claims[tag]
                paid_count += 1
        rights = sum((claim["value"] for claim in open_claims.values()), ZERO)
        unsettled = sum(sales.values(), ZERO)
        require(cash >= 0, "negative settled cash")
        comparisons = {
            "settled_cash_usd": cash, "unsettled_sales_usd": unsettled,
            "dividend_receivables_usd": rights,
            "position_count": len(held), "receivable_count": len(open_claims),
        }
        for field, amount in comparisons.items():
            require(D(row[field]) == amount, f"{day}: independent {field} differs")
        require(cash+unsettled+rights+D(row["marked_positions_usd"]) == D(row["nav_usd"]), f"{day}: NAV")
    require(acq == rights+paid, "accrual/credits/outstanding")
    require(set(held) <= set(wire["terminal_marks"]), "terminal marks coverage")
    equity = sum((quantity*D(wire["terminal_marks"][name]) for name, quantity in held.items()), ZERO)
    nav = cash+unsettled+equity+rights
    require(equity == D(marks[-1]["marked_positions_usd"]) and nav == D(marks[-1]["nav_usd"]), "terminal marked holdings")
    aliases = {term["alias"] for term in wire["locked_dividends"]}
    locked_cash = {alias: held[alias]*D(wire["terminal_marks"][alias]) for alias in aliases if alias in held}
    locked_units = {grant["child"] for grants in spinoffs.values() for grant in grants} | set(fractions.values())
    locked_total = sum((held[name]*D(wire["terminal_marks"][name]) for name in locked_units if name in held), ZERO)
    if "locked_economic_value_usd" in marks[-1]:
        require(D(marks[-1]["locked_economic_value_usd"]) == locked_total, "stock economic holdings")
    a = trace["accounting_full_own_trace"]
    for field, amount in {
        "traded_notional_usd": buys+gross_sales, "fees_usd": fees,
        "released_dividend_claims": paid_count, "gross_distributions_usd": paid,
        "ending_receivables_usd": rights, "ending_unsettled_sales_usd": unsettled,
    }.items():
        require(D(a[field]) == amount, f"accounting differs: {field}")
    require(D(trace["fees_on_common_dates_usd"]) == fees, "trace fee aggregate")
    slack = THRESHOLD-(INITIAL-nav)-EFFECTIVE_HAIRCUT*equity
    require(not locked_cash, "protected shadow cash needs a separate stress treatment")
    release_dates = sorted((claim["due"], claim["paid"]) for claim in all_claims.values() if claim["paid"] is not None)
    open_due = sorted(claim["due"] for claim in open_claims.values())
    lags = [(date.fromisoformat(paid_day)-date.fromisoformat(due)).days for due,paid_day in release_dates]
    return {
        "modeled_release_calendar": {
            "first_paid": min((paid_day for _,paid_day in release_dates), default=None),
            "last_paid": max((paid_day for _,paid_day in release_dates), default=None),
            "released_at_scheduled_date": sum(lag == 0 for lag in lags),
            "max_calendar_delay_days": max(lags,default=None),
            "open_due_range": [open_due[0],open_due[-1]] if open_due else [],
        },
        "nav": str(nav), "cash": str(cash), "unsettled_sales": str(unsettled),
        "equity": str(equity), "rights": str(rights), "claims_open": len(open_claims),
        "rights_accrued": str(acq), "rights_paid": str(paid), "claims_accrued": len(all_claims),
        "claims_paid": paid_count, "turnover": str(buys+gross_sales), "fees": str(fees),
        "slack": str(slack), "margin_after_writeoff": str(slack-rights), "passes": rights <= slack,
        "locked_cash_at_terminal": "0", "locked_economic_value_in_equity":str(locked_total),
        "locked_economic_positions_count":len(locked_units & held.keys()),"daily_rows": len(marks),
    }


def audit(trace, wire, expected):
    require(digest(trace) == expected, "external trace SHA")
    with localcontext() as ctx:
        ctx.prec = 40
        result = verify(trace, wire)
        candidates = [i for i,row in enumerate(trace["daily_common"]) if D(row["dividend_receivables_usd"]) >= D(".01")]
        require(candidates, "no positive receivable for this mutation")
        changed = deepcopy(trace)
        mark = changed["daily_common"][candidates[-1]]
        mark["dividend_receivables_usd"] = str(D(mark["dividend_receivables_usd"])-D(".01"))
        mark["settled_cash_usd"] = str(D(mark["settled_cash_usd"])+D(".01"))
        try:
            verify(changed, wire)
        except ValueError as exc:
            require("independent settled_cash_usd differs" in str(exc), f"wrong mutation rejection: {exc}")
        else:
            raise ValueError("classification mutation accepted")
        result["nav_neutral_mutation_rejected"] = True
        result["trace_sha256"] = expected
        return result
from fractions import Fraction

folder=Path(sys.argv[1])
expected={
 "kelly-pair_24":"87397e04ac0ff52c56adb5516f826aaf785ce46cd5e97de0635913b24b19ebd3",
 "kelly-pair_34":"070a0f6d7ca0634ce0c087defaac0db877f914a948964822c333a113310f3674",
 "markowitz-pair_24":"7511bc6145a680ea15db07a4cb3e62c269ec75d77f89088f7cb8273d6adaf1f1",
}
run_status = json.loads((folder/"run-status.json").read_bytes())
require(run_status["status"]=="VERIFIED" and run_status["pending"] is None, "release status")
require(run_status["ledger_calls"]==run_status["verified"]==list(expected),"target execution sequence")
audit_results={}
for book, pin in expected.items():
    trace_data=(folder/f"{book}.trace.json").read_bytes()
    wire_data=(folder/f"{book}.witness.json").read_bytes()
    outcome_data=(folder/f"{book}.json").read_bytes()
    trace=json.loads(trace_data)
    wire=json.loads(wire_data)
    official=json.loads(outcome_data)
    require(sha256(trace_data).hexdigest()==wire["trace_sha256"]==official["trace_sha256"]==pin,"private trace provenance")
    result=audit(trace,wire,pin)
    pairs={
        "nav":"nav_usd","cash":"settled_cash_usd","unsettled_sales":"unsettled_sales_usd",
        "equity":"marked_positions_usd","rights":"dividend_receivables_usd","claims_open":"open_claims",
        "claims_paid":"paid_claims","rights_paid":"paid_dividends_usd",
        "turnover":"turnover_usd","fees":"fees_usd","slack":"slack_usd",
    }
    for obtained, saved in pairs.items():
        require(Fraction(result[obtained])==Fraction(official[saved]),f"summary mismatch {book}/{saved}")
    require(result["passes"] is official["passes_terminal_stress"], "writeoff decision")
    require(Fraction(10000)-Fraction(result["margin_after_writeoff"])==Fraction(official["loss_after_writeoff_usd"]), "stress amount")
    result["witness_sha256"]=sha256(wire_data).hexdigest()
    result["author_outcome_sha256"]=sha256(outcome_data).hexdigest()
    audit_results[book]=result
receipt={
 "status":"VERIFIED",
 "reviewed_revision":"18e89a41a3443a4f13a6cba834c1f00c0eb62b14",
 "review_script_sha256":sha256(Path(__file__).read_bytes()).hexdigest(),
 "daily_component_rows":sum(row["daily_rows"] for row in audit_results.values()),
 "canonical_trace_pins_verified":len(audit_results),"books":audit_results,
 "independent_real_ledger_calls":0,"window":["2018-04-30","2019-05-01"],
 "rights_reclassified_test_usd":"0.01","writer_receipt_scope":"model settlement only",
}
print(json.dumps(receipt,sort_keys=True,indent=2))


"""Сверить исполнение исходных и дополнительных лотов по общей номинальной ленте М05"""

from argparse import ArgumentParser
from collections import Counter
from datetime import date
from decimal import Decimal as D, getcontext, ROUND_FLOOR
from hashlib import sha256
from pathlib import Path
import json
import numpy as np
import pandas as pd
import replay as annual

getcontext().prec = 40
parser = ArgumentParser(description=__doc__)
parser.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
parser.add_argument("--check", action="store_true")
args = parser.parse_args()
stage = args.stage
root = stage.parent
read = lambda p: json.loads(p.read_bytes())
digest = lambda p: sha256(p.read_bytes()).hexdigest()
p = read(stage / "protocol.json")
out = read(stage / "result.json")
assert (
    digest(stage / "protocol.json")
    == "d6464acbd130049f47cd8999dac3f0419d5a971d7aec3ed33d6575c99836607d"
    == out["protocol_sha256"]
)
assert (
    digest(stage / "result.json") == "e10c713184d4a600035829aa91bb909750c104ca5435ef77f7b971c44487a22e"
)
p4dir = root / "holding_allocation_cash_prefix"
p5dir = root / "holding_allocation_lot_budget"
for k, f in [
    ("p4_protocol_sha256", p4dir / "protocol.json"),
    ("p4_runner_sha256", p4dir / "run.py"),
    ("p4_result_sha256", p4dir / "result.json"),
    ("p5_protocol_sha256", p5dir / "protocol.json"),
    ("p5_result_sha256", p5dir / "result.json"),
]:
    assert digest(f) == p[k]
p4 = read(p4dir / "result.json")
p5 = read(p5dir / "result.json")
signal = date.fromisoformat(p["case"]["signal"])
execute = date.fromisoformat(p["case"]["execution"])
nav = D(p["case"]["starting_nav_and_settled_cash_usd"])
fee = D(p["case"]["fee_bps"]) / 10000
rule = read(Path("research/stages/s06/scenarios/protocol.json"))
tape, windows, _, _ = annual.native_inputs(signal, date(2021, 12, 31), rule)
marks, events, signals, clock, _, _, halts, active, _, _ = tape
benchpath = Path(read(annual.HERE / "price_protocol.json")["benchmark"])
bench = pd.read_csv(benchpath, parse_dates=["date"]).set_index("date").adjusted_close
market = read(annual.HERE / "calibration.json")["regimes"][1]["levels"]
assert (
    market[0] == 1
    and list(clock)[:2] == [signal, execute]
    and out["scenario"] == p4["scenarios"][str(signal)]
)
scale = market[1] / (float(bench.loc[pd.Timestamp(execute)]) / float(bench.loc[pd.Timestamp(signal)]))
rawsig = signals[signal].set_index("security_id")["close_nominal_candidate_usd"]
floor = {k: (D(n), D(l)) for k, n, l in p4["first_admission"]["packages"]["uniform"]["orders"]}
budget = {
    r["security_id"]: (D(r["budget_lots"]), D(r["limit_usd"]))
    for r in p5["rounding"]["orders"]
    if r["budget_lots"]
}
assert set(floor) <= set(budget)
arm_orders = {"floor": floor, "budget": budget}
result = {}
executed = {}
metadata = {}
for arm, orders in arm_orders.items():
    book = out["books"][arm]
    exp = book["execution"][str(signal)]
    entries = {x["security_id"]: x for x in exp["orders"]}
    assert set(entries) == set(orders) and len(entries) == len(exp["orders"])
    assert {k: (D(q), D(l)) for k, q, l in out["source_batches"][arm]["orders"]} == orders
    assert len(book["daily"]) == 2 and all(
        x == 0 for x in (len(book["dated_rights"]), len(book["sale_proceeds_by_release"]))
    )
    executed[arm] = {}
    cash = nav
    holdings = {}
    gross = D(0)
    fees = D(0)
    reserve = D(0)
    planned = D(0)
    rejected = {}
    buys = []
    for k, (q, lim) in orders.items():
        smark = D(str(rawsig[k]))
        limit = (smark * D("1.05")).quantize(D(".01"), rounding=ROUND_FLOOR)
        assert lim == limit
        px = D(
            str(
                float(
                    np.round(
                        marks.at[(pd.Timestamp(execute), k), "nominal_close_candidate_usd"] * scale, 2
                    )
                )
            )
        )
        assert (execute, k) in active and (execute, k) not in halts
        event = events.get(execute, {}).get(k)
        assert event is None or (
            not event.basis_failure and not event.cash_failure and event.split_ratio == 1
        )
        reserve += q * lim * (1 + fee)
        planned += q * smark
        assert (
            D(entries[k]["lots"]) == q
            and D(entries[k]["modeled_close_usd"]) == px
            and D(entries[k]["limit_usd"]) == limit
            and entries[k]["native_trade_access"]
            and not entries[k]["source_halt"]
        )
        if px <= lim:
            paid = q * px
            commission = paid * fee
            cash -= paid + commission
            gross += paid
            fees += commission
            holdings[k] = q
            assert (
                cash >= 0 and entries[k]["status"] == "filled" and D(entries[k]["fee_usd"]) == commission
            )
            buys.append((str(execute), k, q, px, commission))
            executed[arm][k] = q
        else:
            rejected[k] = q
            executed[arm][k] = D(0)
            assert entries[k]["status"] == "outside_presubmitted_limit" and entries[k]["fee_usd"] is None
        metadata[k] = (smark, px)
    assert sorted(buys) == sorted((d, k, D(q), D(px), D(f)) for d, k, q, px, f in book["fills"])
    end = book["daily"][-1]
    assert (
        str(execute) == end["date"]
        and D(end["settled_cash_usd"]) == cash
        and D(end["marked_positions_usd"]) == gross
        and D(end["unsettled_sales_usd"]) == D(end["dividend_receivables_usd"]) == 0
        and D(end["nav_usd"]) == cash + gross == nav - fees
    )
    assert holdings == {k: D(q) for k, q in book["checkpoints"][str(execute)]["positions"].items()}
    summary = out["summary"][arm]
    assert (
        len(orders),
        len(holdings),
        len(rejected),
        sum(n for n, _ in orders.values()),
        sum(holdings.values()),
        sum(rejected.values()),
        planned,
        reserve,
        gross,
        fees,
        gross + fees,
    ) == tuple(
        D(summary[k])
        for k in (
            "processed_orders",
            "filled_orders",
            "refused_orders",
            "submitted_lots",
            "filled_lots",
            "refused_lots",
            "signal_marked_usd",
            "limit_cash_reserve_usd",
            "gross_execution_usd",
            "fees_usd",
            "cash_outflow_usd",
        )
    )
    if arm == "floor":
        ref = p4["books"]["uniform"]
        assert (
            exp == ref["execution"][str(signal)]
            and book["fills"] == [r for r in ref["fills"] if r[0] == str(execute)]
            and book["daily"] == [r for r in ref["daily"] if r["date"] <= str(execute)]
        )
    result[arm] = {
        "n_orders": len(orders),
        "n_fills": len(holdings),
        "n_lots_filled": sum(holdings.values()),
        "rejected": rejected,
        "planned": planned,
        "gross": gross,
        "fees": fees,
        "free_cash": cash,
        "closing_nav": cash + gross,
    }
comp = out["comparison"]
rows = {x["security_id"]: x for x in comp["by_name"]}
assert set(rows) == set(budget)
common_diff = D(0)
add_cash = D(0)
add_mark = D(0)
add_units = D(0)
submitted_delta = D(0)
for k, (qb, lim) in budget.items():
    qf = floor.get(k, (D(0), None))[0]
    f1 = executed["floor"].get(k, D(0))
    f2 = executed["budget"][k]
    mark, px = metadata[k]
    add = qb - qf
    assert add in (0, 1) and f2 in (0, qb) and f1 in (0, qf)
    f2common = min(f2, qf)
    extra = f2 - f2common
    dc = (f2common - f1) * px
    submitted_delta += add
    add_units += extra
    common_diff += dc
    add_cash += extra * px
    add_mark += extra * mark
    r = rows[k]
    assert (extra, f1, f2common, extra * mark, extra * px, dc, (f2 - f1) * px) == tuple(
        D(r[key])
        for key in (
            "added_filled_lots",
            "floor_filled_lots",
            "budget_common_filled_lots",
            "added_filled_at_signal_marks_usd",
            "added_filled_gross_usd",
            "common_filled_gross_change_usd",
            "gross_change_usd",
        )
    )
    if k in floor:
        assert f1 == f2common and r["shared_evidence_matches"] and r["common_fill_preserved"]
denom = result["budget"]["planned"] - result["floor"]["planned"]
gross = result["budget"]["gross"] - result["floor"]["gross"]
assert denom == D("1389.45") and gross == add_cash + common_diff
assert (
    len(floor),
    submitted_delta,
    add_units,
    add_mark,
    add_cash,
    common_diff,
    gross,
    gross / denom,
    add_mark / denom,
) == tuple(
    D(comp[k])
    for k in (
        "shared_order_count",
        "added_submitted_lots",
        "added_filled_lots",
        "added_filled_at_signal_marks_usd",
        "added_filled_gross_usd",
        "common_filled_gross_change_usd",
        "gross_change_usd",
        "gross_change_over_added_planned_signal_marked",
        "added_filled_signal_marked_over_added_planned_signal_marked",
    )
)
assert (
    out["status"] == "complete"
    and comp["shared_order_exceptions"] == []
    and comp["source_price_missing_names"] == []
    and comp["nested_execution_confirmed"]
)
receipt = {
    "protocol_sha256": digest(stage / "protocol.json"),
    "result_sha256": digest(stage / "result.json"),
    "books": result,
    "common_orders": len(floor),
    "added_planned_lots": submitted_delta,
    "added_filled_lots": add_units,
    "additional_planned_at_signal_marks_usd": denom,
    "additional_filled_at_signal_marks_usd": add_mark,
    "additional_filled_at_execution_usd": add_cash,
    "common_gross_difference_usd": common_diff,
    "gross_difference_over_planned_signal_marks": gross / denom,
    "added_filled_share_at_signal_marks": add_mark / denom,
}
payload = json.dumps(receipt, default=str, indent=2, ensure_ascii=False) + "\n"
if args.check:
    assert payload == Path(__file__).with_name("independent_result.json").read_text()
    print(sha256(payload.encode()).hexdigest())
else:
    print(payload, end="")

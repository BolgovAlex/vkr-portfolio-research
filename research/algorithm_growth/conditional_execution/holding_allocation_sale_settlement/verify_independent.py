"""Независимый учет продажи, перехода чистой выручки в кассу и дивидендных прав по исходной ленте М05"""

from pathlib import Path
from hashlib import sha256
from decimal import Decimal as D, getcontext, ROUND_CEILING
from datetime import date
from collections import Counter, defaultdict
from argparse import ArgumentParser
import csv, json
import pandas as pd
import numpy as np
import replay as annual

getcontext().prec = 50
parser = ArgumentParser(
    description="Независимая сверка кассы, продаж и дивидендов по исходной ленте М05"
)
parser.add_argument("--stage", type=Path, default=Path(__file__).resolve().parent)
parser.add_argument("--check", action="store_true", help="Сверить независимую квитанцию с сохраненной")
args = parser.parse_args()
stage = args.stage.resolve()
raw = Path.cwd()
read = lambda p: json.loads(p.read_bytes())
sha = lambda p: sha256(p.read_bytes()).hexdigest()
dt = date.fromisoformat
p = read(stage / "protocol.json")
assert sha(stage / "protocol.json") == "21239459b8d1763878fa4836da3d5145a05a653a8e2a39e19139a5f1f92ebddd"
p4dir = stage.parent / "holding_allocation_cash_prefix"
for name, path in [
    ("p4_result_sha256", "result.json"),
    ("p4_protocol_sha256", "protocol.json"),
    ("p4_runner_sha256", "run.py"),
]:
    assert sha(p4dir / path) == p[name]
p4 = read(p4dir / "result.json")
prior = p4["books"]["growth_floor"]
called = p["case"]
first, sale, day1, day2, end = map(
    dt,
    [
        called["first_signal"],
        called["sale_signal"],
        called["first_execution"],
        called["sale_execution"],
        called["last_mark"],
    ],
)
cal = raw / "research/stages/s04/next/trade_dates.csv"
assert sha(cal) == p["calendar_sha256"]
ledger_cal = {dt(r["trade_date"]): r for r in csv.DictReader(cal.open())}
row = ledger_cal[day2]
contract, available = dt(row["candidate_settlement_date"]), dt(row["candidate_first_open_with_proceeds"])
assert contract == dt(called["candidate_settlement"]) and available == dt(
    called["first_open_with_proceeds"]
)
rule = read(raw / "research/stages/s06/scenarios/protocol.json")
tape, _, _rights_module, _ = annual.native_inputs(first, date(2021, 12, 31), rule)
marks, events, signals, clocks, release, _, halts, traded, _, _ = tape
days = [d for d in clocks if d <= end]
assert len(days) == 24 and days == sorted(days) and release[day2] == available
case = read(annual.HERE / "calibration.json")["regimes"][1]
spec = read(annual.HERE / "price_protocol.json")
bench = pd.read_csv(raw / spec["benchmark"], parse_dates=["date"]).set_index("date").adjusted_close
spots = [float(bench.loc[pd.Timestamp(d)]) for d in days]
factors = {d: case["levels"][i] / (spots[i] / spots[0]) for i, d in enumerate(days)}


def quote(day, k):
    rawprice = marks.at[(pd.Timestamp(day), k), "nominal_close_candidate_usd"]
    fac = factors[day]
    return D(str(np.round(rawprice * fac, 2) if fac != 1 else rawprice))


fee = D(3) / 10000
original = p4["first_admission"]["packages"]["growth_floor"]["orders"]
pending_orders = {day1: {k: (D(q), D(l)) for k, q, l in original}}
positions = Counter()
cash = D(100000)
unsettled = defaultdict(D)
claims = []
fees = D(0)
sold_gross = D(0)
sold_fee = D(0)
receipts = {}
daily = {}
fills = []
orders_by_trade = {}
issues = []
paid_total = D(0)
all_fills = Counter()
for day in days:
    transferred = unsettled.pop(day, D(0))
    cash += transferred
    for k, e in events.get(day, {}).items():
        if k not in positions:
            continue
        assert not e.basis_failure and not e.cash_failure and e.split_ratio == 1
        if e.cash_usd:
            assert e.event_type == "dividends"
            amount = D(str(e.cash_usd)) * positions[k]
            present = (day, k, positions[k], D(str(e.cash_usd)), e.payable_on.date())
            issues.append(present)
            claims.append((e.payable_on.date(), amount))
    if day in pending_orders:
        batch = pending_orders[day]
        ans = []
        for k, (q, l) in sorted(batch.items()):
            px = quote(day, k)
            assert (day, k) not in halts and (day, k) in traded
            works = px <= l if q > 0 else px >= l
            if works:
                cost = abs(q) * px
                charge = cost * fee
                fees += charge
                if q > 0:
                    assert cash >= cost + charge
                    cash -= cost + charge
                else:
                    assert positions[k] >= abs(q)
                    sold_gross += cost
                    sold_fee += charge
                    unsettled[available] += cost - charge
                positions[k] += q
                if positions[k] == 0:
                    del positions[k]
                fills.append((str(day), k, q, px, charge))
                all_fills[day] += 1
            else:
                charge = None
            ans.append((k, q, l, px, charge, "filled" if works else "outside_presubmitted_limit"))
        orders_by_trade[str(day)] = ans
    paid = sum((x for d, x in claims if d <= day), D(0))
    cash += paid
    paid_total += paid
    claims = [(d, x) for d, x in claims if d > day]
    stocks = sum((q * quote(day, k) for k, q in positions.items()), D(0))
    rights = sum((x for _, x in claims), D(0))
    not_free = sum(unsettled.values(), D(0))
    total = cash + stocks + not_free + rights
    cash_withheld = sum((net for release_day, net in unsettled.items()), D(0))
    assert cash + cash_withheld == total - stocks - rights
    today = {
        "settled_cash_usd": cash,
        "unsettled_sales_usd": not_free,
        "dividend_receivables_usd": rights,
        "marked_positions_usd": stocks,
        "nav_usd": total,
        "position_count": len(positions),
        "receivable_count": len(claims),
        "positions": dict(positions),
    }
    daily[str(day)] = today
    if day <= sale:
        saved = next(r for r in prior["daily"] if r["date"] == str(day))
        assert all(today[k] == D(saved[k]) for k in today if k != "positions")
        if str(day) in prior["checkpoints"]:
            assert {k: D(q) for k, q in prior["checkpoints"][str(day)]["positions"].items()} == dict(
                positions
            )
    if day == sale:
        assert len(positions) == 15 and cash == D("99592.687843") and rights == D(".7825")
        pending_orders[day2] = {
            k: (-q, (quote(day, k) * D(".95")).quantize(D(".01"), rounding=ROUND_CEILING))
            for k, q in positions.items()
        }
    if day >= day2:
        receipts[str(day)] = dict(
            added_to_spendable_cash_from_sales=transferred,
            dividend_paid=paid,
            **{k: v for k, v in today.items() if k != "positions"},
        )
assert all_fills[day1] == 15 and paid_total == D(".52")
assert sold_gross > 0
assert all(
    not row["added_to_spendable_cash_from_sales"] for day, row in receipts.items() if dt(day) < available
)
assert (
    daily[str(contract)]["unsettled_sales_usd"] == sold_gross - sold_fee
    and receipts[str(available)]["added_to_spendable_cash_from_sales"] == sold_gross - sold_fee
    and daily[str(available)]["unsettled_sales_usd"] == 0
)
assert (
    daily[str(available)]["settled_cash_usd"] - daily[str(contract)]["settled_cash_usd"]
    == sold_gross - sold_fee
)
assert (
    daily[str(available)]["nav_usd"] - daily[str(contract)]["nav_usd"]
    == daily[str(available)]["marked_positions_usd"] - daily[str(contract)]["marked_positions_usd"]
)
assert daily[str(available)]["dividend_receivables_usd"] == D(".2625")
out = read(stage / "result.json")
assert sha(stage / "result.json") == "e5bb0662afd7bc47b008ca8d0fd473012a5e857c4698349229920a2edb685eee"
assert (
    out["purchase_after_sale_tested"] is False
    and out["status"] == "complete"
    and all(out["settlement_checks"].values())
)
assert out["sale_release_calendar"] == row and out["first_prefix_matches_p4_through"] == str(sale)
book = out["book"]
assert len(book["daily"]) == len(daily)
for x in book["daily"]:
    day = x["date"]
    assert {k: D(v) for k, v in x.items() if k not in ("date", "drawdown")} == {
        k: D(v) for k, v in daily[day].items() if k != "positions"
    }
for day, x in book["checkpoints"].items():
    assert daily[day]["positions"] == {k: D(q) for k, q in x["positions"].items()}
for sig, trade in [(first, day1), (sale, day2)]:
    a = book["execution"][str(sig)]
    assert a["scheduled_close"] == str(trade)
    expected = orders_by_trade[str(trade)]
    checked = sorted(
        (
            r["security_id"],
            D(r["lots"]),
            D(r["limit_usd"]),
            D(r["modeled_close_usd"]),
            D(r["fee_usd"]) if r["fee_usd"] is not None else None,
            r["status"],
        )
        for r in a["orders"]
    )
    assert checked == expected
bought = [r for r in prior["fills"] if r[0] <= str(sale)]
assert len(bought) == 15 and sorted((d, k, D(q), D(p), D(f)) for d, k, q, p, f in bought) == sorted(
    r for r in fills if r[0] <= str(sale)
)
assert prior["decisions"][str(first)] == book["decisions"][str(first)]
assert sorted((d, k, D(q), D(p), D(f)) for d, k, q, p, f in book["fills"]) == sorted(fills)
assert (sold_gross, sold_fee, sold_gross - sold_fee) == tuple(
    D(out[k]) for k in ("gross_sale_usd", "sale_commission_usd", "net_sale_proceeds_usd")
)
assert (
    out["sale_orders"] == len(orders_by_trade[str(day2)])
    and out["sale_fills"] == all_fills[day2]
    and not positions
)
added = [
    (d, k, D(q), D(a), dt(z))
    for d, k, q, a, z in [
        (r["date"], r["security_id"], r["opening_lots"], r["cash_per_share_usd"], r["payable_on"])
        for r in book["dated_rights"]
    ]
]
assert [(dt(d), k, q, a, z) for d, k, q, a, z in added] == issues
assert sorted(
    (dt(x["payable_on"]), D(x["receivable_usd"])) for x in out["ending_dividend_claims"]
) == sorted(claims)
per = {
    r["security_id"]: D(r["net_sale_receivable_usd"])
    for r in book["sale_proceeds_by_release"][str(available)]
}
assert per == {k: -q * px - ch for d, k, q, px, ch in fills if q < 0}
for day, checkpoint in out["settlement_checkpoints"].items():
    d = dt(day)
    today = daily[day]
    previous = daily[str(days[days.index(d) - 1])]
    assert {k: D(x) for k, x in checkpoint["positions_at_close"].items()} == today["positions"]
    for key, table in [
        ("settled_cash_at_close_usd", "settled_cash_usd"),
        ("unsettled_sales_at_close_usd", "unsettled_sales_usd"),
        ("dividend_receivables_at_close_usd", "dividend_receivables_usd"),
        ("marked_positions_at_close_usd", "marked_positions_usd"),
        ("nav_at_close_usd", "nav_usd"),
    ]:
        assert D(checkpoint[key]) == today[table]
    inc = sold_gross - sold_fee if d == available else D(0)
    assert (
        D(checkpoint["sale_proceeds_released_at_open_usd"]) == inc
        and D(checkpoint["settled_cash_at_open_after_release_usd"]) == previous["settled_cash_usd"] + inc
    )
    assert D(checkpoint["new_sale_receivable_usd"]) == (sold_gross - sold_fee if d == day2 else D(0))
    assert D(checkpoint["dividends_accrued_usd"]) == sum(
        (q * a for ev, k, q, a, due in issues if ev == d), D(0)
    )
    assert D(checkpoint["dividends_paid_usd"]) == sum(
        (q * a for ev, k, q, a, due in issues if due == d), D(0)
    )
    assert D(checkpoint["buy_cash_outflow_usd"]) == 0

receipt = {
    "protocol_sha256": sha(stage / "protocol.json"),
    "result_sha256": sha(stage / "result.json"),
    "p4_result_sha256": p["p4_result_sha256"],
    "calendar_sha256": sha(cal),
    "daily_nav_records": len(daily),
    "opening_purchases_filled": all_fills[day1],
    "sale_orders": len(orders_by_trade[str(day2)]),
    "sale_fills": all_fills[day2],
    "gross_sale_usd": str(sold_gross),
    "sale_commission_usd": str(sold_fee),
    "net_sale_usd": str(sold_gross - sold_fee),
    "candidate_settlement_date": str(contract),
    "modeled_first_open_with_proceeds": str(available),
    "remaining_positions": dict(positions),
    "dividend_paid_usd": str(paid_total),
    "unpaid_dividend_claims": [
        {"payable": str(due), "amount_usd": str(amount)} for due, amount in claims
    ],
    "checkpoints": receipts,
}
payload = json.dumps(receipt, indent=2, default=str, ensure_ascii=False) + "\n"
if args.check:
    if payload != Path(__file__).with_name("independent_result.json").read_text():
        raise SystemExit("Квитанция отличается от независимого расчета")
    print(sha256(payload.encode()).hexdigest())
else:
    print(payload, end="")

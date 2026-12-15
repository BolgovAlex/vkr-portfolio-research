"""Independent offline review of the stored R11/R11b release evidence."""

import csv
import gzip
import json
import subprocess
import sys
from collections import Counter, defaultdict
from decimal import Decimal as D, localcontext
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

CONTROL, T1, BOOKS, TERRA = map(Path, sys.argv[1:])
T1_AREA = T1 / "research/algorithm_growth/m05_t1_r10"
ORIGIN = "2018-04-30"
FINAL = "2019-05-01"
DAYS = ("2019-04-01", "2019-04-02")
NVT = "CUSIP.G6700G107"
PNR = "CUSIP.G7S00T104"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"


def digest(raw):
    return sha256(raw).hexdigest()


def read(path, pin=None):
    raw = path.read_bytes()
    assert pin is None or digest(raw) == pin, path
    return raw


def table(path, pin=None):
    return list(csv.DictReader(read(path, pin).decode().splitlines()))


def book_slots(source):
    held = defaultdict(D)
    pending = defaultdict(D)
    open_claims, claims, openings, bridge = {}, {}, {}, {}
    cash = D(100000)
    for day, daily in zip(source["wire"]["dates"], source["trace"]["daily_common"], strict=True):
        assert day == daily["date"]
        cash += pending.pop(day, D(0))
        openings[day] = held.copy()
        for row in sorted(source["events"][day], key=lambda x: x["id"]):
            ticker = row["id"]
            if not held[ticker]:
                continue
            assert not (row["basis_failure"] or row["cash_failure"])
            held[ticker] *= D(row["split_ratio"])
            child = source["fractions"].get((day, ticker))
            if child:
                held[ticker], rest = divmod(held[ticker], D(1))
                held[child] += rest
            rate = D(row["cash_usd"] or 0)
            if rate:
                ident = (day, ticker)
                assert ident not in claims
                amount = held[ticker] * rate
                claims[ident] = [held[ticker], rate, amount, row["payable_on"], None]
                open_claims[ident] = claims[ident]
        for row in sorted(source["grants"][day], key=lambda x: x["parent"]):
            held[row["child"]] += held[row["parent"]] * D(row["numerator"]) / D(row["denominator"])
        for ticker, qty, price, fee in source["fills"][day]:
            value = qty * price
            assert fee == abs(value) * D(".0003") and qty
            if qty > 0:
                assert value + fee <= cash
                cash -= value + fee
            else:
                pending[source["wire"]["releases"][day]] += -value - fee
            held[ticker] += qty
            assert held[ticker] >= 0
        for ident, claim in list(open_claims.items()):
            if claim[3] <= day:
                cash += claim[2]
                claim[4] = day
                del open_claims[ident]
        sales = sum(pending.values())
        rights = sum(claim[2] for claim in open_claims.values())
        positions = {key: qty for key, qty in held.items() if qty}
        assert cash == D(daily["settled_cash_usd"])
        assert sales == D(daily["unsettled_sales_usd"])
        assert rights == D(daily["dividend_receivables_usd"])
        assert len(positions) == daily["position_count"]
        assert len(open_claims) == daily["receivable_count"]
        assert cash + sales + rights + D(daily["marked_positions_usd"]) == D(daily["nav_usd"])
        if day in DAYS:
            bridge[day] = (cash, positions.copy(), dict(pending), {key: claim[2] for key, claim in open_claims.items()})
    return openings, claims, bridge, positions, cash, sales, rights


def source_for(meta):
    tag = meta["book"]
    trace = json.loads(read(BOOKS / f"{tag}.trace.json", meta["trace_sha256"]))
    wire = json.loads(read(BOOKS / f"{tag}.witness.json", meta["witness_sha256"]))
    assert wire["trace_sha256"] == meta["trace_sha256"] and not trace["stop"]
    assert len(wire["dates"]) == 253 and (wire["dates"][0], wire["dates"][-1]) == (ORIGIN, FINAL)
    assert not wire["locked_dividends"]
    source = {"trace": trace, "wire": wire, "fills": defaultdict(list), "events": defaultdict(list), "grants": defaultdict(list)}
    for label, field in (("events", "events"), ("grants", "spin_offs")):
        for record in wire[field]:
            source[label][record["day"]].append(record)
    for day, ticker, *terms in trace["fills_common"]:
        source["fills"][day].append((ticker, *map(D, terms)))
    source["fractions"] = {(row["day"], row["parent"]): row["child"] for row in wire["split_fractions"]}
    return source


def main():
    official = json.loads(read(T1_AREA / "evidence/results.json", "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58"))
    registry = table(TERRA / "ordinary_events.csv", "5f4644f8f095466e85f60ec2e198822d66b93980047fd57e2050f07eb32830ce")
    events = {(row["security_id"], row["ex_date"]): row for row in registry}
    assert len(registry) == len(events) == 36
    private = CONTROL / "appendix"
    paired = table(private / "event-checks.csv")
    nvt = table(private / "nvt-checks.csv")
    claimed = table(private / "full-claims.csv")
    bridge_report = json.loads(read(private / "bridge-private.json"))
    all_pairs = {(r["key"], r["security_id"], r["ex_date"]): r for r in paired}
    nvt_by_key = {r["key"]: r for r in nvt}
    claims_by = {(r["key"], r["ex_date"], r["security_id"]): r for r in claimed}
    b_keys = table(CONTROL / "b_keys_repeat.csv", "7ea007549ab9ea177151456348be4e5e3032a91bc58e9f846c56b5cbc426669c")
    assert len(all_pairs) == len(paired) == 1080 and len(nvt_by_key) == len(nvt) == 30
    assert len(claims_by) == len(claimed) == 60
    assert set(all_pairs) == {(row["key"], issue, day) for row in b_keys for issue, day in events}
    assert set(nvt_by_key) == {row["key"] for row in b_keys}
    known = {"2018-04-30/0/" + meta["book"].replace("-", "/"): meta for meta in official["results"]}
    for item in b_keys:
        key, pin = item["key"], item["trace_sha256"]
        for (issue, day), ev in events.items():
            res = all_pairs[key, issue, day]
            assert res["expected_trace_sha256"] == pin and res["source_layer"] == ev["source_layer"]
            assert D(res["nominal_rate_usd_per_share"]) == D(ev["amount_usd_per_nominal_share"])
            assert res["registered_pay_date"] == ev["scheduled_pay_date"]
            if key not in known:
                assert res["status"] == "UNKNOWN" and not res["units_open_pre_actions"] and not res["delta_R_usd"]
        if key not in known:
            assert nvt_by_key[key]["status"] == "UNKNOWN" and not nvt_by_key[key]["units_open_pre_actions"]
    book_results = {}
    visited = set()
    with localcontext() as context:
        context.prec = 40
        for key, meta in known.items():
            s = source_for(meta)
            opening, claims, bridge, positions, cash, sales, rights = book_slots(s)
            for issue, day in events:
                r = all_pairs[key, issue, day]
                assert opening[day][issue] == 0 == D(r["units_open_pre_actions"]) == D(r["units_pre_fills"])
                assert (day, issue) not in claims and r["status"] == "NO_ENTITLEMENT"
                assert not r["claim_id"] and all(D(r[col]) == 0 for col in ("delta_nav_usd", "delta_available_cash_usd", "delta_R_usd", "delta_stress_loss_usd"))
            assert opening["2019-04-17"][NVT] == opening["2018-05-01"][PNR] == 0
            assert nvt_by_key[key]["status"] == "NO_ENTITLEMENT" and nvt_by_key[key]["security_id"] == NVT
            assert D(nvt_by_key[key]["units_open_pre_actions"]) == 0
            for (day, issue), (units, rate, amount, due, credit) in claims.items():
                ident = key, day, issue
                r = claims_by[ident]
                assert r["trace_sha256"] == meta["trace_sha256"] and r["claim_id"] == f"{day}/{issue}"
                assert (units, rate, amount) == tuple(D(r[col]) for col in ("units_at_entitlement", "rate_usd_per_share", "accrued_usd"))
                assert (due, credit) == (r["payable_on"], r["modeled_credit"])
                assert r["first_available_open"] == next(day for day in s["wire"]["dates"] if day > credit)
                visited.add(ident)
            for day, (balance, pos, pending, open_claims) in bridge.items():
                r = bridge_report[key][day]
                assert D(r["settled_cash_usd"]) == balance
                assert {k:D(v) for k,v in r["positions"].items()} == pos
                assert {k:D(v) for k,v in r["unsettled_sales"].items()} == pending
                assert {(v["ex_date"],v["security_id"]):D(v["accrued_usd"]) for v in r["open_claims"]} == open_claims
            assert bridge[DAYS[0]] == bridge[DAYS[1]]
            e = sum(qty * D(s["wire"]["terminal_marks"][issue]) for issue, qty in positions.items())
            nav = cash + sales + e + rights
            assert nav == Q(meta["nav_usd"]) and sales == rights == 0
            loss = D(100000) - nav + D(".208") * e + rights
            assert loss == Q(meta["loss_after_writeoff_usd"])
            book_results[key] = {"loss_usd": str(loss), "claims": len(claims), "terminal_R_usd": str(rights), "NVT_opening": 0}
    assert set(claims_by) == visited
    primary = CONTROL / "primary"
    rows = table(primary / "t2_status.csv")
    refs = {}
    for name in ("paths.json.gz", "transfer/paths.json.gz"):
        raw = subprocess.check_output(["git", "-C", str(T1), "show", f"{BASE}:research/algorithm_growth/annual_joint_caps/{name}"])
        assert digest(raw) == {"paths.json.gz": "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb", "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73"}[name]
        data = json.loads(gzip.decompress(raw))
        if name == "paths.json.gz":
            data = {"2020-12-31": data}
        for day, modes in data.items():
            for mode in modes:
                for method in ("kelly", "markowitz"):
                    for mask, item in mode["results"][f"conservative/{method}/20"].items():
                        refs[f"{day}/{mode['mode']}/{method}/{mask}"] = item["trace_sha256"]
    assert len(refs) == len(rows) == 90 and len(set(refs.values())) == 85
    assert refs == {r["key"]:r["trace_sha256"] for r in rows}
    assert Counter(row["status"] for row in rows) == {"PASS": 3, "UNKNOWN": 87}
    for r in rows:
        if r["key"] in known:
            assert r["status"] == "PASS" and Q(r["loss_after_writeoff_usd"]) == Q(book_results[r["key"]]["loss_usd"])
        else:
            assert r["status"] == "UNKNOWN" and not r["R_usd"] and not r["loss_after_writeoff_usd"]
    bounds = json.loads(read(primary / "law_bounds.json"))
    assert len(bounds) == 12
    for b in bounds:
        q_coeff = -Q(1,18) if b["calendar_origin"] == ORIGIN and (b["method"] == "kelly" or b["family"] == "separated") else Q(0)
        assert Q(b["upper_intercept"]) == 1 and Q(b["upper_q_coefficient"]) == q_coeff
        assert Q(b["lower_intercept"]) == Q(b["lower_q_coefficient"]) == 0
    q0, px, q = Q(10), Q(3), Q(2)
    fee = q * px * Q(".0003")
    signed = (Q(100)-q*px-fee, 0, (q0+q)*px, Q(10))
    swapped = (Q(100), q*px-fee, (q0-q)*px, Q(10))
    assert signed != swapped and sum(signed) == sum(swapped)
    assert Q(100) < 105*(1+Q(".0003")) < 110
    r_shift = Q(".01")
    shifted = (signed[0]+r_shift, *signed[1:3], signed[-1]-r_shift)
    assert signed != shifted and sum(signed) == sum(shifted)
    print(json.dumps({
        "books":book_results,"daily_rows":759,"event_statuses":dict(Counter(r["status"] for r in paired)),
        "nvt_statuses":dict(Counter(r["status"] for r in nvt)), "ordinary_claims":len(visited),
        "keys":90,"distinct_hashes":85,"law_bounds":12,"ledger_calls":0,"status":"VERIFIED",
        "tamper_checks": ["ex-sign while NAV and claim unchanged", "same-day post-trade cash", "cent at unchanged NAV"],
        "checked_files": {name: digest(read(path / name)) for path,names in (
            (primary,("t2_status.csv","t2_summary.json","law_bounds.json")),
            (private,("event-checks.csv","nvt-checks.csv","full-claims.csv","bridge-private.json","appendix_summary.json")),
        ) for name in names},
    },sort_keys=True,indent=2))


if __name__ == "__main__":
    main()

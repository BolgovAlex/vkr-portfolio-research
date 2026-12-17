"""Verify public R12 evidence, not the underlying private ledgers. Python 3.10+.

Usage: python -I -B money.py BASE HQ SOL
BASE f434111, HQ bbfc72b, SOL b128e14 (including T1).
"""
import csv
import gzip
import io
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

if not __debug__:
    raise RuntimeError("Run without -O")

A, B, C = "2017-03-31", "2018-04-30", "2020-12-31"
M = "markowitz"
K = "kelly"
CAPS = Path("research/algorithm_growth/annual_joint_caps")
T2 = Path("research/algorithm_growth/m05_t2_r12")
T1 = Path("research/algorithm_growth/m05_t1_r10")
T1_ADAPTER = "18e89a41a3443a4f13a6cba834c1f00c0eb62b14"
ADAPTER = "ea2dfac08978552fa13d110268f1ad88142497f9"
MANIFEST = "8cccfd111786d571717b16c501540a7fd02551531afb0b872b599c7c0f716fdf"
T2_PRIOR = Path("research/algorithm_growth/m05_t2_r11b/evidence/t2_status.csv")


def pin(path, digest):
    data = path.read_bytes()
    if sha256(data).hexdigest() != digest:
        raise ValueError(f"SHA256 {path}")
    return data


def table(b):
    return list(csv.DictReader(io.StringIO(b.decode("utf-8"))))


def collect(base, hq, sol):
    d = sol / T2
    e = d / "evidence"
    h = hq / "research/hq_reviews"
    m = json.loads(pin(e / "inputs.json", MANIFEST))
    assert m["adapter_commit"] == ADAPTER
    assert m["base_revision"] == "f434111fe22c259a61ba0f2f3e01042a452af96c"
    assert m["sol_revision"] == "f62921fa04165ba132eb959e0d14078082d054b9"
    assert m["t1_revision"] == "71870ae072f8fef4ba9203a6400d6c0b6693902b"
    assert m["r12_revision"] == "bbfc72b8c42bb729b551f2a402bab7d10bea7a42"
    for folder, pins in [(d, "adapter_files_sha256"), (d / "review", "review_sha256")]:
        for name, digest in m[pins].items():
            pin(folder / name, digest)
    pin(d / "terra_appendix.py", m["terra"]["appendix_author_sha256"])
    pin(d / "test_terra_appendix.py", m["terra"]["appendix_test_sha256"])
    pin(h / "r12/t2_route.py", m["route_checker_sha256"])
    pin(base / "research/s04_next/trade_dates.csv", m["settlement_s04_sha256"])
    pin(base / CAPS / "replay.py", m["imports"]["annual"]["sha256"])
    ar = {k: pin(base / CAPS / k, v) for k, v in m["archived_input_sha256"].items()}
    output = {k: pin(e / k, v) for k, v in m["checksums"].items()}
    old = {k: pin(sol / T1 / "evidence" / k, v) for k, v in m["t1_receipts_sha256"].items()}
    prior = table(pin(sol / T2_PRIOR, "823bf36073dfb645316ada302f1efa03f1d7f5439c0e06897ea7cdfc334a0258"))
    todo = table(pin(h / "r11/t2_queue.csv", m["queue_sha256"]))
    b_keys = table(pin(h / "r11b/b_keys.csv", m["b_keys_sha256"]))
    return m, ar, output, old, prior, todo, b_keys


def audit(base, hq, sol):
    m, ar, raw, old, prior, todo, b_keys = collect(base, hq, sol)
    runs = json.loads(gzip.decompress(ar["transfer/paths.json.gz"]))
    runs[C] = json.loads(gzip.decompress(ar["paths.json.gz"]))
    plan = json.loads(ar["protocol.json"])
    assert set(runs) == {A, B, C}
    assert Q(plan["profiles"]["conservative"]["confidence"]) == Q(99, 100)
    assert Q(plan["profiles"]["conservative"]["loss_limit_usd"]) == 10000
    assert Q(plan["commission_bps"]) == 3
    assert set(plan["access"]) == {"base", "pair_12", "pair_13", "pair_24", "pair_34"}
    index = {}
    for day, scenarios in runs.items():
        src = ar["protocol.json"]
        if day != C:
            src = b"\0".join((src, ar["transfer/protocol.json"], day.encode()))
        assert [r["mode"] for r in scenarios] == [0, 1, 2]
        route = m["route_types"][day]
        for r in scenarios:
            assert r["protocol_sha256"] == sha256(src).hexdigest() == route["protocol_sha256"]
            assert r["source_sha256"]["nominal_year"] == route["source_sha256"]
            assert route["source_sha256"] == m["imports"]["year_end" if day == C else "nominal_year"]["sha256"]
            assert len(r["scheduled_exec"]) == route["decisions"] == (12 if day == C else 13)
            for method in (K, M):
                books = r["results"]["conservative/" + method + "/20"]
                assert books.keys() == plan["access"].keys()
                for mask, a in books.items():
                    key = f"{day}/{r['mode']}/{method}/{mask}"
                    assert key not in index and a["complete"] is True and a["stop"] is None
                    assert a["last_mark"] == route["terminal"]
                    assert Q(a["maximum_target_share"]) <= Q(1, 5)
                    index[key] = (r, a)
    summary = json.loads(raw["summary.json"])
    final = table(raw["t2_status.csv"])
    rv = json.loads(raw["independent-review.json"])
    early = json.loads(raw["independent-p.json"])
    assert [z["key"] for z in prior] == [z["key"] for z in final]
    assert [z["status"] for z in prior] == ["PASS"]*3 + ["UNKNOWN"]*87
    assert len(final) == len(index) == len(rv["books"]) == 90
    assert len({z["key"] for z in final}) == 90
    assert early["candidate"] == rv["candidate"] == ADAPTER
    assert early["inputs_sha256"] == rv["inputs_sha256"] == m["physical_preflight_manifest_sha256"]
    assert early["books"].keys() == {r["key"] for r in final[:5]}
    assert len(todo) == len(set(r["key"] for r in todo)) == 87
    assert [z["batch"] for z in todo] == list("PP"+"B"*26+"A"*30+"C"*29)
    assert [z["key"] for z in final[3:]] == [z["key"] for z in todo]
    assert [z["key"] for z in todo[:2]] == [B+"/0/kelly/base", C+"/0/kelly/pair_24"]
    t1 = {B+"/0/"+r["book"].replace("-", "/"): r for r in json.loads(old["results.json"])["results"]}
    aliases, records = {}, {}
    histogram = Counter(r["trace_sha256"] for r in final)
    assert Counter(histogram.values()) == {1:82, 2:1, 3:2}
    for i, row in enumerate(final):
        key = row["key"]
        head, book = index[key]
        day, mode, method, mask = key.split("/")
        assert [day, mode, method, mask] == [row[x] for x in ("calendar_origin","regime","method","mask")]
        assert Q(row["regime_weight"]) == Q(head["market"]["weight"]) == Q((1,4,4)[int(mode)],9)
        rev = rv["books"][key]
        if i < 5:
            assert rev == early["books"][key]
        code = book["trace_sha256"]
        assert rev["trace_sha256"] == row["trace_sha256"] == row["trace_seen_sha256"] == code
        assert rev["marks"] == book["marks"] == 253 and rev["transitions"] == 252
        assert rev["decisions"] == book["signals"] == len(head["scheduled_exec"])
        assert rev["orders"] == book["orders"] and rev["fills"] == book["fills"]
        assert int(row["engine_calls"]) == int(row["attempt_count"]) == int(i>=3)
        if i < 3:
            assert row["batch"] == "T1" and row["adapter_commit"] == T1_ADAPTER
            assert row["witness_sha256"] == t1[key]["witness_sha256"] and code == t1[key]["trace_sha256"]
        else:
            q = todo[i-3]
            assert code == q["trace_sha256"] and row["batch"] == q["batch"] and int(row["queue_order"]) == i-2
            assert int(q["same_digest_rows"]) == histogram[code]
            assert row["adapter_commit"] == ADAPTER and row["protocol_sha256"] == head["protocol_sha256"]
            assert row["witness_sha256"] == rev["witness_sha256"] and len(bytes.fromhex(row["witness_sha256"]))==32
            assert int(row["orders"]) == book["orders"] and int(row["fills"]) == book["fills"]
        v, e, r, cash, sales = (Q(row[z]) for z in ("nav_usd","equity_usd","R_usd","settled_cash_usd","unsettled_sales_usd"))
        assert v == Q(rev["nav_usd"]) == Q(book["nav_usd"]) == Q(row["archive_nav_usd"]) == 100000-Q(book["loss_usd"])
        assert e == Q(rev["marked_positions_usd"]) == Q(book["retained_equity_usd"]) == Q(row["archive_equity_usd"])
        assert r == Q(rev["dividend_receivables_usd"]) == Q(rev["rights_accrued_usd"])-Q(rev["rights_paid_usd"])
        assert cash == Q(rev["settled_cash_usd"]) and sales == Q(rev["unsettled_sales_usd"])
        assert min(e, r, cash, sales) >= 0 and cash + sales + r + e == v
        assert Q(rev["locked_cash_value_in_equity_usd"]) == Q(rev["locked_economic_value_in_equity_usd"]) == 0
        assert Q(row["fees_usd"]) == Q(rev["fees_usd"]) == Q(book["fees_usd"]) == Q(rev["turnover_usd"]) * Q(3,10000)
        assert Q(row["turnover_from_fees_usd"]) == Q(rev["turnover_usd"])
        assert int(row["paid_claims"]) == rev["paid_claims"] and int(row["open_claims"]) == rev["open_claims"]
        assert (r == 0) == (rev["open_claims"] == 0)
        stress = 100000 - cash - sales - Q(792,1000)*e
        assert stress == Q(row["loss_after_writeoff_usd"]) == Q(rev["loss_after_writeoff_usd"])
        assert 10000 - stress + r == Q(row["slack_before_writeoff_usd"]) == Q(rev["slack_usd"])
        assert row["status"] == rev["status"] == "PASS" and stress <= 10000
        assert aliases.setdefault(code, (v, e, r, cash, sales)) == (v, e, r, cash, sales)
        records[key] = (stress, r, sales)
    assert summary["counts"] == {"PASS":90, "FAIL":0, "UNKNOWN":0}
    assert summary["attempts"] == summary["call_markers"] == summary["confirmed_engine_calls"] == 87
    assert summary["calls_without_result"] == 0 and summary["accepted_t1"] == 3
    assert sum(r["marks"] for r in rv["books"].values()) == rv["daily_component_rows"] == 22770
    laws = json.loads(raw["law_bounds.json"])
    assert laws == rv["laws"] and len(laws) == 12
    assert len({(z["calendar_origin"],z["method"],z["family"]) for z in laws})==12
    for z in laws:
        assert all(Q(v)==0 for k,v in z.items() if k.startswith(("lower","upper")))
        for q in (Q(0), Q(1,2), Q(1)):
            total = bad = Q(0)
            for i, prob in enumerate((Q(1,9),Q(4,9),Q(4,9))):
                for mask in ("base", *plan["families"][z["family"]]):
                    p = prob * (1-q if mask=="base" else q/2)
                    loss = records[f"{z['calendar_origin']}/{i}/{z['method']}/{mask}"][0]
                    total += p
                    if loss > 10000:
                        bad += p
            assert total == 1 and bad == 0
    app = json.loads(raw["appendix_summary.json"])
    assert len(app["books"]) == len(b_keys) == 30
    assert {r["key"] for r in app["books"]} == {r["key"] for r in b_keys} == {k for k in index if k.startswith(B)}
    assert app["private_sha256"].keys() == {"bridge-private.json","event-checks.csv","full-claims.csv","nvt-checks.csv"}
    assert app["registry_checks"] == {"NO_ENTITLEMENT":1080} and app["nvt_checks"] == {"NO_ENTITLEMENT":30}
    assert app["terra_sha256"] == m["terra"]["terra_sha256"]["ordinary_events.csv"]
    paid = claims = pending = 0
    for r in app["books"]:
        key = r["key"]
        record = rv["books"][key]
        assert r["trace_sha256"] == record["trace_sha256"]
        assert r["ordinary_nvt_status"] == "NO_ENTITLEMENT" and r["registry_status_counts"] == {"NO_ENTITLEMENT":36}
        assert Q(r["PNR_units_pre_grant"]) == Q(r["terminal_R_usd"]) == 0
        assert r["all_book_claims"] == r["claims_paid_by_terminal"] == record["paid_claims"]
        assert all(Q(x)==0 for x in r["registry_delta_at_fixed_fills"].values())
        t = r["transition_01_to_02_april"]
        assert t["open_claims_unchanged"] and t["positions_unchanged"] and t["unsettled_sales_unchanged"]
        a, b = [t["amounts"][day] for day in ("2019-04-01","2019-04-02")]
        assert a==b
        pending += int(Q(a["unsettled_sales_usd"])>0)
        paid += Q(record["rights_paid_usd"])
        claims += record["paid_claims"]
    assert pending == 24 and paid == Q("5542.2475") and claims == 627
    settlement = json.loads(raw["independent-settlement.json"])
    assert settlement["witnesses"] == 90 and settlement["settlement_sha256"] == m["settlement_s04_sha256"]
    lags = Counter()
    for data in settlement["counts_by_origin"].values():
        lags.update(data)
    assert lags == settlement["settlement_lag_counts"] == {"2":693,"3":150}
    assert sum(lags.values()) == settlement["sale_dates"] == 843
    worst, key = max((x[0], k) for k,x in records.items())
    new, key2 = max((x[0], k) for k,x in records.items() if k not in t1)
    assert worst == Q(summary["highest_verified_loss_usd"]) == Q("9409.340021") and new == Q("7696.042524")
    print("90 PASS. New 87, T1 3, unique traces",len(aliases),"laws",len(laws))
    print("Worst",key,worst,"new",key2,new)
    print("B: 30 books, 1080+30, paid",claims,paid,"pending on 1 April",pending)
    print("Outstanding claims",sum(z["open_claims"] for z in rv["books"].values()),
          "paid",sum(z["paid_claims"] for z in rv["books"].values()))
    print("R-positive rows",Counter(k[:10] for k,x in records.items() if x[1]),"aggregate",sum(x[1] for x in records.values()))
    peak_r = max(x[1] for x in records.values())
    print("Peak R",peak_r, sorted(k for k,x in records.items() if x[1]==peak_r))
    print("Nonzero M mode 0",[(k,r) for k,(_,r,_) in records.items() if "/0/markowitz/" in k and r])
    # Additional hypothetical impairment, not an observed loss or a change to the original test.
    print("Positive unsettled sales",sum(s>0 for _,_,s in records.values()))
    for method in (K,M):
        threshold,key = min(((10000-loss)/s,k) for k,(loss,r,s) in records.items() if method in k and s)
        print("Additional sales impairment sensitivity only",method,key,threshold)

if __name__=="__main__":
    audit(*map(Path,sys.argv[1:]))

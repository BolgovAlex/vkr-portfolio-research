"""Сопоставить статус источника и реакцию потребителя. Никаких разрешений для истории"""
from pathlib import Path
import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))
import transfer as hub
from transfer import A, B, F, R, S, T, Z, ROOT, assembly, emit, index, inputs, ledger, require, rows
from research.hq_reviews.r28.results.terra_b import r28_terra_b as producer, run as fixture

KEY = ("signal","date","security_id")


def conditions():
    expected = index(rows(T/"inputs/conditions.csv"),KEY)
    prices = index(rows(A/"quotes.csv"),KEY)
    accounts = index([r for r in rows(S/"issues.csv") if r["scope"] == "annual_data"],KEY)
    events = index(rows(B/"gates.csv"),KEY)
    candidates = index(rows(F/"inputs/candidates.csv"),KEY)
    disputes = index(rows(A/"disputed.csv"),KEY)
    require(expected.keys() == prices.keys() == accounts.keys() and len(expected) == 43, "price coverage")
    require(events.keys() == {k for k,r in expected.items() if r["event"] == "STOP"}
            and len(events) == 14 and len(candidates) == 13 and candidates.keys() < events.keys(), "events")
    require(disputes.keys() == {k for k,r in expected.items() if r["possible_stock"] == "1"}
            and len(disputes) == 3, "possible positions")
    report = []
    for key,r in sorted(expected.items()):
        p, e = prices[key], events.get(key)
        require(p["base_status"] == p["zero_base_status"] == p["positive_action"] ==
                p["open_order_action"] == p["unknown_position_action"] == "UNKNOWN"
                and p["zero_action"] == "NOT_REQUIRED" and p["real_approval"] == "NONE"
                and not p["base_price_usd"] and p["event_source_status"] == r["event"], key, "price")
        require(accounts[key]["status"] == ("STOP" if e else "UNKNOWN"), key, "ledger")
        if e:
            require(e["baseline_action"] == e["source_status"] == e["positive_action"] ==
                    e["incomplete_action"] == e["unknown_action"] == "STOP"
                    and e["actual_cash"] == "UNKNOWN", key, "right")
        if key in candidates:
            q = candidates[key]
            require(e["zero_status"] == "CONDITIONAL" and e["zero_checkpoint"] == "PRESENT"
                    and q["amount_usd"] == r["candidate_usd"] and q["scheduled_date"] == r["planned"]
                    and q["possible"] == r["possible_stock"], key, "source candidate")
            if key in disputes:
                item = disputes[key]
                require(item["raw_source_price_not_admitted"] == q["source_close_usd"]
                        and item["event_amount_candidate"] == q["amount_usd"] and
                        item["conditional_status"] == "UNKNOWN" and not item["conditional_price_usd"]
                        and item["real_approval"] == "NONE", key, "not admitted")
        elif e:
            old, = rows(B/"pfe_zero_right.csv")
            require(r["symbol"] == "PFE" and e["zero_status"] == "STOP" and
                    old["security_id"] == r["security_id"] and old["origin"] < r["date"] < old["scheduled_date"]
                    and old["amount_usd"] == "0" and old["checkpoint_after_event"] == "NONE", key, "basis")
        report.append(dict(**{k:r[k] for k in (*KEY,"symbol","possible_stock")},
                           price=p["base_status"],event=r["event"],zero_price_action=p["zero_action"],
                           synthetic_zero_right=e["zero_action"] if e else "NO_SOURCE_ROW",
                           issue=("BASIS" if e and key not in candidates else
                                  "PRICE_AND_RIGHT" if key in disputes else "CASH" if e else "PRICE"),
                           candidate_close_not_admitted=disputes.get(key,{}).get("raw_source_price_not_admitted",""),
                           candidate_per_share_not_admitted=r["candidate_usd"] if key in disputes else "",
                           plan=r["planned"],alternative=r["alternative"],authorization="NONE"))
    return report


def receive(w, records, before, anchors, shape=False):
    items = records["conditions"]
    if shape:
        # Изолированная проба только формы. Статус источника сохраняется даже при лучшем статусе действия
        items = [dict(r,type=r["event_type"],action_status="PASS") for r in items]
    feed = assembly.EventDay(w.model,w.signal,items[0]["date"],tuple(records["events"]),
                             tuple(records["event_terms"]),tuple(items),True)
    accepted, other, notes = assembly.events_for_day(w,feed.date,before,feed,anchors)
    require(not other and len(accepted) == len(feed.events), w.signal,feed.date,notes)
    return index(notes, KEY)


def consumer(grid):
    bundle = producer.Bundle(ROOT)
    groups,_ = fixture.source_groups(bundle)
    source = index(rows(R/"results/terra_b/final/events.csv"),KEY)
    gates = index(rows(B/"gates.csv"),KEY)
    report = []
    for (signal,day), blocked in sorted(groups.items()):
        if blocked[0]["event_type"] != "dividends":
            continue
        result,*_ = fixture.synthetic_case(producer,bundle,signal,day,blocked,"zero")
        require(result["status"] == "CONDITIONAL" and result["checkpoint"] is not None, signal,day)
        w = grid.window(signal,"H",ledger.ON)
        before = result["conditions"][0]["asof"]
        anchors = {}
        for r in result["event_terms"]:
            ref = source[signal,day,r["security_id"]]
            require(r["origin"] == day == r["date"] and ref["usability"] == "CONDITIONAL", day)
            anchors[r["model"],r["security_id"],day] = ref["scheduled_date"],ledger.money(ref["cash_per_share_usd"])
        raw = receive(w,result,before,anchors)
        shaped = receive(w,result,before,anchors,True)
        entries = index(result["conditions"],KEY)
        require(raw.keys() == shaped.keys() == entries.keys() == index(blocked,KEY).keys(), day)
        for key,item in entries.items():
            original = gates[key]
            require(item["action"] == original["zero_action"] == "SKIP_NEW_ACCRUAL_CONDITIONAL"
                    and item["proof_sha256"] == original["proof_sha256"]
                    and item["source_status"] == raw[key]["status"] == shaped[key]["status"] == "STOP"
                    and raw[key]["reason"] == "invalid_event_condition"
                    and shaped[key]["reason"] == item["reason"], key, "consumer")
            report.append(dict(**{k:item[k] for k in ("model",*KEY,"event_type","origin","source_status","action")},
                               scope="SYNTHETIC_ISOLATED_ZERO",direct=raw[key]["status"],reason=raw[key]["reason"],
                               shape_only=shaped[key]["status"],same_day_other_events=len(result["events"]),
                               proof_sha256=item["proof_sha256"]))
    require(len(report) == 13 and len({r["date"] for r in report}) == 12, "13 in 12 days")
    return report


def run(out):
    gaps = conditions()
    tests = consumer(inputs.grid(ROOT))
    emit(out/"dependencies.csv",gaps)
    emit(out/"conditions.csv",tests)
    print("MATCH 43 missing prices including 14 event stops, 13 isolated skips refused in Sol 2, PFE remains STOP")


if __name__ == "__main__":
    run(Path(sys.argv[1]))

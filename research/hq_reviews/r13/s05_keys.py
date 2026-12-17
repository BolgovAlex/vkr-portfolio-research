"""Audit only identifiers, forecasts, event terms and coverage. No holder outcomes."""
from collections import Counter
import csv
from fractions import Fraction as Q
import hashlib
import io
import json
from pathlib import Path
import sys
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
DIGEST = "09de5e5b4501426e686d86ff3bfdc35be35977edfe4266943d1ac7c4aa213934"
FULL = "complete_conditional_holder_path"
GAP = "holder_event_incomplete"
CENS = "censored_at_development_end"


def check(ok, msg):
    if not ok:
        raise ValueError(msg)


def checked(base):
    pin = (HERE / "s05_inputs.json").read_bytes()
    check(hashlib.sha256(pin).hexdigest() == DIGEST, "manifest")
    meta = json.loads(pin)
    bufs = []
    for r in meta["inputs"]:
        buf = (base / r["path"]).read_bytes()
        check(hashlib.sha256(buf).hexdigest() == r["sha256"] and
              hashlib.sha1(b"blob %d\0" % len(buf)+buf).hexdigest() == r["blob"], r["path"])
        bufs.append(buf)
    return meta, bufs


def key(r):
    return str(r["signal_date"])[:10], r["security_id"]


def load(base):
    meta, buf = checked(base)
    pins = meta["inputs"]
    def js(i):
        return json.loads(buf[i], parse_float=Q)
    def parse(i):
        return list(csv.DictReader(io.StringIO(buf[i].decode("utf-8-sig"))))
    f0, f1, r0, r1, r1fix, cash = map(js, (0,1,8,9,10,11))
    inputs = {x["path"]:x["sha256"] for x in cash["inputs"]}
    for i in (0,1,8):
        check(inputs[pins[i]["path"]] == pins[i]["sha256"], "S09 forecast input")
    check(f0["input_sha256"]["development_holder_labels.parquet"] == pins[2]["sha256"], "2020")
    for i in (2,9,10):
        check(f1["inputs"][pins[i]["path"].removeprefix("research/")] == pins[i]["sha256"], "2021")
    day = "2021-08-31"
    check(list(r1fix["signals"]) == [day] and r1["signals"][day]["matched"] == 16, "rank fallback")
    old, new = (set(t["signals"][day]["ids"]) for t in (r1, r1fix))
    check(old-new == {"CUSIP.68902V107"} and new-old == {"CUSIP.760759100"}, "OTIS/RSG")
    ranks = r0["signals"] | r1["signals"] | r1fix["signals"]
    signals, forecast = {}, {}
    for year, f in (("M04",f0), ("2021",f1)):
        check(len(f["signals"]) == 12, year)
        for d, g in f["signals"].items():
            ids, tape = g["ids"], ranks[d]
            check(d not in signals and tape["ids"] == ids and len(ids) == len(set(ids)) == 16, d)
            check(g["last_train_exit"] < d and g["training_dates"][-1] < d, d)
            check(tape["matched"] == len(tape["ranks"]) == len(tape["complete_intervals"]) == 60 and
                  all(len(r) == 16 for r in tape["ranks"]) and
                  all(a < b < c < d for a,b,c in tape["complete_intervals"]), d)
            check(cash["forecast_support"][year][d] == {"assets":16, "scenarios":60}, d)
            signals[d] = year
            fcast = g["forecasts"]
            check(set(fcast) == {"history","boosted_market"} and all(len(a)==16 for a in fcast.values()), d)
            for i, issue in enumerate(ids):
                h,b = (fcast[m][i] for m in ("history","boosted_market"))
                check(all(len(q)==3 and -1<=q[0]<=q[1]<=q[2] for q in (h,b)), (d,issue))
                forecast[d,issue] = h,b
    cols = ["signal_date","security_id","entry","end","outcome_status",
            "historical_first_version_confirmed","unpriced_days","blocked_events"]
    src = pq.ParquetFile(io.BytesIO(buf[2])).read(columns=cols).to_pylist()
    status = {key(r):r for r in src}
    check(len(status)==len(src) and len(forecast)==384, "duplicates")
    panel = {k:status[k] for k in sorted(forecast)}
    check(all(r["historical_first_version_confirmed"] is False for r in panel.values()), "data grade")
    payload = "".join(",".join((*k,r["outcome_status"]))+"\n" for k,r in panel.items()).encode("ascii")
    check(hashlib.sha256(payload).hexdigest() == meta["status_sha256"], "changed key or coverage")
    check(Counter(r["outcome_status"] for r in panel.values()) == {FULL:360, GAP:8, CENS:16}, "support")
    check(all((r["outcome_status"]==CENS)==(d=="2021-11-30") for (d,i),r in panel.items()), "end")
    events = []
    gaps = {k for k in panel if panel[k]["outcome_status"] == GAP}
    for i in (3,4):
        rows = pq.ParquetFile(io.BytesIO(buf[i])).read().to_pylist()
        events.append([r for r in rows if key(r) in gaps])
    check(len(events[0])==len(gaps) and {key(r) for r in events[0]}==gaps, "event multiplicity")
    records = []
    for e in sorted(events[0], key=key):
        k, x, issue = key(e), str(e["date"])[:10], e["security_id"]
        z = panel[k]
        entry, exit_ = (str(z[t])[:10] for t in ("entry","end"))
        check(z["blocked_events"]==1 and z["unpriced_days"]==0 and e["event_type"]=="dividends"
              and e["cash_failure"] and not e["basis_failure"] and entry < x <= exit_, k)
        found = []
        for r in events[1]:
            if key(r)==k and str(r["date"])[:10]==x and not r["cash_failure"] and not r["basis_failure"]:
                terms = [v for v in parse(5) if v["source_symbol"]==e["source_symbol"] and v["event_date"]==x]
                amount, pay = str(r["cash_usd"]), str(r["payable_on"])[:10]
                check(any(Q(v["amount_or_ratio"])==Q(amount) and v["pay_date"]==pay for v in terms), k)
                found.append(("corrections",amount,pay))
        for i, tag in ((6,"R2"),(7,"R3")):
            for r in parse(i):
                if (r["date"],r["security_id"],r["symbol"]) == (x,issue,e["source_symbol"]):
                    found.append((tag,r["amount_usd"],r["pay_date"]))
        check(len(found)==1 and found[0][2]>=exit_ and Q(found[0][1])>0, (k,found))
        records.append([*k,e["source_symbol"],entry,exit_,x,*found[0]])
    return buf,signals,forecast,panel,payload,records


def main(base):
    _,_,_,_,payload,records = load(base)
    s = io.StringIO()
    w = csv.writer(s,lineterminator="\n")
    w.writerow(["signal","security_id","ticker","entry","exit","ex_date","layer","amount_usd","scheduled_pay"])
    w.writerows(records)
    sys.stdout.buffer.write(s.getvalue().encode("ascii"))
    print("statuses",hashlib.sha256(payload).hexdigest(),file=sys.stderr)


if __name__ == "__main__":
    main(Path(sys.argv[1]))

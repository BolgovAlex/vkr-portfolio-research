"""Verify the calendar B slice of the R11 queue. No ledger or market calls."""
import csv
import gzip
import io
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

START = "2018-04-30"
EARLY = "b2763fea99b3329e6d310674dd2457b0347a6bebe295692fa257adabc4eb4015"
PINS = {
    "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73",
    "t2_queue.csv": "8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2",
    "inputs.json": "ee686767d3db21fec8de292228fa55c1311a44ff2db3bac8290a638a71c34a32",
    "results.json": "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58",
    "independent-review.json": "f28b581ba54458dc70bc960e73deef304a3c38ac7e77fa1cc2e43adfd25e1775",
}


def require(ok, label):
    if not ok:
        raise ValueError(label)


def load_pinned(hq, t1):
    evidence = t1 / "research/algorithm_growth/m05_t1_r10/evidence"
    roots = {"transfer/paths.json.gz": hq / "research/algorithm_growth/annual_joint_caps",
             "t2_queue.csv": hq / "research/hq_reviews/r11"}
    blobs = {}
    for name, pin in PINS.items():
        raw = (roots.get(name, evidence) / name).read_bytes()
        require(sha256(raw).hexdigest() == pin, "SHA-256 " + name)
        blobs[name] = raw
    return blobs


def loss(v, e, r):
    return 100000 - v + (1 - Q("0.8") * Q("0.99")) * e + r


def verify(blobs):
    m = json.loads(blobs["inputs.json"])
    require(m["imports"]["Round10 early"]["sha256"] == EARLY, "early")
    require(m["locked_inputs_sha256"]["transfer/paths.json.gz"] == PINS["transfer/paths.json.gz"], "archive")
    runs = json.loads(gzip.decompress(blobs["transfer/paths.json.gz"]))[START]
    require(sorted(r["mode"] for r in runs) == [0, 1, 2], "modes")
    calendar = runs[0]["scheduled_exec"]
    require(len(calendar) == 13 and calendar[START] == "2018-05-01" and
            calendar["2019-03-29"] == "2019-04-01" and calendar["2019-04-30"] == "2019-05-01" and
            "2019-04-29" not in calendar.values(), "schedule")
    expected = {}
    for r in runs:
        require(r["source_sha256"]["nominal_year"] == EARLY and r["scheduled_exec"] == calendar, "B")
        for method in ("kelly", "markowitz"):
            choices = r["results"]["conservative/" + method + "/20"]
            require(set(choices) == {"base", "pair_12", "pair_13", "pair_24", "pair_34"}, "mask")
            for mask, a in choices.items():
                expected[f"{START}/{r['mode']}/{method}/{mask}"] = a["trace_sha256"]
    require(len(expected) == len(set(expected.values())) == 30, "B traces")

    receipt = json.loads(blobs["results.json"])
    audit = json.loads(blobs["independent-review.json"])["books"]
    require(receipt["independent_review_sha256"] == PINS["independent-review.json"] and
            receipt["period"] == [START, "2019-05-01"] and receipt["mode"] == 0 and
            receipt["profile"] == "conservative" and receipt["equity_cap"] == 20, "T1 metadata")
    selected = {}
    for a in receipt["results"]:
        name = a["book"]
        key = START + "/0/" + name.replace("-", "/")
        z = audit[name]
        require(key not in selected and a["trace_sha256"] == z["trace_sha256"] and
                a["witness_sha256"] == z["witness_sha256"], key)
        selected[key] = (a["trace_sha256"], "T1")
        require(z["modeled_release_calendar"]["last_paid"] == "2019-04-05" and
                z["claims_open"] == a["open_claims"] == 0 and
                z["claims_accrued"] == z["claims_paid"] == a["paid_claims"] and
                Q(z["rights_accrued"]) == Q(z["rights_paid"]) == Q(a["paid_dividends_usd"]), name)
        v, e, r = (Q(z[x]) for x in ("nav", "equity", "rights"))
        require(r == Q(a["dividend_receivables_usd"]) == Q(z["unsettled_sales"]) ==
                Q(a["unsettled_sales_usd"]) == 0 and v == Q(a["nav_usd"]) and
                e == Q(a["marked_positions_usd"]) and v-e == Q(z["cash"]) == Q(a["settled_cash_usd"]), name)
        bound = 10000 - loss(v, e, r)
        require(bound == Q(z["slack"]) == Q(a["slack_usd"]) and bound >= 0, name)
    require(len(selected) == len(audit) == 3, "T1 count")
    q = list(csv.DictReader(io.StringIO(blobs["t2_queue.csv"].decode("utf-8"))))
    require(len(q) == len({row["key"] for row in q}) == 87, "T2 count")
    for row in q:
        key = row["key"]
        if key.startswith(START + "/"):
            require(key not in selected, "overlap " + key)
            selected[key] = (row["trace_sha256"], "T2-" + row["batch"])
    require(Counter(v[1] for v in selected.values()) == {"T1": 3, "T2-P": 1, "T2-B": 26}, "partition")
    require(expected == {k: v[0] for k, v in selected.items()}, "trace pins")
    return selected


def synthetic():
    # Fixed portfolios only. These quantities are not observations.
    cash, e, n = Q("80000"), Q("15000"), 1000
    v = cash + e
    for d, ref in [(Q(".15") - Q(".1385"), Q("11.50")), (Q(".175"), 175)]:
        require(n*d == ref and loss(v + n*d, e, n*d) == loss(v, e, 0), "unpaid")
    late = n * Q(".37")
    paid_loss = loss(cash + late + e, e, 0)
    delayed_loss = loss(cash + e + late, e, late)
    require(delayed_loss - paid_loss == 370, "delay")


def main(hq, t1):
    rows = verify(load_pinned(Path(hq), Path(t1)))
    synthetic()
    buf = io.StringIO()
    out = csv.writer(buf, lineterminator="\n")
    out.writerow(["key", "source", "trace_sha256"])
    for k, (digest, source) in sorted(rows.items()):
        out.writerow([k, source, digest])
    sys.stdout.buffer.write(buf.getvalue().encode("ascii"))


if __name__ == "__main__":
    main(*sys.argv[1:])

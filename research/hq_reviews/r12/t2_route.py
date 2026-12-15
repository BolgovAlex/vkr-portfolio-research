"""Audit the archived queue and the baseline only. No imports from the engine."""
import csv
import gzip
import io
import json
import sys
from collections import Counter
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

AREA = Path("research/algorithm_growth/annual_joint_caps")
SOL = Path("research/algorithm_growth/m05_t2_r11b/evidence")
QUEUE = Path("research/hq_reviews/r11/t2_queue.csv")
A, B, C = "2017-03-31", "2018-04-30", "2020-12-31"
LAYERS = {True: "b2763fea99b3329e6d310674dd2457b0347a6bebe295692fa257adabc4eb4015",
          False: "42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab"}
PINS = {
    "protocol.json": "1832e3164d758b5af9d9dd8ea4a8c9a3c1a86548cab8a87e12e4ace6588f36a7",
    "transfer/protocol.json": "c1afffac6a4e55dc678c9f310c27f4cd2c50861c283b005ec6a5321cf17a6337",
    "paths.json.gz": "392b61a7a54295722c022f91d16b745cd0f17deed7b2124869f664b0bd2ffccb",
    "transfer/paths.json.gz": "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73",
    "assess.py": "a58f335a2ac4a7d10c5d23487c611c6b435c009813d07021616797de0a4fa2af",
    "replay.py": "987c9904c1a0ccf09074bd05372ebe878e43c97b27fe6bbebcd182af2edf55b7",
}


def check(condition, message):
    if not condition:
        raise ValueError(message)


def raw(path, pin):
    content = path.read_bytes()
    check(sha256(content).hexdigest() == pin, str(path))
    return content


def csv_rows(buf):
    return list(csv.DictReader(io.StringIO(buf.decode("utf-8"))))


def dispatch(base, day):
    if day == C:
        return {}
    check(day in (A, B), "outside T2")
    return dict(transfer_path=Path(base) / AREA / "transfer/protocol.json", origin_override=day)


def load_data(base, hq, sol):
    files = {f: raw(base / AREA / f, h) for f, h in PINS.items()}
    todo = raw(hq / QUEUE, "8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2")
    receipt = json.loads(raw(sol / SOL / "independent-review.json",
                             "abdcd82ac3991de5621a0de5d10a172dfde2f170000b666efd980e71810431ef"))
    records = {f: raw(sol / SOL / f, receipt["checked_files"][f])
               for f in ("t2_status.csv", "t2_summary.json", "law_bounds.json", "appendix_summary.json")}
    runs = json.loads(gzip.decompress(files["transfer/paths.json.gz"]))
    runs[C] = json.loads(gzip.decompress(files["paths.json.gz"]))
    plan = json.loads(files["protocol.json"])
    transfer = json.loads(files["transfer/protocol.json"])
    check(set(runs) == {A, B, C} and set(transfer["calendars"]) == {A, B}, "calendars")
    index = {}
    for day, scenarios in runs.items():
        spec = transfer["calendars"][day] if day != C else plan
        digest = PINS["protocol.json"] if day == C else sha256(
            b"\0".join((files["protocol.json"], files["transfer/protocol.json"], day.encode()))).hexdigest()
        count = spec.get("scheduled_decisions", 12)
        check([s["mode"] for s in scenarios] == [0, 1, 2], day)
        for s in scenarios:
            check(s["protocol_sha256"] == digest and len(s["scheduled_exec"]) == count, day)
            check(s["source_sha256"]["nominal_year"] == LAYERS[day != C], day)
            for method in ("kelly", "markowitz"):
                books = s["results"]["conservative/" + method + "/20"]
                check(books.keys() == plan["access"].keys(), "masks")
                for mask, a in books.items():
                    key = f"{day}/{s['mode']}/{method}/{mask}"
                    check(a["marks"] == 253 and a["signals"] == count and a["complete"] is True
                          and a["stop"] is None and a["last_mark"] == spec["terminal"], key)
                    index[key] = (s, a)
    return index, csv_rows(todo), records, receipt


def audit(index, queue, records, receipt):
    table = csv_rows(records["t2_status.csv"])
    status = {r["key"]: r for r in table}
    check(len(index) == len(table) == len(status) == 90 and status.keys() == index.keys(), "keys")
    known = {B + "/0/" + k for k in ("kelly/pair_24", "kelly/pair_34", "markowitz/pair_24")}
    check(known == receipt["books"].keys() and receipt["ledger_calls"] == 0, "offline scope")
    check(len(queue) == len(set(index) - known) == 87, "count")
    check([r["key"] for r in queue[:2]] == [B + "/0/kelly/base", C + "/0/kelly/pair_24"], "P")
    check([r["batch"] for r in queue] == list("PP" + "B"*26 + "A"*30 + "C"*29), "order")
    check({r["key"] for r in queue} == set(index) - known, "partition")
    aliases = Counter(a["trace_sha256"] for s, a in index.values())
    check(len(aliases) == 85, "aliases")
    for key, (s, a) in index.items():
        r = status[key]
        check(key.split("/") == [r[f] for f in ("calendar_origin", "regime", "method", "mask")], key)
        check(r["trace_sha256"] == a["trace_sha256"] and
              Q(r["regime_weight"]) == Q(s["market"]["weight"]), key)
        v, e = Q(a["nav_usd"]), Q(a["retained_equity_usd"])
        check(v == Q(r["nav_usd"]) and e == Q(r["equity_usd"]) and
              Q(a["fees_usd"]) == Q(r["fees_usd"]) == Q(r["turnover_from_fees_usd"]) * Q(3, 10000), key)
        slack = v - 90000 - Q(26, 125) * e
        check(Q(r["slack_before_writeoff_usd"]) == slack, key)
        if key in known:
            check(r["status"] == "PASS" and Q(r["R_usd"]) == 0 and
                  Q(r["loss_after_writeoff_usd"]) == 10000 - slack <= 10000, key)
        else:
            check(r["status"] == "UNKNOWN" and all(r[t] == "" for t in
                  ("R_usd", "settled_cash_usd", "unsettled_sales_usd", "loss_after_writeoff_usd")), key)
    for n, q in enumerate(queue, 1):
        key = q["key"]
        r = status[key]
        check(int(r["queue_order"]) == n and q["batch"] == r["batch"] and
              r["trace_sha256"] == q["trace_sha256"] and int(q["same_digest_rows"]) == aliases[q["trace_sha256"]]
              and Q(r["slack_before_writeoff_usd"]) == Q(q["slack_usd_at_1pct"]), key)
    laws = json.loads(records["law_bounds.json"])
    seen = set()
    for law in laws:
        day, method, family = (law[f] for f in ("calendar_origin", "method", "family"))
        seen.add((day, method, family))
        pairs = {"series": ("pair_12", "pair_34"), "separated": ("pair_13", "pair_24")}[family]
        for q in (0, 1):
            mass = sum(Q(row["regime_weight"]) * (1-q if row["mask"] == "base" else Q(q, 2))
                       for row in table if row["calendar_origin"] == day and row["method"] == method
                       and row["mask"] in (*pairs, "base") and row["status"] == "UNKNOWN")
            for side, expected in (("lower", 0), ("upper", mass)):
                check(Q(law[side+"_intercept"]) + q*Q(law[side+"_q_coefficient"]) == expected, str(law))
    check(len(seen) == len(laws) == 12, "laws")
    appendix = json.loads(records["appendix_summary.json"])["books"]
    check(len(appendix) == 30 and {r["key"] for r in appendix} == {k for k in index if k.startswith(B)}, "B")
    for row in appendix:
        key = row["key"]
        label = "NO_ENTITLEMENT" if key in known else "UNKNOWN"
        check(row["trace_sha256"] == status[key]["trace_sha256"] and row["ordinary_nvt_status"] == label
              and row["registry_status_counts"] == {label: 36}, key)
    check(sum(r["claims"] for r in receipt["books"].values()) == 60, "claims")


def main(base, hq, sol):
    index, queue, records, receipt = load_data(base, hq, sol)
    audit(index, queue, records, receipt)
    print("R11b public metadata OK. T1 3, T2 pending 87. No ledger calls.")
    for day in (A, B, C):
        s = index[day + "/0/kelly/base"][0]
        print(day, len(s["scheduled_exec"]), sorted(dispatch(base, day)), s["protocol_sha256"])
    for q in queue[:2]:
        key = q["key"]
        s, a = index[key]
        print("P", key, a["trace_sha256"], a["orders"], a["fills"], a["nav_usd"])
    print("P -> B -> A -> C:", *[sum(r["batch"] == b for r in queue) for b in "PBAC"])


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))

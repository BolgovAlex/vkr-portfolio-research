import collections
import csv
import hashlib
import json
from pathlib import Path

p = Path(__file__).resolve().parent
s = p / "shared"


def read(f):
    return list(csv.DictReader(f.open()))


def key(r):
    return tuple(r[k] for k in ("year", "signal", "date", "security_id"))


def require(ok):
    if not ok:
        raise ValueError("STOP")


require(
    hashlib.sha256((s / "attempt.txt").read_bytes()).hexdigest()
    == "8bb1af1ce78fcc94e75a0eb730bb5b0917f3f87da437df6a3b80d533ffb38fed"
)
require(
    hashlib.sha256((p / "keys.csv").read_bytes()).hexdigest()
    == "f548b534533b8646def3215e1ca1f64ea115f3f11e1d8e1397e532bf56adb835"
)
log = (s / "attempt.txt").read_text().splitlines()
require(log[-1] == "END")
for name in "links events receipts cta".split():
    f = s / (name + ".csv")
    require(f"{name} {hashlib.sha256(f.read_bytes()).hexdigest()} {len(read(f))}" in log)
keys = read(p / "keys.csv")
links = read(s / "links.csv")
require(len(links) == 307 and list(map(key, links)) == list(map(key, keys)))
require(list(map(key, read(s / "events.csv"))) == [key(r) for r in keys if r["focus"] == "1"])
attempts = [json.loads(r[5:]) for r in log if r.startswith("HTTP ")]
reports = read(s / "receipts.csv")
bydate = {t["date"]: t for t in reports}
require(19 <= len(reports) <= 38 and len(bydate) == 19)
require(
    {(r["date"], r["attempt"], r["status"]) for r in reports if r["attempt"] != "0"}
    == {(r["date"], str(r["attempt"]), r["status"]) for r in attempts if r["status"] != "START"}
)
require(sum(t["status"] == "START" for t in attempts) == len(attempts) // 2)
allowed = {(r["date"], r["symbol"]) for r in links if r["status"] == "SIGNAL_ONLY"}
cta = read(s / "cta.csv")
counts = collections.Counter()
for r in cta:
    require(bydate[r["date"]]["status"] == "PASS" and (r["date"], r["symbol"]) in allowed)
    counts[r["date"]] += 1
require(all(counts[d] == int(r["retained"]) for d, r in bydate.items()))
groups = collections.Counter((t["date"][:4], t["status"]) for t in bydate.values())
focus = collections.Counter(bydate[r["date"]]["status"] for r in keys if r["focus"] == "1")
print(groups, focus, len(cta), len(reports), sum(int(r["observed_bytes"] or 0) for r in reports))
print([d for d, r in bydate.items() if r["status"] != "PASS"])

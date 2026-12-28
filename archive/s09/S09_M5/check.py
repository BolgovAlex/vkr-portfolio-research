"""Run the author and both independent implementations on the same bytes."""
import argparse
import csv
import hashlib
import io
import json
import subprocess
import sys
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
MANIFEST = "8ac7cf47e597401c1af883dfdd5cf3905cd5deb8f0fd74c10e03a5067ce8e834"


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def read(name):
    return (HERE/name).read_bytes()


def rows(name):
    return list(csv.DictReader(io.StringIO(read(name).decode())))


def cells():
    t = rows("trades.csv")
    require(t[:16] == rows("anchors.csv") and len(t) == 1608, "anchors")
    out = io.StringIO()
    write = csv.writer(out, lineterminator="\n").writerow
    fields = "model signal security_id ticker rounding current classification quantity".split()
    write(fields+"shares_low shares_high gap_down_shares gap_up_shares down_id up_id".split())
    for lo, hi in zip(t[::2], t[1::2]):
        require(all(lo[k] == hi[k] for k in fields) and (lo["side"], hi["side"]) == ("down", "up"),
                "unpaired rows")
        unit = F(lo["price"])/F(lo["nav"])
        m = int(lo["quantity"])
        d, u = (F(r["distance"])/unit for r in (lo, hi))
        require(0 < d <= 1-u < 1 and F(lo["threshold"]) == unit*m and
                F(hi["threshold"]) == unit*(m+1), "cell gap")
        write([lo[k] for k in fields]+[m+d, m+1-u, d, u, lo["row_id"], hi["row_id"]])
    return out.getvalue().encode()


def review(script):
    command = [sys.executable, "-I", "-S", "-B", str(HERE/script)]
    raw = subprocess.check_output(command, cwd=ROOT).replace(b"\r\n", b"\n")
    result = json.loads(raw)
    require(result["status"] == "PASS", script)
    print(script, "PASS", len(result["rejected"]), "mutations rejected")
    return raw


def verify_minimum(upper):
    summary = json.loads(read("summary.json"))
    t, h = rows("trades.csv"), rows("holds.csv")
    for rows_, fields in ((t, ("trades",)), (h, ("holds",))):
        for group in fields:
            for field in ("lower", "upper"):
                ok = [r for r in rows_ if r["status"] == "BOUNDED"]
                bound = min(F(r[field]) for r in ok)
                require(bound == F(summary[group]["minimum_"+field]) and
                        [r["row_id"] for r in ok if F(r[field]) == bound] ==
                        summary[group]["argmin_"+field], group+field)
    require(len(upper["rows"]) == 1608+176+16, "upper coverage")
    for r in t+h:
        if r["status"] == "BOUNDED":
            ticks, gross = upper["rows"][r["row_id"]]
            require(F(ticks, 10**54) <= F(r["upper"]) and gross > 0, "upper/horizon")
    require(min(F(r["cash_lower"]) for r in h) == 0, "HOLD cash")
    print("minimum trade bounds", summary["trades"]["minimum_lower"], summary["trades"]["minimum_upper"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--save-reviews", action="store_true", help="write receipts and cells")
    args = parser.parse_args()
    require(sha(read("inputs.json")) == MANIFEST, "input manifest")
    subprocess.run([sys.executable, "-I", "-S", "-B", str(HERE/"run.py")], cwd=ROOT, check=True)
    records = {"lower.json": review("check_lower.py"), "upper.json": review("check_upper.py"),
               "cells.csv": cells()}
    verify_minimum(json.loads(records["upper.json"]))
    for name, raw in records.items():
        if args.save_reviews:
            (HERE/name).write_bytes(raw)
        require(raw == read(name), name)
    names = ["run.py", "bounds.py", "check.py", "check_upper.py", "check_lower.py",
             "inputs.json", "outputs.json", "PROTOCOL.md", "METHOD.md", "LOWER_REVIEW.md",
             "UPPER_REVIEW.md", *records]
    stamp = (json.dumps({n: sha(read(n)) for n in sorted(names)}, indent=2)+"\n").encode()
    if args.save_reviews:
        (HERE/"checksums.json").write_bytes(stamp)
    require(read("checksums.json") == stamp, "check receipts")
    print("PASS", sys.version.split()[0], "43 inputs, 804 cells, 1608 trade sides, 176 holds", sha(stamp))


if __name__ == "__main__":
    main()

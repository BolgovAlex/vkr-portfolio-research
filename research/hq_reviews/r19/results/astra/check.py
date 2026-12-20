"""Run from a clean checkout. Compare derived bytes and independent receipts."""
import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import gate
import risk
import run

F = gate.F
ROOT = gate.ROOT


def probe():
    # A true CDF tie, partial atom, and a tie between two boundary losses.
    cases = [([1, 21], [95, 5], 1, 21, [0, 5]),
             ([-5, 10, 30], [93, 5, 2], 10, 18, [0, 3, 2]),
             ([1, 8, 8], [90, 4, 6], 8, 8, [0, 2, 3])]
    report = {}
    for losses, weights, var, es, used in cases:
        got = risk.tail(list(map(F, losses)), [F(p, 100) for p in weights])
        gate.equal("tail", (F(var), F(es), [F(p, 100) for p in used]), got)
        report[str(losses)] = dict(masses_pct=weights, var95=var, es95=es, taken_pct=used)
    # A missing 4/9 path neither disappears nor earns a zero loss.
    rows = json.loads((HERE/"evidence.json").read_bytes())["paths"][:3]
    rows[0]["nav_usd"] = "75000"
    rows[1].update(status="UNKNOWN", nav_usd=None)
    rows[2]["nav_usd"] = "90000"
    partial, used = risk.outcome(rows)
    gate.equal("partial", (F(5, 9), F(4, 9), F(1, 9), F(5, 9), F(0), F(4, 9)),
               tuple(partial[k] for k in ("known_mass", "unknown_mass", "p10_low",
                                          "p10_high", "p25_low", "p25_high")))
    gate.equal("unknown metrics", True, all(partial[k] is None for k in risk.MEASURES))
    gate.equal("no partial tail", [None]*3, used)
    report["one_unknown"] = {k: None if v is None else str(v) for k, v in partial.items()}
    for r, weight in zip(rows, ("1/5", "0", "4/5")):
        r["weight"] = weight
    try:
        risk.outcome(rows)
    except gate.Stop as err:
        report["renormalized"] = {"status": "STOP", "first_difference": err.data}
    else:
        raise ValueError("accepted renormalization")
    return report


def command(name, *args):
    raw = subprocess.check_output([sys.executable, "-I", "-S", "-B", str(HERE/name), *args],
                                  cwd=ROOT).replace(b"\r\n", b"\n")
    obj = json.loads(raw)
    gate.equal(name, "PASS", obj["status"])
    return raw


def check(save):
    data = run.calculate()
    run.verify(data)
    command("gate.py", str(HERE/"evidence.json"))
    records = {"boundary_checks.json": run.encoded(probe())}
    for topic, count in (("risk", 14), ("gate", 15)):
        raw = command("review_"+topic+".py")
        receipt = json.loads(raw)
        gate.equal(topic+".negative", count, len(receipt["rejected"]))
        records["review_"+topic+".json"] = raw
        print("PASS", topic, count, "mutations rejected")
    run.verify(records, save)
    names = ["PROTOCOL.md", "inputs.json", "outputs.json", "gate.py", "risk.py", "run.py",
             "check.py", "review_gate.py", "review_risk.py", "GATE_REVIEW.md", "RISK_REVIEW.md",
             *records]
    stamp = run.encoded({k: gate.digest((HERE/k).read_bytes()) for k in sorted(names)})
    run.verify({"checksums.json": stamp}, save)
    print("PASS", sys.version.split()[0], "5 inputs, 9 paths, 20 control comparisons, 36 signals, 2277 date keys")
    print("outputs", gate.digest(data["outputs.json"]), "checksums", gate.digest(stamp))
    print("H and B: summaries only. M2 identity STOP 0/4. M, H-M, B-M and daily replay UNKNOWN.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--save-reviews", action="store_true", help="materialize receipts")
    args = parser.parse_args()
    check(args.save_reviews)

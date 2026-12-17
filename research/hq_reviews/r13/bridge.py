"""Create U4 requests from the archived T2 receipts. Never run a ledger."""
from pathlib import Path
from hashlib import sha256
from fractions import Fraction as Q
import csv
import io
import json
import subprocess
import sys
import tempfile

T2 = Path("research/algorithm_growth/m05_t2_r12/evidence")
INTERVAL = Q("2303.957476")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def pin(path, expected):
    b = path.read_bytes()
    check(sha256(b).hexdigest() == expected, str(path))
    return b


def rows(content):
    result = list(csv.DictReader(io.StringIO(content.decode("utf-8"))))
    by_key = {r["key"]: r for r in result}
    check(len(by_key) == len(result) == 90, "incomplete or duplicate book")
    return by_key


def main(sol, u4):
    files = sol / T2
    table = pin(files / "t2_status.csv", "d72eb78b9d54d020ef417bad8a7db5bfab313870300dc56dca29149fff3c5b36")
    audit = pin(files / "independent-review.json", "1b048b71c63bbe04c265cfdc7896d29d468efa1d79c59c781cacd2d5f17421a7")
    orig = pin(u4 / "M05_U2/classification.csv", "85a73751e13347c02203293de428fb5f9c613c9e567ae02689f92756a4e52599")
    sample = pin(u4 / "M05_U4/nine.json", "6e26938b09ff16cb34c6fa7e7c4657840071b56521e9891ef55bc880132b5836")
    solver = u4 / "M05_U4/solve.py"
    pin(solver, "e24f2f6621c43ead7e5e38fc23d8616600f77e729a4dd91f020b0151bbecfc59")
    solved = pin(u4 / "M05_U4/result.json", "8ab9a98a7a50f1c6d79d35e9cdebc71788ecbd4cf2916529f63a5fd22cb8d08b")
    old = pin(sol / "research/algorithm_growth/m05_t1_r10/evidence/independent-review.json",
              "f28b581ba54458dc70bc960e73deef304a3c38ac7e77fa1cc2e43adfd25e1775")
    t1 = {"2018-04-30/0/"+n.replace("-", "/"):b for n,b in json.loads(old)["books"].items()}
    review = json.loads(audit)
    accepted, prior, full = review["books"], rows(orig), rows(table)
    check(accepted.keys() == prior.keys() == full.keys(), "key mismatch")
    check(review["daily_component_rows"] == 90 * 253 and review["verified_t2_rows"] == 87, "review")
    nine = json.loads(sample)["fixed"]
    check(len(nine) == 9 and all(Q(x) == 0 for x in nine.values()), "U4 hypothetical set")
    actual, terms = {}, {}
    for key, r in full.items():
        a, t = accepted[key], prior[key]
        h = r["trace_sha256"]
        check(h == r["trace_seen_sha256"] == t["trace_sha256"] == a["trace_sha256"], key)
        source = t1[key] if key in t1 else a
        check(h == source["trace_sha256"] and source["witness_sha256"] == r["witness_sha256"] and a["status"] == r["status"] == "PASS", key)
        v, e, c, u, x = [Q(r[col]) for col in
                         ("nav_usd", "equity_usd", "settled_cash_usd", "unsettled_sales_usd", "R_usd")]
        check(v == Q(a["nav_usd"]) == Q(t["nav"]) == c + u + e + x, key)
        check(e == Q(t["E"]) == Q(a["marked_positions_usd"]) and Q(t["L"]) == 100000-v, key)
        check(c == Q(a["settled_cash_usd"]) and u == Q(a["unsettled_sales_usd"]), key)
        check(0 <= x == Q(a["dividend_receivables_usd"]) == Q(a["rights_accrued_usd"])-Q(a["rights_paid_usd"]), key)
        check(100000-v+Q(26,125)*e+x == Q(r["loss_after_writeoff_usd"]) == Q(a["loss_after_writeoff_usd"]) <= 10000, key)
        check(actual.setdefault(h, x) == x and terms.setdefault(h, (v,e,c,u)) == (v,e,c,u), "conflicting digest")
    check(len(actual) == 85 and nine.keys() <= actual.keys(), "alias set")
    selected = {h:actual[h] for h in nine}
    check(sorted(x for x in selected.values() if x) == [Q(".99"), Q("1.32")], "nine")
    region = json.loads(solved)
    check(len(region["clauses"]) == 10 and not region["mixed"], "U4 region")
    for clause in region["clauses"]:
        check(any(selected.get(h, INTERVAL) < Q(bound) for h, bound in clause["limits"].items()), "strict")
    check(all(actual[h] <= INTERVAL for h in region["keys"]), "outside U4 box")
    for name, mapping in [("observed_9",selected), ("observed_85",actual)]:
        raw = (json.dumps({"fixed":{h:str(x) for h,x in mapping.items()}},sort_keys=True,indent=2)+"\n").encode()
        with tempfile.TemporaryDirectory() as tmp:
            inp = Path(tmp) / (name+".json")
            inp.write_bytes(raw)
            output = subprocess.check_output([sys.executable, "-B", str(solver.resolve()),
                                              "--evaluate", str(inp.resolve())], cwd=u4)
            ans = json.loads(output)
        check(ans["strictly_positive"] is True and ans["counterexample"] is None, name)
        check(len(ans["region"]["fixed"]) == (12 if len(mapping)==9 else 85), "incomplete fix")
        print(name, "positive", len(mapping), "nonzero", sum(x>0 for x in mapping.values()),
              "request SHA256", sha256(raw).hexdigest())
        if len(sys.argv) > 3:
            with (Path(sys.argv[3])/(name+".json")).open("xb") as f:
                f.write(raw)


if __name__ == "__main__":
    if len(sys.argv) not in (3,4):
        raise SystemExit("python -B bridge.py SOL U4 [new-output-folder]")
    if len(sys.argv) == 4:
        Path(sys.argv[3]).mkdir(parents=True, exist_ok=False)
    main(*map(Path,sys.argv[1:3]))

"""M05-U2 negative tests. Mutations exist in memory only. Run from the repository root."""
import copy
import json
import sys
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path.cwd()))
from M05_U2 import reviewer as r


def reject(test, fn, *args):
    try:
        fn(*args)
    except AssertionError:
        print("rejected", test)
        return
    raise AssertionError("accepted " + test)


if not __debug__:
    raise SystemExit("Run without -O")
files = r.verified_inputs()
csv = (r.HERE / "classification.csv").read_bytes()
raw = (r.HERE / "proofs.json").read_bytes()
assert sha256(raw).hexdigest() == "64747e7db0c798da15b998bead4a60eaba80b5c039521be8653e359597ab9238"
assert sha256(csv).hexdigest() == "85a73751e13347c02203293de428fb5f9c613c9e567ae02689f92756a4e52599"
proofs = json.loads(raw)
cases = {case["name"]: case for case in proofs["lp"]}
for name, field, value in [
    ("duplicate", "rank", 2),
    ("strict", "x", [1, 0, 1, 1]),
    ("strict", "y", [0, 2, -4]),
    ("incompatible", "farkas", [0, 0, 1]),
    ("sold_ignored", "coarse", 0),
    ("unused_invalid", "invalid_rho_columns", []),
    ("strict", "opt", "80000000001/10000000000"),
]:
    reject(name + "." + field, r.check_lp, cases[name] | {field: value})
table, days, plan = r.aggregates(files)
for label, old, new in [
    ("round up", b",59065,", b",59066,"),
    ("false PASS", b",UNKNOWN,", b",PASS,"),
    ("wrong rho", b"168759994/12828492503", b"168759995/12828492503"),
]:
    assert old in csv
    reject(label, r.check_csv, table, csv.replace(old, new, 1))
modified = copy.deepcopy(proofs)
modified["common_certified_q"]["3"] = [0, "180001/1000000"]
reject("common q", r.laws, table, days, plan, modified)
item = modified["synthetic"][1]
for entry in [item, *item["trace"][-2:]]:
    entry["cash"] = str(r.Q(entry["cash"]) + r.Q("0.01"))
    entry["R"] = str(r.Q(entry["R"]) - r.Q("0.01"))
    if "paid" in entry:
        entry["paid"] = str(r.Q(entry["paid"]) + r.Q("0.01"))
item["loss"] = str(r.Q(item["loss"]) - r.Q("0.01"))
item["sha256"] = sha256(json.dumps(item["trace"], sort_keys=True, separators=(",", ":")).encode()).hexdigest()
reject("shifted 0.01 with recomputed digest and NAV unchanged", r.payment_timing, modified["synthetic"])

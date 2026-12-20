"""R19 Astra. Read-only validation of the fixed annual summary export, never a replay."""
import csv
import hashlib
import io
import json
import re
import sys
from datetime import date
from fractions import Fraction as F
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
MANIFEST = "ef20437a5966e333bcaf0d29f4f6e1ee2c26eea13bef6787fbe0e8aafff0cc22"
R19 = "research/hq_reviews/r19/"
M04 = "research/mop_dynamic_policy/annual_replay/"
M2 = "S09_M2/"
NAMES = dict(H="historical_standard", B="boosted_standard", M="markowitz_standard")
FIELDS = ("signals", "submitted", "fills", "daily")
MASS = {"0": "1/9", "1": "4/9", "2": "4/9"}
START, END, SHORT = "2019-12-31", "2020-12-30", "2020-02-03"
SIGNALS = ("2019-12-31 2020-01-31 2020-02-28 2020-03-31 2020-04-30 2020-05-29 "
           "2020-06-30 2020-07-31 2020-08-31 2020-09-30 2020-10-30 2020-11-30").split()


class Stop(ValueError):
    def __init__(self, path, expected, observed):
        self.data = dict(path=path, expected=str(expected), observed=str(observed))
        super().__init__(str(self.data))


def equal(path, expected, observed):
    if type(expected) != type(observed) or expected != observed:
        raise Stop(path, expected, observed)


def compare(expected, observed, path="$"):
    if type(observed) != type(expected):
        raise Stop(path, type(expected).__name__, type(observed).__name__)
    if isinstance(expected, dict):
        equal(path+".keys", sorted(expected), sorted(observed))
        for key in expected:
            compare(expected[key], observed[key], path+"."+key)
    elif isinstance(expected, list):
        equal(path+".length", len(expected), len(observed))
        for k, (x, y) in enumerate(zip(expected, observed)):
            compare(x, y, f"{path}[{k}]")
    else:
        equal(path, expected, observed)


def unique(items):
    result = {}
    for key, value in items:
        if key in result:
            raise Stop(key, "unique JSON key", "duplicate")
        result[key] = value
    return result


def decode(raw):
    return json.loads(raw, object_pairs_hook=unique)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read_inputs():
    raw = (HERE/"inputs.json").read_bytes()
    equal("manifest", MANIFEST, digest(raw))
    pins = decode(raw)
    contents = {}
    for key, sha in {**pins["rules"], **pins["sha256"]}.items():
        raw = (ROOT/key).read_bytes()
        equal(key+".sha256", sha, digest(raw))
        if key in pins["git_blobs"]:
            blob = hashlib.sha1(f"blob {len(raw)}".encode()+b"\0"+raw).hexdigest()
            equal(key+".blob", pins["git_blobs"][key], blob)
        contents[key] = raw
    rows = csv.DictReader(io.StringIO(contents[R19+"sources.csv"].decode()))
    only = [(r["path"], r["revision"], r["sha256"]) for r in rows if r["chat"] == "Astra"]
    equal("sources.csv/Astra", [(p, pins["source_revision"], v) for p, v in pins["sha256"].items()], only)
    arch = decode(contents[M04+"result.json"])
    # The full source is hashed. Only the two authorized standard summaries are projected.
    names = (NAMES["H"], NAMES["B"])
    view = {k: arch[k] for k in ("calendar", "market_weights")}
    view["books"] = {s: {k: obj[k] for k in names} for s, obj in arch["books"].items()}
    for key in ("nominal_prefix", "zero_price_replacement", "tails"):
        view[key] = {n: arch[key][n] for n in names}
    inp, res = (decode(contents[M2+p+".json"]) for p in ("inputs", "result"))
    equal("M2.protocol", pins["sha256"][M2+"PROTOCOL.md"], inp["code"]["PROTOCOL.md"])
    for name in ("PROTOCOL.md", "result.json"):
        equal("M2.base/"+name, pins["sha256"][M04+name], inp["base"][M04+name])
    equal("M2.inputs", pins["sha256"][M2+"inputs.json"], res["status"]["inputs_sha256"])
    return view, inp, res


def hashes(ledger, key):
    equal(key+".fields", sorted(FIELDS), sorted(ledger))
    for f, v in ledger.items():
        equal(key+"."+f, True, bool(re.fullmatch("[0-9a-f]{64}", v)))


def header(a, i):
    cal = i["calendar"]
    compare(dict(marks=253, transitions=252, origin=START, terminal=END), a["calendar"], "M04.calendar")
    equal("calendar endpoints", (253, START, END, SHORT), (len(cal), cal[0], cal[-1], cal[22]))
    equal("calendar order", sorted(set(cal)), cal)
    for d in cal:
        equal("date", d, date.fromisoformat(d).isoformat())
    equal("month ends", SIGNALS, [d for d, e in zip(cal, cal[1:]) if d[:7] != e[:7]])
    equal("labels", list(MASS), list(a["books"]))
    equal("mass order", list(MASS.items()), list(a["market_weights"].items()))
    equal("cases", ["full0", "full1", "full2", "identity", "prefix0", "prefix1", "prefix2"],
          sorted(i["cases"]))
    for label, x in i["cases"].items():
        size = (23, 2) if label.startswith("prefix") else (253, 12)
        mass = MASS[label[-1]] if label.startswith("full") else "0"
        equal(label, (*size, mass), (x["days"], x["signals"], x["weight"]))
    equal("distinct M2 input receipts", 7, len({v["sha256"] for v in i["cases"].values()}))


def audit_book(row, label):
    ac, sm = row["accounting"], row["summary"]
    hashes(row["ledger_sha256"], label)
    equal(label+".counts", (253, 253, 12), (sm["sessions"], ac["independent_daily_nav_marks"],
                                         ac["independent_signal_batches"]))
    nav = F(ac["terminal_nav_usd"])
    equal(label+".NAV", nav, F(sm["terminal_nav_usd"]))
    equal(label+".positive NAV", True, nav > 0)
    equal(label+".NAV error", F(0), F(ac["maximum_nav_error_usd"]))
    equal(label+".return", nav/100000-1, F(ac["net_return"]))
    equal(label+".fills", sm["filled_lines"], ac["independent_fills"])
    refused = row["refusals"] if label == "M.identity" else row["execution_refusals"]
    equal(label+".submitted", sm["submitted_lines"], sm["filled_lines"]+sum(refused.values()))
    equal(label+".fees", F(sm["commissions_usd"]), F(ac["fees_usd"]))
    if label != "M.identity":
        equal(label+".horizon", ("complete", None, END, 253, 12),
              tuple(row[k] for k in ("status", "missing_input", "last_reconciled_date", "sessions", "decisions")))
        equal(label+".loss", 100000-nav, F(row["terminal_loss_usd"]))
    return dict(sessions=sm["sessions"], decisions=ac["independent_signal_batches"],
                terminal=row.get("last_reconciled_date"), nav_usd=sm["terminal_nav_usd"],
                ledger_sha256=row["ledger_sha256"])


def extract(a, i, m):
    header(a, i)
    paths, controls = [], []
    for p in "HB":
        name = NAMES[p]
        equal(p+".M2 count", 3, len(m["books"][p]))
        for s, mass in MASS.items():
            label = p+"."+s
            row = a["books"][s][name]
            core = audit_book(row, label)
            link = {k: row[k] for k in ("accounting", "summary", "ledger_sha256")}
            link.update(weight=mass, refusals=row["execution_refusals"])
            compare(link, m["books"][p][int(s)], "M2.books."+label)
            prefix = row["causal_prefix"]
            equal(label+".prefix", SHORT, prefix["through"])
            hashes(prefix["ledger_sha256"], label+".prefix")
            paths.append(dict(policy=p, scenario=s, weight=mass, kind="weighted", status="PASS",
                              **core, prefix_sha256=prefix["ledger_sha256"]))
        for kind in ("nominal_prefix", "zero_price_replacement"):
            r = a[kind][name]
            core = audit_book(r, p+"."+kind)
            compare(i["controls"][name], core["ledger_sha256"], p+"."+kind)
            if kind == "zero_price_replacement":
                for block in ("summary", "accounting"):
                    compare(a["nominal_prefix"][name][block], r[block], p+".zero."+block)
                equal(p+".direct", True, r["matches_direct_own_price_replay"])
                equal(p+".first", {}, r["first_difference_from_nominal_control"])
            controls.append(dict(policy=p, kind=kind, weight="0", status="PASS", **core))
    identity, state = m["identity"], m["status"]
    core = audit_book(identity, "M.identity")
    equal("M.weight", "0", identity["weight"])
    failed = [f for f in FIELDS if core["ledger_sha256"][f] != i["controls"][NAMES["M"]][f]]
    equal("M.control failures", list(FIELDS), failed)
    equal("M.mismatches", failed, state["identity_mismatches"])
    equal("M.attempt", (["identity"], [], 12, 12, "UNKNOWN", "1"),
          tuple(state[k] for k in ("attempts", "accepted", "solves", "returned", "status", "unknown_mass")))
    equal("M.prefixes", {}, m["prefixes"])
    equal("M.paths", [], m["books"]["M"])
    equal("M.first_differences", sorted(FIELDS), sorted(identity["first_differences"]))
    controls.append(dict(policy="M", kind="identity", weight="0", status="STOP", **core))
    for s, mass in MASS.items():
        paths.append(dict(policy="M", scenario=s, weight=mass, kind="weighted", status="UNKNOWN",
                          sessions=None, decisions=None, terminal=None, nav_usd=None,
                          ledger_sha256=None, prefix_sha256=None))
    return dict(calendar=i["calendar"], paths=paths, controls=controls)


def validate(ref, candidate):
    # Compare in recorded order. Never sort or reweight a candidate to make it fit.
    compare(ref, candidate)
    return dict(status="PASS", scope="pinned summaries only", weighted_known=6,
                weighted_expected=9, M="UNKNOWN", M_identity="STOP", daily="UNKNOWN")


def main():
    try:
        if len(sys.argv) != 2:
            raise ValueError("supply evidence.json or -")
        ref = extract(*read_inputs())
        raw = sys.stdin.buffer.read() if sys.argv[1] == "-" else Path(sys.argv[1]).read_bytes()
        result = validate(ref, decode(raw))
    except (ValueError, KeyError, TypeError, OSError, IndexError) as e:
        print(json.dumps(dict(status="STOP", first_difference=getattr(e, "data", str(e)))))
        return 2
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    sys.exit(main())

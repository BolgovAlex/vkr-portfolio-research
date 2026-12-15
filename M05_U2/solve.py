"""M05-U2. Conditional terminal write-off certificates, no trading replay."""
import argparse
import csv
from fractions import Fraction as F
import gzip
from hashlib import sha1, sha256
import io
from itertools import product
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
CAPS = "research/algorithm_growth/annual_joint_caps/"
PIN = "e895f502c2bbcd84e95dd99c0a43b3eca785fc134e145ac435b542e107f40abc"
PLAN = "21387fc8b1f516eb2c4f91ca78bd4ec2db29edfb18f63d34ee7c611be65838ca"
EXTERNAL = {"probe_m05.py": "hq", "HQ_REVIEW_R9.md": "r9",
            "rights_control.py": "hq10", "HQ_REVIEW_R10.md": "r10"}
METHODS = ("kelly", "markowitz")
DATES = ("2017-03-31", "2018-04-30", "2020-12-31")
FAMILIES = {"series": ["pair_12", "pair_34"], "separated": ["pair_13", "pair_24"]}
RATE, H, TAIL = F(3, 10000), F(26, 125), F(1, 100)
LEVELS = (3, 4, 5)


def verify(ok, context):
    if not ok:
        raise ValueError(context)


def pinned():
    raw = (HERE / "inputs.json").read_bytes()
    verify(sha256(raw).hexdigest() == PIN, "inputs.json")
    verify(sha256((HERE / "PROTOCOL.md").read_bytes()).hexdigest() == PLAN, "PROTOCOL.md")
    data = {}
    for item in json.loads(raw):
        path, rev = item["path"], item["revision"]
        name = Path(path).name
        if name in EXTERNAL:
            local = ROOT.parent / EXTERNAL[name] / name
            blob = local.read_bytes() if local.is_file() else subprocess.check_output(
                ["git", "show", rev + ":" + path], cwd=ROOT, env=dict(os.environ, GIT_NO_LAZY_FETCH="1"))
        else:
            blob = (ROOT / path).read_bytes()
        verify(sha256(blob).hexdigest() == item["sha256"], path)
        verify(sha1(f"blob {len(blob)}\0".encode() + blob).hexdigest() == item["blob"], path)
        data[path] = blob
    verify(len(data) == 25, "missing or duplicate inputs")
    return data


def baseline(data):
    for script, args, log in (("solve.py", ["--check"], "author.txt"), ("reviewer.py", [], "reviewer.txt")):
        out = subprocess.check_output([sys.executable, "-B", "M05_U1/" + script, *args], cwd=ROOT)
        # The independent receipt includes the actual interpreter version.
        expected = data["M05_U1/" + log].splitlines()
        if script == "reviewer.py":
            expected[0] = ("Python " + sys.version.split()[0]).encode()
        verify(out.splitlines() == expected, log)
        print("U1", script, "OK")
    with tempfile.TemporaryDirectory() as work:
        probe = Path(work) / "rights_control.py"
        probe.write_bytes(data["research/hq_reviews/r10/rights_control.py"])
        out = subprocess.check_output([sys.executable, "-B", str(probe), str(ROOT)], cwd=work)
        verify(sha256(out.replace(b"\r\n", b"\n")).hexdigest() ==
               "a3e426373aaf2145876d2dc08b3509d904022ab596f2bcc4d3cc43510caaa14a", "HQ")
        print("HQ rights_control.py OK")


def dot(u, v):
    return sum((x * y for x, y in zip(u, v, strict=True)), F(0))


def rank(columns):
    pivots = {}
    for col in columns:
        v = list(col)
        for k in range(len(v)):
            item = v[k]
            if item:
                if k not in pivots:
                    pivots[k] = [z / item for z in v]
                    break
                v = [z - item * p for z, p in zip(v, pivots[k])]
    return len(pivots)


def dual(p, h):
    verify(min(p, h) >= 0, "negative rate")
    return (F(0), p / (1 + p / 2), h / (1 + p / 2))


def certify(name, cols, rhs, rho, x=None, y=None, farkas=None):
    """Check all columns, even unused ones. Feasibility plus equal values proves optimality."""
    cols = [tuple(map(F, col)) for col in cols]
    d = tuple(map(F, rhs))
    verify(len(d) == 3 and min(d) >= 0, name)
    for b, s, e, a, r in cols:
        verify(min(b, s, e, a, r) >= 0 and r <= a, name)
    matrix = [(b + s, s + a / 2, e) for b, s, e, a, _ in cols]
    rewards = [col[-1] for col in cols]
    result = dict(name=name, columns=cols, rhs=d, rho=rho, rank=rank(matrix))
    if farkas is not None:
        verify(dot(d, farkas) < 0 and all(dot(v, farkas) >= 0 for v in matrix), name)
        return dict(result, status="INFEASIBLE", farkas=farkas)

    x, y = tuple(map(F, x)), tuple(map(F, y))
    verify(all(z >= 0 for z in x) and len(x) == len(cols), name)
    verify(tuple(dot(x, [v[j] for v in matrix]) for j in range(3)) == d, name)
    gaps = [dot(col, y) - r for col, r in zip(matrix, rewards)]
    verify(min(gaps, default=0) >= 0 and dot(x, gaps) == 0, name)
    optimum = dot(x, rewards)
    verify(optimum == dot(y, d) and optimum <= 2 * d[1], name)
    upper = None
    invalid = []
    if rho is not None:
        p, h = rho
        yr = dual(p, h)
        for i, ((_, s, e, a, r), v) in enumerate(zip(cols, matrix)):
            slack = p * s + h * e - r
            if slack < 0:
                invalid.append(i)
            verify((1 + p / 2) * (dot(yr, v) - r) == slack + p * (a - r) / 2, name)
        if not invalid:
            upper = dot(yr, d)
            verify(upper >= optimum and all(dot(yr, v) >= r for v, r in zip(matrix, rewards)), name)
    return dict(result, status="OPTIMAL", x=x, y=y, opt=optimum, dual_slack=gaps,
                coarse=upper, invalid_rho_columns=invalid)


def examples():
    # Hand-specified certificates. reviewer.py independently enumerates bases.
    d = (100, 100, 0, 4, 4)
    n = (100, 100, 0, 0, 0)
    h = (100, 0, 100, 4, 4)
    g = (96, 100, 0, 0, 0)
    z = (0, 0, 0, 0, 0)
    rates = (F(1, 25), F(1, 25))
    ym = dual(*rates)
    other = (F(1, 25), F(3, 50))
    tests = [
        certify("strict", [d, n, h, g], [500, 204, 100], rates, [1, 1, 1, 0], [-1, 2, 1]),
        certify("tight", [d, h], [300, 104, 100], rates, [1, 1], ym),
        certify("degenerate", [d, n, h, g], [100, 2, 100], rates, [0, 0, 1, 0], ym),
        certify("duplicate", [d, d, z], [200, 102, 0], rates, [F(1, 2), F(1, 2), 0], ym),
        certify("zero", [z], [0, 0, 0], rates, [0], [0, 0, 0]),
        certify("orphan", [(10, 0, 0, 1, 1)], [10, F(1, 2), 0], rates, [1], [0, 2, 0]),
        certify("mixed", [d, (100, 0, 100, 6, 6)], [300, 105, 100], other, [1, 1], dual(*other)),
        certify("incompatible", [d], [100, 2, 100], rates, farkas=[0, 0, -1]),
        certify("cash", [n], [400, 200, 0], rates, [2], [0, 0, 0]),
        certify("fractional", [d], [100, 51, 0], rates, [F(1, 2)], ym),
        certify("sold_ignored", [d], [200, 102, 0], (F(0), rates[1]), [1], ym),
        certify("unused_invalid", [n, d], [200, 100, 0], (F(0), rates[1]), [1, 0], [-1, 2, 0]),
        certify("no_claims", [(50, 0, 55, 0, 0)], [50, 0, 55], rates, [1], [0, 0, 0]),
    ]
    verify(tests[0]["opt"] == 8 < tests[0]["coarse"] == F(608, 51), "strict")
    verify(tests[1]["opt"] == tests[1]["coarse"] == 8, "tight")
    verify(100 * (1 + RATE) <= 150 < 200 * (1 + RATE), "shared cash")
    verify(tests[5]["coarse"] is None and tests[10]["coarse"] is None, "invalid ratio")
    verify(tests[11]["invalid_rho_columns"] == [1] and tests[11]["coarse"] is None, "unused")
    verify([r["rank"] for r in tests] == [3, 2, 3, 1, 0, 1, 2, 1, 1, 1, 1, 2, 1], "ranks")
    return tests


def synthetic(due):
    """Small complete event record, with a claim surviving disposal of its parent."""
    verify(due in (5, 7), due)
    trace = []
    cash, unsettled, paid, accrued = map(F, (100000, 0, 0, 0))
    buy = sell = fee = F(0)
    units = 0

    def snapshot(event, **details):
        verify(cash >= 0 and accrued >= paid and unsettled >= 0, event)
        verify(cash + unsettled == 100000 - buy + sell - fee + paid, event)
        trace.append(dict(step=len(trace), event=event, cash=cash, unsettled=unsettled,
                          R=accrued - paid, paid=paid, A=accrued, B=buy, S=sell, C=fee,
                          units=units, **details))

    snapshot("start")
    buy, units = F(53137), 2
    fee = RATE * buy
    cash -= buy + fee
    snapshot("buy")
    accrued = F("600.0075")
    snapshot("accrue", due=due, amount=600, other_due=5, other_amount="3/400")
    sell, units = F("36527.27"), 1
    fee += RATE * sell
    unsettled = sell * (1 - RATE)
    snapshot("sell")
    cash += unsettled
    unsettled = F(0)
    snapshot("settle")
    paid = F("0.0075") + (600 if due == 5 else 0)
    cash += paid
    snapshot("pay")
    equity, remaining = F("8367.78"), accrued - paid
    nav = cash + unsettled + remaining + equity
    loss = 100000 - nav + H * equity + remaining
    snapshot("terminal", E=equity, nav=nav)
    raw = json.dumps(trace, sort_keys=True, default=str, separators=(",", ":")).encode()
    verify(nav == F("92331.158219") and (loss > 10000) == (due == 7), due)
    return dict(trace=trace, sha256=sha256(raw).hexdigest(), B=buy, S=sell, C=fee, E=equity,
                A=accrued, R=remaining, V=buy + sell, nav=nav, cash=cash, unsettled=unsettled, loss=loss)


def records(data):
    plan = json.loads(data[CAPS + "protocol.json"])
    transfer = json.loads(data[CAPS + "transfer/protocol.json"])
    runs = json.loads(gzip.decompress(data[CAPS + "transfer/paths.json.gz"]))
    verify(set(runs) == set(transfer["calendars"]) == set(DATES[:2]), "early windows")
    runs[plan["origin"]] = json.loads(gzip.decompress(data[CAPS + "paths.json.gz"]))
    verify(set(runs) == set(DATES) and plan["families"] == FAMILIES, "laws")
    verify(F(plan["commission_bps"]) == 3 and plan["initial_usd"] == 100000, "terms")
    u1 = json.loads(data["M05_U1/result.json"])["rows"]
    for date in DATES:
        verify([r["mode"] for r in runs[date]] == [0, 1, 2], date)
        for rep in runs[date]:
            mode = rep["mode"]
            verify(F(rep["market"]["weight"]) == F((1, 4, 4)[mode], 9), mode)
            for method in METHODS:
                cases = rep["results"][f"conservative/{method}/20"]
                verify(cases.keys() == plan["access"].keys(), date)
                for mask, item in cases.items():
                    key = f"{date}/{mode}/{method}/{mask}"
                    verify(item["complete"] and item["stop"] is None and item["marks"] == 253, key)
                    nav, e, loss, c = (F(item[k]) for k in
                                       ("nav_usd", "retained_equity_usd", "loss_usd", "fees_usd"))
                    verify(nav + loss == 100000 and min(e, c, nav - e) >= 0, key)
                    v = c / RATE
                    s0 = (v - e - loss + c) / 2
                    t = 10000 - loss - H * e
                    a, b = map(F, u1[f"{method}/{date}/{mode}/{mask}"])
                    verify(t == 10000 - a - b / 100 and t >= 0 and s0 >= 0, key)
                    cap = min(nav - e, 2 * s0)
                    # In these inputs 0 <= t < 2*S0, so the common rate cutoff is finite.
                    verify(t < cap, ("aggregate-only certificate: re-evaluate status", key))
                    # Witnesses for the stripped aggregate equations, NOT trading histories.
                    # At A=R any value below both upper bounds can be realized algebraically.
                    verify(s0 <= v, key)
                    for r in (F(0), t, t + F(1, 100), cap):
                        sales = s0 - r / 2
                        purchases = v - sales
                        cash = nav - e - r
                        verify(min(cash, purchases, sales) >= 0 and
                               cash == 100000 - purchases + sales - c and
                               purchases - sales + c - r - e == loss, key)
                    star = t / (s0 + e - t / 2)
                    verify(dot(dual(star, star), (v, s0, e)) == t, key)
                    cents = (100 * t) // 1
                    verify(F(cents, 100) <= t < F(cents + 1, 100), key)
                    row = dict(key=key, trace_sha256=item["trace_sha256"], nav=nav, E=e, L=loss,
                               C=c, V=v, S0=s0, t=t, cap=cap, rho_star=star, cents=cents, actual="UNKNOWN")
                    for level in LEVELS:
                        p = F(level, 100)
                        bound = dot(dual(p, p), (v, s0, e))
                        verify((bound <= t) == (p <= star), key)
                        verify(bound <= cap and bound == p * (s0 - bound / 2 + e), key)
                        row[f"U{level}"] = bound
                        row[f"if{level}"] = "PASS" if bound <= t else "UNKNOWN"
                    yield row


def law_gaps(rows):
    # Count masks with their multiplicities. Never replace keys by distinct digests.
    table = {r["key"]: r for r in rows}
    out = []
    for level, date, method, family in product(LEVELS, DATES, METHODS, FAMILIES):
        masks = FAMILIES[family]
        p0, p1 = F(0), F(0)
        missing = []
        for mode, w in enumerate((1, 4, 4)):
            for mask in ("base", *masks):
                key = f"{date}/{mode}/{method}/{mask}"
                if table[key][f"if{level}"] == "UNKNOWN":
                    missing.append(key)
                    if mask == "base":
                        p0 += F(w, 9)
                    else:
                        p1 += F(w, 18)
        interval = []
        if min(p0, p1) <= TAIL:
            left = (TAIL - p0) / (p1 - p0) if p0 > TAIL else F(0)
            right = (TAIL - p0) / (p1 - p0) if p1 > TAIL else F(1)
            interval = [left, right]
        out.append(dict(percent=level, law=f"{date}/{method}/{family}", missing=missing,
                        p0=p0, p1=p1, certified_q=interval))
    joint = {}
    for level in LEVELS:
        spans = [r["certified_q"] for r in out if r["percent"] == level]
        common = []
        if all(spans):
            a, b = max(s[0] for s in spans), min(s[1] for s in spans)
            if a <= b:
                common = [a, b]
        verify(common == ([F(0), F(9, 50)] if level < 5 else []), level)
        joint[str(level)] = common
    return out, joint


def calculate(data):
    rows = sorted(records(data), key=lambda r: (r["rho_star"], r["key"]))
    verify(len(rows) == len({row["key"] for row in rows}) == 90, "key count")
    hashes = {}
    for row in rows:
        digest = row["trace_sha256"]
        amounts = {k: v for k, v in row.items() if k != "key"}
        verify(hashes.setdefault(digest, amounts) == amounts, "digest mismatch")
    verify(len(hashes) == 85, "digest count")
    counts = {}
    for level, expected in zip(LEVELS, (1, 3, 5)):
        missing = [r for r in rows if r[f"if{level}"] == "UNKNOWN"]
        n = len({r["trace_sha256"] for r in missing})
        verify(n == expected and len(missing) == expected, level)
        counts[str(level)] = dict(unknown_keys=len(missing), unknown_hashes=n)
    tests = examples()
    traces = [synthetic(5), synthetic(7)]
    a, b = traces
    for field in ("B", "S", "E", "A", "V", "nav", "C", "unsettled"):
        verify(a[field] == b[field], field)
    verify(a["cash"] - b["cash"] == b["R"] - a["R"] == 600, "partition")
    verify(a["sha256"] != b["sha256"], "synthetic digests")
    verify(a["loss"] == F("9409.340021") and b["loss"] == F("10009.340021"), "stress")
    verify(rows[0]["t"] == F("590.659979") and rows[0]["cents"] == 59065, "rounding")
    gaps, joint = law_gaps(rows)
    report = dict(lp=tests, synthetic=traces, counts=counts, gaps_by_q=gaps, common_certified_q=joint)
    stream = io.StringIO(newline="")
    fields = "key trace_sha256 nav E L C V S0 t cap rho_star cents actual U3 U4 U5 if3 if4 if5".split()
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    payload = (json.dumps(report, default=str, sort_keys=True, indent=2) + "\n").encode()
    return {"proofs.json": payload, "classification.csv": stream.getvalue().encode()}


def main():
    if not __debug__:
        raise SystemExit("Run without -O")
    cli = argparse.ArgumentParser(description=__doc__)
    action = cli.add_mutually_exclusive_group(required=True)
    action.add_argument("--check", action="store_true")
    action.add_argument("--emit", type=Path, help="write results to a new directory")
    args = cli.parse_args()
    data = pinned()
    if args.check:
        baseline(data)
    files = calculate(data)
    if args.emit:
        args.emit.mkdir()
    for name, raw in files.items():
        if args.check:
            verify((HERE / name).read_bytes() == raw, name)
        else:
            (args.emit / name).write_bytes(raw)
        print(name, sha256(raw).hexdigest())
    print("PASS: verified aggregate bounds, conditional screens and synthetic certificates")
    print("Actual write-off decision: UNKNOWN (90 keys, 85 digests)")


if __name__ == "__main__":
    main()

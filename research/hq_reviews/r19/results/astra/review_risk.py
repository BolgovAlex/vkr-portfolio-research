"""Independent annual-risk audit of the approved R19 projection. Standard library."""
import csv
import hashlib
import io
import json
from decimal import Decimal as D, localcontext
from fractions import Fraction as F
from pathlib import Path

R19 = Path("research/hq_reviews/r19")
OUT = R19 / "results/astra"
M04 = "research/mop_dynamic_policy/annual_replay/"
M2 = "S09_M2/"
BASE = "727361fafa4d591a7cccd5f6d6c50b38ee9994e1"
INDEX = "087cc0b96467efd3980941ad20ef2b473d25e5bd4147e19d4b1cf2ce150d1d84"
LABEL = ("0", "1", "2")
LAW = (F(1, 9), F(4, 9), F(4, 9))
BOOKS = {"H": "historical_standard", "B": "boosted_standard"}
USD = 100000
TAIL = F(1, 20)
METRICS = ("var95_usd", "es95_usd", "mean_loss_usd", "expected_log_nav", "log_growth_bp")
LOGS = METRICS[-2:]


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_table(raw):
    r = csv.DictReader(io.StringIO(raw.decode("utf-8")))
    need(len(r.fieldnames) == len(set(r.fieldnames)), "duplicate column")
    return list(r)


def originals():
    index = (R19 / "sources.csv").read_bytes()
    need(sha(index) == INDEX, "source index")
    subset = [r for r in read_table(index) if r["chat"] == "Astra"]
    files = {M04+"PROTOCOL.md", M04+"result.json", M2+"PROTOCOL.md", M2+"inputs.json", M2+"result.json"}
    need(len(subset) == 5 and files == {r["path"] for r in subset}, "Astra scope")
    goods = {}
    for r in subset:
        raw = Path(r["path"]).read_bytes()
        need(r["revision"] == BASE and sha(raw) == r["sha256"], r["path"])
        if r["path"].endswith(".json"):
            goods[r["path"]] = json.loads(raw, parse_float=D)
    return goods[M04+"result.json"], goods[M2+"inputs.json"], goods[M2+"result.json"]


def consume(losses, probs):
    """Descend from the worst loss. If exactly 5% was spent, go to the next atom for VaR."""
    need(len(losses) == len(probs) and sum(probs) == 1 and min(probs) > 0, "partial mass")
    used = [F(0)]*len(probs)
    left = TAIL
    for j in sorted(range(len(losses)), key=losses.__getitem__, reverse=True):
        used[j] = min(probs[j], left)
        left -= used[j]
        if used[j] < probs[j]:
            q = losses[j]
            break
    need(sum(used) == TAIL, "tail coverage")
    return q, sum(v*p for v, p in zip(losses, used))/TAIL, used


def check_path(data, saved, zero):
    a, s = data["accounting"], data["summary"]
    need(data["status"] == "complete" and data["missing_input"] is None
         and data["last_reconciled_date"] == "2020-12-30"
         and data["sessions"] == s["sessions"] == a["independent_daily_nav_marks"] == 253
         and data["decisions"] == a["independent_signal_batches"] == 12
         and F(a["maximum_nav_error_usd"]) == 0, "incomplete path")
    need(data["ledger_sha256"] != zero["ledger_sha256"], "zero control substitution")
    need(all(data[k] == saved[k] for k in ("accounting", "summary", "ledger_sha256"))
         and data["execution_refusals"] == saved["refusals"], "scenario association")
    nav = F(s["terminal_nav_usd"])
    need(nav > 0 and F(a["terminal_nav_usd"]) == nav == USD*(1+F(a["net_return"]))
         and F(data["terminal_loss_usd"]) == USD-nav, "loss mismatch")
    return USD-nav


def projected(m04, inp, m2):
    calendar = inp["calendar"]
    need(len(calendar) == len(set(calendar)) == 253 and calendar == sorted(calendar)
         and calendar[0] == "2019-12-31" and calendar[-1] == "2020-12-30"
         and m04["calendar"] == dict(origin=calendar[0], terminal=calendar[-1],
                                     transitions=len(calendar)-1, marks=len(calendar)), "horizon")
    need(tuple(m04["books"]) == tuple(m04["market_weights"]) == LABEL, "scenario order")
    for j, k in enumerate(LABEL):
        full = inp["cases"]["full"+k]
        need(F(m04["market_weights"][k]) == F(full["weight"]) == LAW[j]
             and full["days"] == 253 and full["signals"] == 12, "fixed law")
    status = m2["status"]
    need(status["status"] == "UNKNOWN" and status["accepted"] == [] and status["attempts"] == ["identity"]
         and F(status["unknown_mass"]) == 1 and not m2["books"]["M"] and not m2["prefixes"]
         and F(m2["identity"]["weight"]) == 0 and F(inp["cases"]["identity"]["weight"]) == 0
         and m2["risk"]["primary_H_minus_M_USD"] is None, "M acceptance")
    loss = {"M": [None]*3}
    for code, name in BOOKS.items():
        saved = m2["books"][code]
        need(len(saved) == 3 and tuple(F(row["weight"]) for row in saved) == LAW, "missing or renormalized")
        zero = m04["zero_price_replacement"][name]
        loss[code] = [check_path(m04["books"][s][name], saved[j], zero) for j, s in enumerate(LABEL)]
    return loss


def risk(loss):
    need(len(loss) == 3, "missing scenario")
    known = [(x, m) for x, m in zip(loss, LAW) if x is not None]
    mass = sum((p for x, p in known), F(0))
    d = dict(known_mass=mass, unknown_mass=1-mass, status="PASS" if mass == 1 else "UNKNOWN")
    for n in (10, 25):
        low = sum((p for x, p in known if x > n*1000), F(0))
        d[f"p{n}_low"], d[f"p{n}_high"] = low, low+1-mass
    if mass != 1:
        return dict(d, **dict.fromkeys(METRICS)), [None]*3
    q, es, used = consume(loss, LAW)
    # Exact rational product before one natural logarithm for each scale.
    prod = F(1)
    for x, p in known:
        prod *= (USD-x)**int(9*p)
    def log9(v):
        return (D(v.numerator)/D(v.denominator)).ln()/9
    return dict(d, var95_usd=q, es95_usd=es, mean_loss_usd=sum(x*p for x, p in known),
                expected_log_nav=log9(prod), log_growth_bp=10000*log9(prod/USD**9)), used


def difference(a, b):
    # The only incomplete policy in the approved snapshot has no accepted mass.
    need(a["known_mass"] == 1 and b["known_mass"] in (0, 1), "unsupported pair coverage")
    d = {k: b[k] for k in ("known_mass", "unknown_mass", "status")}
    for k in METRICS:
        d[k] = a[k]-b[k] if d["known_mass"] else None
    for p in ("p10_", "p25_"):
        d[p+"low"] = a[p+"low"]-b[p+"high"]
        d[p+"high"] = a[p+"high"]-b[p+"low"]
    return d


def same(got, target, key):
    if target is None:
        need(got in ("", None), key+" unavailable")
    elif isinstance(target, str):
        need(got == target, key)
    elif isinstance(target, D):
        need(abs(D(got)-target) <= D("1e-49"), key+" logs")
    else:
        need(F(got) == target, key+" amount")


def expected(m04, inp, m2):
    loss = projected(m04, inp, m2)
    metrics, detail = {}, {}
    for policy in ("H", "B", "M"):
        values = loss[policy]
        metrics[policy], spent = risk(values)
        for k, p, x, take in zip(LABEL, LAW, values, spent):
            detail[policy, k] = dict(weight=p, nav_usd=USD-x if x is not None else None,
                                     loss_usd=x, tail_mass=take, status=metrics[policy]["status"])
        if policy in BOOKS:
            tail = m04["tails"][BOOKS[policy]]
            need(F(tail["unknown_mass"]) == 0, "M04 unknown mass")
            for var in ("var", "es"):
                same(tail["var_es"]["19/20"][var+"_usd"], metrics[policy][var+"95_usd"], var)
            for n in (10, 25):
                for f, target in (("lower", "low"), ("upper", "high")):
                    same(tail["exceedance"][str(n*1000)][f], metrics[policy][f"p{n}_{target}"], f)
    pairs = ("H-M", "B-M", "B-H")
    for key in pairs:
        metrics[key] = difference(metrics[key[0]], metrics[key[2]])
    for key, d in metrics.items():
        saved = m2["risk"]["pairs" if key in pairs else "standalone"][key]
        if d["status"] == "UNKNOWN":
            need(saved is None, "M2 inactive")
        else:
            for field, attr in (("VaR95_USD", "var95_usd"), ("ES95_USD", "es95_usd"),
                                ("expected_log_NAV", "expected_log_nav"), ("log_growth_bp", "log_growth_bp"),
                                ("P_gt_25000", "p25_low")):
                same(saved[field], d[attr], key+"."+field)
    return detail, metrics, loss


def audit(rows, expected_rows, columns):
    keys = [tuple(row[k] for k in columns) if len(columns) > 1 else row[columns[0]] for row in rows]
    need(len(keys) == len(expected_rows) and set(keys) == set(expected_rows), "coverage")
    if len(columns) == 2:
        for code in ("H", "B", "M"):
            need(tuple(j for p, j in keys if p == code) == LABEL, "scenario sequence")
    for key, row in zip(keys, rows):
        complete = expected_rows[key]["status"] == "PASS"
        count = "1" if len(columns) == 2 else "3"
        need(row["denominator"] == count and row["numerator"] == (count if complete else "0")
             and row["reason"] and row["source"], "support or provenance")
        if len(columns) == 2:
            need(row["expected_origin"] == "2019-12-31" and row["expected_terminal"] == "2020-12-30"
                 and row["expected_marks"] == "253" and row["expected_transitions"] == "252"
                 and row["expected_decisions"] == "12" and row["daily_status"] == "UNKNOWN"
                 and row["daily_rows_observed"] == "0" and row["daily_rows_required"] == "253",
                 "summary versus observed rows")
            for f, target in zip(("marks", "transitions", "decisions", "last_reconciled"),
                                 ("253", "252", "12", "2020-12-30")):
                need(row[f] == (target if complete else ""), "archived counts")
        for field, wanted in expected_rows[key].items():
            same(row[field], wanted, str(key)+" "+field)


def pressure(m04, m2, results, metrics, losses, paths, summary):
    rejected = {}

    def reject(name, fn, *args):
        try:
            fn(*args)
        except ValueError as exc:
            rejected[name] = str(exc)
            return
        raise ValueError("unnoticed substitution "+name)

    def wrong(rows, match, **replacement):
        return [dict(row, **replacement) if match(row) else row for row in rows]

    key = ("policy", "scenario")
    focus = lambda row: row["policy"] == "H" and row["scenario"] == "0"
    positions = [j for j, r in enumerate(paths) if r["policy"] == "B" and r["scenario"] != "0"]
    swap = paths.copy()
    i, j = positions
    swap[i], swap[j] = swap[j], swap[i]
    reject("equal-weight order", audit, swap, results, key)
    reject("missing scenario", audit, paths[:-1], results, key)
    reject("unit mass from remaining rows", consume, losses["H"][1:], LAW[1:])
    renormalized = [dict(r, weight=("0" if r["scenario"] == "0" else "1/2")) if r["policy"] == "H"
                    else r for r in paths]
    need(sum(F(r["weight"]) for r in renormalized if r["policy"] == "H") == 1, "mutation setup")
    reject("renormalized", audit, renormalized, results, key)
    reject("full atom", audit, wrong(paths, focus, tail_mass="1/9"), results, key)
    reject("omit partial atom", audit, wrong(paths, focus, tail_mass="0"), results, key)
    reject("M imputation", audit, wrong(paths, lambda r: r["policy"] == "M", loss_usd="0"), results, key)
    h = BOOKS["H"]
    a = m04["books"]["0"][h]
    z = m04["zero_price_replacement"][h]
    reject("zero replacement", check_path, dict(a, ledger_sha256=z["ledger_sha256"]), m2["books"]["H"][0], z)
    reject("truncated path", check_path, dict(a, sessions=252), m2["books"]["H"][0], z)
    reject("equal-weight path association", check_path, m04["books"]["2"][h], m2["books"]["H"][1], z)
    reject("sign", audit, wrong(summary, lambda r: r["key"] == "B-H",
                               var95_usd=str(-metrics["B-H"]["var95_usd"])), metrics, ("key",))
    diffs = [b-h for b, h in zip(losses["B"], losses["H"])]
    q, _, _ = consume(diffs, LAW)
    need(q != metrics["B-H"]["var95_usd"], "non-separating quantile test")
    reject("quantile of difference", audit, wrong(summary, lambda r: r["key"] == "B-H",
                                                  var95_usd=str(q)), metrics, ("key",))
    reject("bound declared point", audit, wrong(summary, lambda r: r["key"] == "M", p25_high="0"),
           metrics, ("key",))
    reject("ES on unknown mass", audit, wrong(summary, lambda r: r["key"] == "B-M", es95_usd="0"),
           metrics, ("key",))
    return rejected, q


def controls():
    q, es, used = consume([1, 21], [F(19, 20), F(1, 20)])
    need(q == 1 and es == 21 and used == [0, TAIL], "exact CDF boundary")
    a, b, part = consume([-5, 10, 30], [F(93, 100), F(5, 100), F(2, 100)])
    need(a == 10 and b == 18 and part == [0, F(3, 100), F(2, 100)], "split boundary atom")
    missing, no_tail = risk([25000, None, 10000])
    need(missing["p25_low"] == 0 and missing["p25_high"] == F(4, 9)
         and missing["p10_low"] == F(1, 9) and missing["p10_high"] == F(5, 9)
         and all(missing[k] is None for k in METRICS) and no_tail == [None]*3, "strict or unknown")
    return dict(exact_cdf=dict(var=q, es=es, used=used),
                split=dict(var=a, es=b, used=part), missing=missing)


def review():
    m04, inp, m2 = originals()
    detail, metrics, losses = expected(m04, inp, m2)
    boundary = controls()
    raw = {name: (OUT/name).read_bytes() for name in ("paths.csv", "metrics.csv")}
    paths, summary = [read_table(data) for data in raw.values()]
    audit(paths, detail, ("policy", "scenario"))
    audit(summary, metrics, ("key",))
    rejected, q = pressure(m04, m2, detail, metrics, losses, paths, summary)
    return dict(status="PASS", revision=BASE, verified={k: sha(v) for k, v in raw.items()},
                paths={p+"."+s: v for (p, s), v in detail.items()}, metrics=metrics, rejected=rejected,
                var95_of_B_minus_H_for_contrast_only=q, synthetic=boundary)


if __name__ == "__main__":
    with localcontext() as ctx:
        ctx.prec = 84
        print(json.dumps(review(), sort_keys=True, indent=2, default=str))

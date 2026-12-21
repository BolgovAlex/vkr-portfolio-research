"""Независимая сверка Astra R23 по подготовленному входу и производным таблицам"""
import csv
import hashlib
import itertools
import json
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from fractions import Fraction as F
from pathlib import Path

DELAYS = (0, 100, 1000)
SIZES = (100, 500, 2000, 10000)
SYMBOLS = ("AMZN", "INTC", "MSFT")
GROUP = ("side", "shares", "delay_ms", "offset_bp")
EXACT_POS = ("FULL", "PARTIAL")
SCALE = 10_000


def rows(path):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        result = list(reader)
        assert len(reader.fieldnames) == len(set(reader.fieldnames)), path.name
        assert all(None not in row and None not in row.values() for row in result), path.name
        return result


def same(actual, expected, key):
    for field, value in expected.items():
        cell = actual[field]
        assert (F(cell) == value if isinstance(value, F)
                else cell == str(value if value is not None else "")), (key, field)


def midpoint(snapshot):
    return F(snapshot["asks"][0][0]+snapshot["bids"][0][0], 2*SCALE)


def one(order, signal, arrival):
    size = int(order["shares"])
    sign = 1 if order["side"] == "BUY" else -1
    key = order["case_id"]
    result = dict(case_id=key, order_id=order["order_id"], symbol=order["symbol"],
                  delay_ms=int(order["delay_ms"]), side=order["side"], shares=size,
                  offset_bp=int(order["offset_bp"]), signal_ns=int(order["signal_ns"]),
                  arrival_ns=int(order["arrival_ns"]), signal_row=signal["row"], arrival_row=arrival["row"],
                  signal_age_ps=signal["age_ps"], arrival_age_ps=arrival["age_ps"])
    column = "asks" if sign == 1 else "bids"
    if signal["status"] == "OK":
        ratio = F(signal[column][0][0]*(SCALE+sign*result["offset_bp"]), SCALE*100)
        cent_limit = ratio.numerator//ratio.denominator if sign == 1 else -(-ratio.numerator//ratio.denominator)
        assert cent_limit*100 == int(order["limit_1e4"]), (key, "limit")
    else:
        assert order["limit_1e4"] == "", (key, "missing limit")
    if signal["status"] != "OK" or arrival["status"] != "OK":
        return dict(result, status="UNKNOWN", reason="SIGNAL" if signal["status"] != "OK" else "ARRIVAL",
                    visible_shares=None, unfilled_visible=None, gross_usd=None, fee_usd=None, vwap_usd=None,
                    q_lo=0, q_hi=size, l1_lo=0, l1_hi=size, l1_status="UNKNOWN", liquidity=None,
                    usd=None, bp=None, certain10=0, possible10=1)
    levels = arrival[column]
    limit = int(order["limit_1e4"])
    eligible = [(p, v) for p, v in levels if sign*p <= sign*limit]
    locations = list(itertools.accumulate([0]+[v for _, v in eligible]))
    lots = [max(0, min(b, size)-a) for a, b in zip(locations, locations[1:])]
    q = sum(lots)
    gross = F(sum(p*used for (p, _), used in zip(eligible, lots)), SCALE)
    depth = q < size and len(eligible) == len(levels) and levels[-1][0] != limit
    status = "UNKNOWN" if depth else "FULL" if q == size else "PARTIAL" if q else "REJECT"
    first = lots[0] if lots else 0
    q1_status = "FULL" if first == size else "PARTIAL" if first else "REJECT"
    ma = midpoint(arrival)
    l1 = levels[0][1]
    result.update(status=status, reason="DEPTH" if depth else "", visible_shares=q,
                  unfilled_visible=size-q, gross_usd=gross, fee_usd=gross*F(3, SCALE),
                  vwap_usd=gross/q if q else None, mid0=midpoint(signal), q_lo=q,
                  q_hi=size if depth else q, l1_lo=first, l1_hi=first, l1_status=q1_status,
                  liquidity="LE1" if size <= l1 else "LE5" if size <= 5*l1 else "GT5")
    if not q:
        return dict(result, usd=None, bp=None, certain10=0, possible10=0)
    value = ma*q
    usd = sign*(gross-value)
    best = sign*(q*F(levels[0][0], SCALE)-value)
    unit = SCALE/value
    bp = unit*usd
    max_bp = (sign*(SCALE*gross+(size-q)*limit-SCALE*size*ma)/(size*ma)) if depth else bp
    return dict(result, usd=usd, bp=bp, best_usd=best, best_bp=best*unit, ten_usd=value/1000,
                extra_usd=usd-best, extra_bp=(usd-best)*unit, certain10=int(bp > 10),
                possible10=int(max_bp > 10), bp_hi=max_bp)


def qpair(sample, label):
    values = sorted(sample)
    return {f"{label}_p{pct}": values[-(-pct*len(values)//100)-1] if values else None
            for pct in (50, 95)}


def quote(row):
    return row["visible_shares"] is not None


def aggregate(group):
    statuses = Counter(r["status"] for r in group)
    deep = [r for r in group if r["reason"] == "DEPTH"]
    priced = [r for r in group if r["status"] in EXACT_POS]
    n = len(group)
    asked = sum(r["shares"] for r in group)
    missing = sum(not quote(r) for r in group)
    d = dict(n=n, full=statuses["FULL"], partial=statuses["PARTIAL"], reject=statuses["REJECT"],
             unknown=statuses["UNKNOWN"], depth=len(deep), missing=missing, n_quoted=n-missing,
             reject_lo=F(statuses["REJECT"], n), reject_hi=F(statuses["REJECT"]+missing, n),
             l1_reject_lo=F(statuses["REJECT"], n), l1_reject_hi=F(statuses["REJECT"]+missing, n),
             more_visible=sum(r["q_lo"] > r["l1_lo"] for r in group), n_exact_positive=len(priced),
             over10=sum(r["bp"] > 10 for r in priced),
             above10_lo=sum(r["certain10"] for r in group), above10_hi=sum(r["possible10"] for r in group),
             l1_full=sum(r["l1_status"] == "FULL" for r in group),
             l1_partial=sum(r["l1_status"] == "PARTIAL" for r in group),
             exact_gain=sum(r["q_lo"] > r["l1_lo"] for r in priced))
    for target, source in (("fill", "q"), ("l1_fill", "l1")):
        d.update({f"{target}_{suffix}": F(sum(r[f"{source}_{suffix}"] for r in group), asked)
                  for suffix in ("lo", "hi")})
    for metric in ("usd", "bp", "best_usd", "best_bp", "ten_usd", "extra_usd", "extra_bp"):
        d.update(qpair([r[metric] for r in priced], metric))
        d.update(qpair([r[metric] for r in deep], "visible_"+metric))
    return d


def partitions(rows, options):
    for selected in options:
        sels = [r for r in rows if all(str(r[k]) == str(v) for k, v in selected.items())]
        if sels:
            yield selected, sels


def keyed(path, columns, expected):
    actual = {}
    for row in rows(path):
        key = tuple(row[k] for k in columns)
        assert key not in actual, (path.name, key)
        actual[key] = row
    desired = {}
    for selectors, values in expected:
        key = tuple(str(selectors[k]) for k in columns)
        assert key not in desired, (path.name, key)
        desired[key] = values
    assert actual.keys() == desired.keys(), (path.name, len(actual), len(desired))
    for key, row in actual.items():
        same(row, desired[key], (path.name, key))
    return len(actual)


def grid(columns, rows):
    axes = [sorted({r[k] for r in rows}) for k in columns]
    return (dict(zip(columns, choice)) for choice in itertools.product(*axes))


def exact_pairs(trios, earlier, later):
    both = [(t[earlier], t[later]) for t in trios]
    known = [(a, b) for a, b in both if "UNKNOWN" not in (a["status"], b["status"])]
    priced = [(a, b) for a, b in known if a["q_lo"] and b["q_lo"]]
    asked = sum(a["shares"] for a, _ in both)
    delta_q = [b["q_lo"]-a["q_lo"] for a, b in known]
    sums = {}
    for direction, reversed_direction in (("lo", "hi"), ("hi", "lo")):
        vol = sum(b[f"q_{direction}"]-a[f"q_{reversed_direction}"] for a, b in both)
        rejects = sum(int(b[f"q_{reversed_direction}"] == 0)-int(a[f"q_{direction}"] == 0)
                      for a, b in both)
        sums[f"fill_delta_{direction}"] = F(vol, asked) if asked else None
        sums[f"reject_delta_{direction}"] = F(rejects, len(both)) if both else None
    d = dict(n=len(both), n_exact=len(known), n_positive=len(priced), fewer_exact=sum(x < 0 for x in delta_q),
             more_exact=sum(x > 0 for x in delta_q), fill_delta_exact=F(sum(delta_q), sum(a["shares"] for a, _ in known)) if known else None,
             reject_delta_exact=F(sum(int(not b["q_lo"])-int(not a["q_lo"]) for a, b in known), len(known)) if known else None,
             **sums)
    prices = []
    for a, b in priced:
        sign = 1 if a["side"] == "BUY" else -1
        prices.append(sign*SCALE*(b["vwap_usd"]-a["vwap_usd"])/a["mid0"])
    for metric in ("usd", "bp"):
        d.update(qpair([b[metric]-a[metric] for a, b in priced], "delta_"+metric))
    return dict(d, **qpair(prices, "delta_price_bp"), price_worse=sum(x > 0 for x in prices),
                price_better=sum(x < 0 for x in prices), price_unchanged=prices.count(0))


def pair_grid(trios):
    for symbol, size in itertools.product(("ALL",)+SYMBOLS, ("ALL",)+SIZES):
        base = [t for t in trios.values() if symbol in ("ALL", t[0]["symbol"]) and size in ("ALL", t[0]["shares"])]
        common = [t for t in base if all(quote(r) for r in t.values())]
        exact = [t for t in common if all(r["status"] != "UNKNOWN" for r in t.values())]
        positive = [t for t in exact if all(r["q_lo"] for r in t.values())]
        for first, last in itertools.combinations(DELAYS, 2):
            pair = [t for t in base if quote(t[first]) and quote(t[last])]
            for label, sample in (("pair", pair), ("three_quotes", common), ("three_exact", exact), ("three_positive", positive)):
                yield dict(symbol=symbol, shares=size, from_ms=first, to_ms=last, cohort=label), dict(
                    n_orders=len(base), n_pair_quotes=len(pair), n_three_quotes=len(common),
                    n_three_exact=len(exact), n_three_positive=len(positive), **exact_pairs(sample, first, last))


def first_threshold(group, known, maybe):
    definite = min((r["shares"] for r in group if known(r)), default=None)
    possible = min((r["shares"] for r in group if maybe(r)), default=None)
    return "NONE" if possible is None else "FOUND" if definite == possible else "UNKNOWN", definite, possible


def thresholds(group, common_orders):
    if any(r["order_id"] not in common_orders for r in group):
        d = ("UNKNOWN", None, None)
        ten = d
        exact = None
        common = 0
    else:
        d = first_threshold(group, lambda r: r["q_lo"] > r["l1_lo"], lambda r: r["q_hi"] > r["l1_lo"])
        ten = first_threshold(group, lambda r: r["certain10"], lambda r: r["possible10"])
        exact = min((r["shares"] for r in group if r["status"] in EXACT_POS and r["bp"] > 10), default=None)
        common = 1
    return dict(common=common, depth_status=d[0], depth_first_confirmed=d[1], depth_first_possible=d[2],
                ten_status=ten[0], ten_first_confirmed=ten[1], ten_first_possible=ten[2], ten_first_exact=exact)


def mutation(inputdir, results, audit, simulation):
    with tempfile.TemporaryDirectory() as work:
        changed = Path(work)
        for name in ("fills.csv", "summary.csv", "symbol_summary.csv"):
            shutil.copyfile(results/name, changed/name)
        command = [sys.executable, "-I", "-S", "-B", str(audit), str(inputdir), str(changed)]
        original = subprocess.run(command, capture_output=True, check=True, text=True)
        assert json.loads(original.stdout)["status"] == "PASS"
        path = changed/"fills.csv"
        data = rows(path)
        # Сохраняем видимые акции и деньги. Меняем только определенность конечного исхода
        row = next(r for r in data if r["reason"] == "DEPTH")
        key = row["case_id"]
        assert simulation[key]["q_hi"] > simulation[key]["q_lo"] > 0
        row.update(status="PARTIAL", reason="")
        with path.open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, data[0].keys(), lineterminator="\n")
            writer.writeheader()
            writer.writerows(data)
        wrong = subprocess.run(command, capture_output=True, check=False, text=True)
        diagnostic = json.loads(wrong.stdout)
        assert wrong.returncode == 2 and diagnostic["status"] == "STOP" and key in diagnostic["reason"], diagnostic
        return dict(case_id=key, mutation="depth_as_exact_partial", unmodified="PASS", changed="STOP", exit_code=2,
                    diagnostic=diagnostic["reason"])


def main(inputdir, output, audit):
    simulation = {}
    trios = {}
    total_snapshots = 0
    for symbol in SYMBOLS:
        folder = inputdir/symbol
        history = {}
        for line in (folder/"snapshots.jsonl").read_text(encoding="utf-8").splitlines():
            snap = json.loads(line)
            assert snap["bound_ns"] not in history and snap["symbol"] == symbol
            history[snap["bound_ns"]] = snap
        assert set(history) == {s*10**9+d*10**6 for s in range(36000, 55801, 1800) for d in DELAYS}
        total_snapshots += len(history)
        for order in rows(folder/"orders.csv"):
            snap_s = history[int(order["signal_ns"])]
            snap_a = history[int(order["arrival_ns"])]
            sample = one(order, snap_s, snap_a)
            key, order_id = sample["case_id"], sample["order_id"]
            assert key not in simulation and sample["delay_ms"] not in trios.setdefault(order_id, {})
            simulation[key] = sample
            trios[order_id][sample["delay_ms"]] = sample
    assert len(trios) == 864 and len(simulation) == 2592 and total_snapshots == 108
    assert all(tuple(sorted(t)) == DELAYS for t in trios.values())
    entire = list(simulation.values())
    observed = {k for k, t in trios.items() if all(quote(r) for r in t.values())}
    available = [r for r in entire if r["order_id"] in observed]
    dimensions = ("symbol", "signal_ns", "side", "offset_bp", "delay_ms")
    coverage = dict(cases=len(entire), orders=len(trios), snapshots=total_snapshots, all_three_quotes=len(observed))
    for name in ("fills.csv", "cases.csv"):
        table = rows(output/name)
        assert sorted(simulation) == [r["case_id"] for r in table]
        for row in table:
            same(row, {k: simulation[row["case_id"]][k] for k in row}, row["case_id"])
    names = [((), (), "summary.csv", entire), (("symbol",), (), "symbol_summary.csv", entire),
             (("symbol",), ("delay_ms", "liquidity"), "liquidity.csv", [r for r in entire if quote(r)])]
    for prefix, alternative, name, sample in names:
        dims = prefix+(alternative or GROUP)
        coverage[name] = keyed(output/name, dims, ((w, aggregate(g)) for w, g in partitions(sample, grid(dims, sample))))
    common_rows = []
    for dimensions_common in ((), ("symbol",), ("shares",), ("symbol", "shares")):
        selectors = grid(dimensions_common+("delay_ms",), available)
        for s, g in partitions(available, selectors):
            common_rows.append((dict(symbol="ALL", shares="ALL") | s, aggregate(g)))
    coverage["common.csv"] = keyed(output/"common.csv", ("symbol", "shares", "delay_ms"), common_rows)
    coverage["pairs.csv"] = keyed(output/"pairs.csv", ("symbol", "shares", "from_ms", "to_ms", "cohort"), pair_grid(trios))
    coverage["thresholds.csv"] = keyed(output/"thresholds.csv", dimensions,
        ((w, thresholds(g, observed)) for w, g in partitions(entire, grid(dimensions, entire))))
    manifest = json.loads((output/"manifest.json").read_text(encoding="utf-8"))
    for name, sha in manifest["sha256"].items():
        path = output/name
        if path.is_file():
            assert hashlib.sha256(path.read_bytes()).hexdigest() == sha, name
    print(json.dumps({"status": "PASS", "coverage": coverage,
                      "counts": dict(Counter(r["status"] for r in entire)),
                      "independent_mutation": mutation(inputdir, output, audit, simulation)},
                     sort_keys=True, indent=2))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))

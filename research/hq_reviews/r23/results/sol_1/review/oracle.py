import csv
from collections import Counter, defaultdict
from fractions import Fraction as F
from hashlib import sha256
from itertools import accumulate, combinations, product
import json
from pathlib import Path
import sys

KEYS = ("case_id", "status", "visible_shares", "unfilled_visible", "gross_usd", "fee_usd", "vwap_usd", "reason")
SYMBOLS = ("AMZN", "INTC", "MSFT")
DELAYS = (0, 100, 1000)
RATIOS = ("LE_1", "GT_1_LE_2", "GT_2_LE_5", "GT_5", "UNAVAILABLE")
FEE = F(3, 10_000)


def records(path):
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        result = list(reader)
        assert all(None not in row and None not in row.values() for row in result)
        return tuple(reader.fieldnames), result


def frozen(limit_px, delta, d):
    cent = F(limit_px * (10000 + d * delta), 1_000_000)
    n = cent.__floor__() if d == 1 else cent.__ceil__()
    return 100 * n


def outcome(order, signal, arrival):
    q = int(order["shares"])
    d = 1 if order["side"] == "BUY" else -1
    side = "asks" if d == 1 else "bids"
    if signal is None or signal["status"] != "OK":
        return ("UNKNOWN", None, None, None, None, None, "SIGNAL"), [], None, False
    limit = frozen(signal[side][0][0], int(order["offset_bp"]), d)
    assert int(order["limit_1e4"]) == limit, order["case_id"]
    if arrival is None or arrival["status"] != "OK":
        return ("UNKNOWN", None, None, None, None, None, "ARRIVAL"), [], None, False
    book = arrival[side]
    eligible = [(p, v) for p, v in book if d * p <= d * limit]
    end = [min(total, q) for total in accumulate(v for _, v in eligible)]
    allocations = [after - before for before, after in zip([0, *end], end)]
    filled = sum(allocations)
    gross = sum((F(p * n, 10000) for (p, _), n in zip(eligible, allocations)), F(0))
    reason = ""
    if filled == q:
        status = "FULL"
    elif filled == 0:
        status = "REJECT"
    elif len(eligible) < len(book) or book[-1][0] == limit:
        status = "PARTIAL"
    else:
        status, reason = "UNKNOWN", "DEPTH"
    trace = [(rank, p, v, n, q - end[rank - 1], "TAKE")
             for rank, ((p, v), n) in enumerate(zip(eligible, allocations), 1) if n]
    if filled < q and len(eligible) < len(book):
        p, v = book[len(eligible)]
        trace.append((len(eligible) + 1, p, v, 0, q - filled, "LIMIT"))
    return (status, filled, q - filled, gross, gross * FEE, gross / filled if filled else None, reason), trace, book[0], bool(eligible)


def normalized(row):
    return (row["status"], *(F(row[key]) if row[key] else None for key in KEYS[2:7]), row["reason"])


def bucket(q, best):
    if best is None:
        return "UNAVAILABLE"
    boundaries = (1, 2, 5)
    return RATIOS[sum(F(q, best[1]) > boundary for boundary in boundaries)]


def aggregate(cases):
    requested = sum(x["q"] for x in cases)
    lower = sum(x["fill"][1] or 0 for x in cases)
    upper = sum(x["q"] if x["fill"][0] == "UNKNOWN" else x["fill"][1] for x in cases)
    statuses = Counter(x["fill"][0] for x in cases)
    reasons = Counter(x["fill"][-1] for x in cases)
    positive = [x for x in cases if x["fill"][1]]
    return {"cases": len(cases), "full": statuses["FULL"], "partial": statuses["PARTIAL"], "reject": statuses["REJECT"],
            "unknown_depth": reasons["DEPTH"], "unknown_signal": reasons["SIGNAL"], "unknown_arrival": reasons["ARRIVAL"],
            "more_than_one_level": sum(x["takes"] > 1 for x in cases), "positive_visible_cases": len(positive),
            "requested_shares": requested, "visible_shares_lower": lower, "filled_shares_upper": upper,
            "fill_fraction_lower": F(lower, requested) if requested else None,
            "fill_fraction_upper": F(upper, requested) if requested else None,
            "mean_depth_cost_visible_usd": (sum((x["d"] * (x["fill"][3] - F(x["best"][0] * x["fill"][1], 10000))
                                             for x in positive), F(0)) / len(positive) if positive else None)}


def compare_fills(got, expected):
    assert got.keys() == expected.keys()
    for cid in expected:
        assert got[cid] == expected[cid], (cid, got[cid], expected[cid])


def check(input_root, result, manifest_path):
    pins = json.loads(manifest_path.read_bytes())["prepared"]
    cases, private = {}, {}
    same_snapshot = defaultdict(list)
    by_order = defaultdict(dict)
    for symbol in SYMBOLS:
        folder = input_root / symbol
        for name, digest in pins[symbol]["files"].items():
            assert sha256((folder / name).read_bytes()).hexdigest() == digest, (symbol, name)
        _, orders = records(folder / "orders.csv")
        snapshots = [json.loads(row) for row in (folder / "snapshots.jsonl").read_text(encoding="utf-8").splitlines()]
        by_bound = {row["bound_ns"]: row for row in snapshots}
        assert len(by_bound) == len(snapshots) == 36 and all(row["status"] == "OK" for row in snapshots)
        expected = {f"{symbol}-{second}-{side}-{q}-{offset}-{delay}"
                    for second, side, q, offset, delay in product(range(36000, 55801, 1800), ("BUY", "SELL"),
                                                                  (100, 500, 2000, 10000), (0, 10, 100), DELAYS)}
        assert {o["case_id"] for o in orders} == expected and len(orders) == 864
        for order in orders:
            cid = order["case_id"]
            q, delay, d = int(order["shares"]), int(order["delay_ms"]), 1 if order["side"] == "BUY" else -1
            signal, arrival = by_bound[int(order["signal_ns"])], by_bound[int(order["arrival_ns"])]
            answer, trace, best, fits = outcome(order, signal, arrival)
            info = dict(cid=cid, symbol=symbol, q=q, delay=delay, d=d, fill=answer, best=best, fits=fits,
                        takes=sum(r[-1] == "TAKE" for r in trace))
            cases[cid], private[cid] = info, trace
            by_order[order["order_id"]][delay] = info
            if answer[1]:
                same_snapshot[symbol, order["side"], arrival["row"], int(order["limit_1e4"])].append(info)
    fieldnames, actual = records(result / "fills.csv")
    assert fieldnames == KEYS
    got = {row["case_id"]: normalized(row) for row in actual}
    assert [row["case_id"] for row in actual] == sorted(got) and len(actual) == 2592 and len(by_order) == 864
    wanted = {cid: case["fill"] for cid, case in cases.items()}
    compare_fills(got, wanted)
    report = json.loads((result / "report.json").read_bytes())
    for name, digest in report["public_sha256"].items():
        assert sha256((result / name).read_bytes()).hexdigest() == digest
    examined, groups = Counter(), Counter()
    for (symbol, side, _, _), group in same_snapshot.items():
        ordered = sorted(group, key=lambda x: (x["q"], x["cid"]))
        if len(ordered) > 1:
            groups[symbol] += 1
        for a, b in combinations(ordered, 2):
            signed = a["d"] * (b["fill"][5] - a["fill"][5])
            assert signed >= 0 and (a["q"] != b["q"] or not signed), (a["cid"], b["cid"])
            examined[symbol, side] += 1
    for symbol in SYMBOLS:
        report_audit = report["coverage"][symbol]["monotonicity"]
        sides = {side: examined[symbol, side] for side in ("BUY", "SELL")}
        assert report_audit == dict(groups_checked=groups[symbol], pairs_checked=sum(sides.values()),
                                    pairs_by_side=sides, violations=[])
    fields, levels = records(result / "levels.csv")
    assert fields == ("case_id", "level", "price_1e4", "available_shares", "taken_shares", "remaining_shares", "action")
    classified = defaultdict(list)
    for row in levels:
        classified[row["case_id"]].append((*[int(row[key]) for key in fields[1:-1]], row["action"]))
    assert all(classified[cid] == rows for cid, rows in private.items()) and classified.keys() == private.keys()
    private_pin = report["private"]["levels.csv"]
    assert private_pin["rows"] == len(levels) and sha256((result / "levels.csv").read_bytes()).hexdigest() == private_pin["sha256"]
    _, summary = records(result / "depth_summary.csv")
    expected_groups = {("TOTAL", "ALL"), *(("SYMBOL", s) for s in SYMBOLS), *(("DELAY_MS", str(d)) for d in DELAYS),
                       *((axis, b) for axis in ("Q_OVER_BEST", "Q_OVER_BEST_INSIDE_LIMIT") for b in RATIOS)}
    assert {(row["axis"], row["group"]) for row in summary} == expected_groups and len(summary) == len(expected_groups)
    for row in summary:
        axis, group = row["axis"], row["group"]
        selected = []
        for x in cases.values():
            if axis == "TOTAL" or axis == "SYMBOL" and x["symbol"] == group or axis == "DELAY_MS" and str(x["delay"]) == group:
                selected.append(x)
            elif axis.startswith("Q_OVER_BEST") and bucket(x["q"], x["best"]) == group:
                if axis == "Q_OVER_BEST" or x["fits"]:
                    selected.append(x)
        reference = aggregate(selected)
        assert all((F(row[k]) if row[k] else None) == v for k, v in reference.items()), (axis, group)
    _, transitions = records(result / "delay_transitions.csv")
    assert [int(r["delay_ms"]) for r in transitions] == [100, 1000]
    for row in transitions:
        delay = int(row["delay_ms"])
        pairs = [(value[0]["fill"], value[delay]["fill"]) for value in by_order.values()]
        reference = dict(paired_orders=len(pairs), baseline_visible_positive=sum(bool(a[1]) for a, b in pairs),
                         positive_to_reject=sum(bool(a[1]) and b[0]=="REJECT" for a, b in pairs),
                         baseline_reject=sum(a[0]=="REJECT" for a,b in pairs),
                         reject_to_visible_positive=sum(a[0]=="REJECT" and bool(b[1]) for a,b in pairs),
                         both_exact=sum(a[0]!="UNKNOWN" and b[0]!="UNKNOWN" for a,b in pairs))
        assert all(F(row[k]) == v for k,v in reference.items()), delay
    totals = aggregate(list(cases.values()))
    exact = {k: str(v) if isinstance(v, F) else v for k, v in totals.items()}
    for key, value in exact.items():
        assert report["totals"][key] == value, key
    assert (report["status"], report["signals"], report["orders"], report["cases"]) == ("PASS", 36, 864, 2592)
    print("PASS 6 input SHA-256, 108 available snapshots, 2592/2592 full-key fills, 17 aggregate rows, 2 paired delays")
    print("PASS", len(levels), "private trace rows and SHA-256", private_pin["sha256"])
    print("PASS", sum(examined.values()), "exact VWAP pairs", sum(groups.values()), "groups")
    print(json.dumps(exact, ensure_ascii=False, sort_keys=True))
    unknown = next(cid for cid in sorted(cases) if cases[cid]["fill"][-1] == "DEPTH")
    same_money = ("PARTIAL", *got[unknown][1:-1], "")
    assert same_money[1:6] == got[unknown][1:6]
    try:
        compare_fills(got | {unknown: same_money}, wanted)
    except AssertionError as error:
        assert error.args[0][0] == unknown
    else:
        raise AssertionError("semantic mutation passed verification")
    print("PASS semantic mutation at", unknown, "DEPTH UNKNOWN to PARTIAL rejected with all amounts unchanged")


if __name__ == "__main__":
    check(*map(Path, sys.argv[1:]))

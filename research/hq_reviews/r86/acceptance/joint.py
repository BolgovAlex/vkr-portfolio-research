"""Общий контроль масок, фаз и событий R86. Только производные данные."""

import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
ROUND = HERE.parent
HQ = ROUND.parent
KEY = "year signal date security_id".split()
METHODS = ("PREV", "MEAN5", "MED5", "PEERS")


def require(test, detail):
    if not test:
        raise ValueError(detail)


def read(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def result(role, name):
    return read(ROUND / "results" / role / "output" / (name + ".csv"))


def write(folder, name, rows):
    with (folder / (name + ".csv")).open("x", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]), lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def index(rows, keys=KEY):
    out = {tuple(r[k] for k in keys): r for r in rows}
    require(len(rows) == len(out), ("duplicate", keys))
    return out


def fld(x):
    return "" if x is None else f"{float(x):.6f}"


def check_near(txt, value, key):
    require((txt == "" if value is None else abs(F(txt) - value) <= F(1, 2000000)), (key, txt, value))


def fractions(values):
    return sum(values, F(0)) / len(values)


def model_inputs():
    marks = read(HQ / "r82/shared/marks.csv")
    tape = read(HQ / "r80/panel/closes_2019.csv") + read(HQ / "r80/panel/closes_2021.csv")
    raw = index(tape)
    for r in marks:
        r["date"] = r["signal"]
    both = index(
        [dict(r, phase="MARK") for r in marks] + [dict(r, phase="CLOSE") for r in tape], KEY + ["phase"]
    )
    byday = {(k[0], k[2], k[3], k[4]): r["cents"] for k, r in both.items()}
    require(len(both) == len(byday) == 18941, "dates")
    data = index(read(ROUND / "baseline/masked.csv"))
    require(data.keys() == raw.keys(), "daily keys")
    return raw, both, byday, data


def phase_gate(both, byday):
    layer = index(result("sol_2", "prices"), KEY + ["phase"])
    gaps = index(result("sol_4", "gaps"), KEY + ["phase"])
    q = index(read(ROUND / "shared/recovery.csv"), KEY + ["kind"])
    require(
        both.keys() == layer.keys()
        and set(gaps)
        == {k for k, r in both.items() if not r["cents"]}
        == {k for k in q if k[-1] in ("MARK", "CLOSE")},
        "price key sets",
    )
    for k, r in both.items():
        z = layer[k]
        other = "CLOSE" if k[-1] == "MARK" else "MARK"
        require(z["original_cents"] == r["cents"], k)
        add = q.get(k, {}).get("conditional_cents", "")
        expected = (r["cents"] or add) if k[-1] == "CLOSE" else ""
        require(
            z["valuation_cents"] == expected
            and z["recovery"] == ("ORIGINAL" if r["cents"] else "CASH_ONLY" if add else "UNKNOWN"),
            k,
        )
        if k not in gaps:
            continue
        row = gaps[k]
        second = byday.get((k[0], k[2], k[3], other), "")
        candidate = q[k]["candidate_cents"]
        category = (
            "NO_OTHER"
            if not second
            else "OTHER_ONLY"
            if not candidate
            else "EXACT"
            if second == candidate
            else "CONFLICT"
        )
        require(
            (row["other_phase_cents"], row["candidate_cents"], row["comparison"])
            == (second, candidate, category),
            k,
        )
        require(z["signal_available"] == z["execution_available"] == "0", k)
    pairs = [p for (y, d, c, t), p in byday.items() if t == "MARK" and p and byday.get((y, d, c, "CLOSE"))]
    require(
        len(pairs) == 729
        and all(
            p == byday[(y, d, c, "CLOSE")]
            for (y, d, c, t), p in byday.items()
            if t == "MARK" and p and byday.get((y, d, c, "CLOSE"))
        ),
        "same date",
    )
    return q, gaps


def claims(q):
    disputed = index(result("sol_3", "events"), KEY + ["kind"])
    masks = index(result("sol_3", "masked"), KEY + ["kind"])
    events = index(read(HQ / "r82/shared/events.csv"), KEY + ["kind"])
    require(
        len(masks) == 246
        and len(disputed) == 40
        and (set(masks) | set(disputed)) == set(events)
        and set(disputed) == {k for k in q if k[-1] not in ("MARK", "CLOSE")},
        "events",
    )
    last = {}
    splits = {}
    for k, r in sorted(events.items(), key=lambda x: (x[0][0], x[0][2], x[0][3])):
        code = k[0], k[3]
        z = disputed.get(k) or masks[k]
        prev = last.get(code) if k[-1] == "dividends" else None
        if prev is None:
            require(z["prior_date"] == z["prior_rate_usd"] == "", k)
        else:
            require(
                prev["date"] == z["prior_date"] < k[2] and F(prev["cash_usd"]) == F(z["prior_rate_usd"]), k
            )
        eligible = prev and splits.get(code, "") < prev["date"]
        if eligible:
            require(F(z["proxy_rate_usd"]) == F(prev["cash_usd"]), k)
        else:
            require(z["proxy_rate_usd"] == z["proxy_lag_days"] == "", k)
        if k in disputed:
            require(z["source_status"] == q[k]["source_status"] and z["rate_usd"] == q[k]["rate_usd"], k)
            if k[-1] == "splits":
                splits[code] = k[2]
        else:
            require(r["status"] == "CONDITIONAL" and F(z["rate_usd"]) == F(r["cash_usd"]), k)
            last[code] = r
    return disputed


def compare(raw, data):
    tables = {"PEERS": index(result("astra", "estimates")), "MED5": index(result("sol_1", "estimates"))}
    require(all(set(z) == set(data) for z in tables.values()), "estimator keys")
    ratios = defaultdict(dict)
    histories = defaultdict(list)
    for y, s, d, c in sorted(data):
        k = y, s, d, c
        r = data[k]
        require((r["close_cents"], r["event_rows"]) == (raw[k]["cents"], raw[k]["event_rows"]), k)
        if raw[k]["ordinal"] and r["prev_cents"] and r["close_cents"]:
            ratios[k[:3]][c] = F(int(r["close_cents"]), int(r["prev_cents"]))
    allvals = {}
    for k, r in sorted(data.items()):
        y, s, d, c = k
        history = histories[y, s, c]
        prev = int(r["prev_cents"]) if r["prev_cents"] else None
        history.append(prev)
        values = history[-5:]
        good = len(values) == 5 and None not in values
        require(r["sum5_cents"] == (str(sum(values)) if good else ""), k)
        peers = [v for j, v in ratios[k[:3]].items() if j != c]
        methods = (
            prev,
            F(sum(values), 5) if good else None,
            median(values) if good else None,
            prev * median(peers) if prev and len(peers) >= 8 else None,
        )
        for label, num in zip(METHODS, methods, strict=True):
            if label in tables:
                row = tables[label][k]
                require(row["method"] == label and (row["reason"] == "OK") == (num is not None), k)
                check_near(row["estimate_cents"], num, (label, k))
        allvals[k] = methods
    return allvals


def envelopes(raw, allvals):
    expected = index(result("sol_1", "account_bounds"), KEY[:3] + ["method"])
    active = defaultdict(list)
    for k, r in raw.items():
        if r["ordinal"]:
            active[k[:3]].append(k)
    n = 0
    for d, keys in active.items():
        require(len(keys) == 16, d)
        if not all(raw[k]["cents"] and allvals[k][1] for k in keys):
            continue
        n += 1
        for i, m in enumerate(METHODS[:3]):
            delta = [10000 * (F(allvals[k][i]) / int(raw[k]["cents"]) - 1) for k in keys]
            high, low = [
                sum(sorted([sign * t for t in delta if sign * t > 0], reverse=True)[:8], F(0)) / 10
                for sign in (1, -1)
            ]
            r = expected.pop(d + (m,))
            for col, num in zip(
                ("upward_bp", "downward_bp", "absolute_bound_bp"), (high, low, max(high, low)), strict=True
            ):
                require(0 <= F(r[col]) - num < F(1, 1000000), (d, m, col))
    require(n == 340 and not expected, "daily bounds")


def scores(data, allvals):
    groups = defaultdict(list)
    for k, values in allvals.items():
        r = data[k]
        if not r["close_cents"]:
            continue
        for sample, ids in [("FOUR", (0, 1, 2, 3)), ("PAIR", (0, 3))]:
            if any(values[i] is None for i in ids):
                continue
            for y in (k[0], "BOTH"):
                for event in ("ALL", "EVENT" if int(r["event_rows"]) else "NO_EVENT"):
                    for i in ids:
                        delta = abs(10000 * (F(values[i]) / int(r["close_cents"]) - 1))
                        groups[y, sample, event, METHODS[i]].append((k[2], delta))
    for (y, sample, event, label), rows in sorted(groups.items()):
        errors = sorted(z for d, z in rows)
        dates = defaultdict(list)
        for d, z in rows:
            dates[d].append(z)
        n = len(rows)
        yield dict(
            year=y,
            sample=sample,
            group=event,
            method=label,
            n=n,
            dates=len(dates),
            mae_bp=fld(fractions(errors)),
            p95_bp=fld(errors[(95 * n - 1) // 100]),
            above_100=sum(t > 100 for t in errors),
            equal_dates_mae_bp=fld(fractions([fractions(v) for v in dates.values()])),
        )


def run(folder):
    raw, both, byday, data = model_inputs()
    q, gaps = phase_gate(both, byday)
    events = claims(q)
    estimated = compare(raw, data)
    envelopes(raw, estimated)
    focus = []
    issued = index(result("sol_4", "independent_queue"))
    for k, r in sorted(data.items()):
        if r["focus"] != "1":
            continue
        rec = q[k + ("CLOSE",)]
        g = gaps[k + ("CLOSE",)]
        e = events[k + ("dividends",)]
        w = issued.pop(k)
        require(w["candidate_cents"] == rec["candidate_cents"] and e["focus"] == rec["focus"] == "1", k)
        focus.append(
            dict(zip(KEY, k, strict=True))
            | dict(
                candidate_cents=rec["candidate_cents"],
                conditional_cents=rec["conditional_cents"],
                other_phase_cents=g["other_phase_cents"],
                price_status=rec["result"],
                event_status=e["source_status"],
                rate_usd=e["rate_usd"],
                prior_rate_usd=e["prior_rate_usd"],
            )
            | {name.lower() + "_cents": fld(v) for name, v in zip(METHODS, estimated[k], strict=True)}
        )
    require(len(focus) == 20 and not issued, "focus")
    folder.mkdir()
    write(folder, "priority", focus)
    write(folder, "common", list(scores(data, estimated)))
    print(
        "R86",
        len(estimated),
        len(both),
        len(gaps),
        len(events),
        len(focus),
        Counter(r["price_status"] for r in focus),
    )


if __name__ == "__main__":
    run(Path(sys.argv[1]))

"""Сверка R87 только по выпущенным проекциям. Точные дроби до печати"""

import csv
import sys
from collections import Counter, defaultdict
from fractions import Fraction as F
from itertools import product
from pathlib import Path

R = Path(__file__).resolve().parents[1]
OUT = Path(sys.argv[1])
KEY = ["year", "signal", "date", "security_id"]
BASE = ["PREV", "MEAN5", "MED5", "PEERS"]


def read(f):
    with f.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def index(rows, columns=KEY):
    d = {tuple(r[c] for c in columns): r for r in rows}
    assert len(rows) == len(d)
    return d


def save(name, fields, records):
    with (OUT / name).open("x", encoding="utf-8", newline="") as f:
        writer = csv.writer(f, lineterminator="\n")
        writer.writerow(fields)
        writer.writerows(records)


def part(role, name):
    return read(R / "results" / role / "output" / (name + ".csv"))


def fmt(v):
    return f"{v:.9f}"


def order(r):
    return r["time"].lstrip("_"), tuple(map(int, r["sequence"].lstrip("_").split("."))), int(r["line"])


def crosscheck_cta(priority, links):
    keys = index(read(R / "keys.csv"))
    match = index(part("sol_4", "match"))
    dates = {d: r for (d,), r in index(read(R / "shared/receipts.csv"), ["date"]).items()}
    assert len(dates) == 19 and len(keys) == 307 and match.keys() == keys.keys() == links.keys()
    assert set(priority) == {k for k, r in keys.items() if r["focus"] == "1"}
    messages = read(R / "shared/cta.csv")
    assert len(messages) == 760
    latest = {}
    for r in messages:
        assert r["kind"] in {"cons", "part"} and r["schema"] == "pillar" and r["suffix"] == ""
        k = r["date"], r["symbol"], r["kind"]
        if k not in latest or order(r) > order(latest[k]):
            latest[k] = r
    retained = Counter(r["date"] for r in messages)
    assert all(int(r["retained"]) == retained[d] for d, r in dates.items())
    pairs = {}
    for k, row in keys.items():
        _, _, day, _ = k
        m = match[k]
        symbol = links[k]["symbol"]
        assert symbol == m["symbol"] and links[k]["status"] == "SIGNAL_ONLY"
        if dates[day]["status"] == "HEADER_OR_SCHEMA":
            assert not retained[day] and m["comparison"] == "STOP" and not m["comparison_usd"]
            continue
        assert dates[day]["status"] == "PASS"
        c, t = (latest.get((day, symbol, kind)) for kind in ("cons", "part"))
        if c is None or t is None:
            assert not c and not t and m["comparison"] == "UNKNOWN" and not m["comparison_usd"]
            continue
        assert c["primary"] in ("N", "NYSE") and t["venue"] in ("N", "NYSE")
        assert not c["prior"] and not t["prior"] and int(c["volume"]) >= int(t["volume"]) > 0
        assert (c["line"], t["line"]) == (m["con_line"], m["part_line"])
        assert (c["row_sha256"], t["row_sha256"]) == (m["con_row_sha256"], m["part_row_sha256"])
        target = priority[k]["candidate_cents"] if k in priority else row["control_cents"]
        assert (
            m["comparison"] == "EXACT"
            and F(c["last"]) == F(t["last"]) == F(m["comparison_usd"]) == F(target) / 100 > 0
        )
        pairs[k] = F(c["last"]) * 100
    tally = Counter((k in priority, m["comparison"]) for k, m in match.items())
    assert len(pairs) == 95 and len(pairs.keys() & priority.keys()) == 7
    save(
        "coverage.csv",
        ["group", "status", "n"],
        [
            ("PRIORITY" if focus else "CONTROL", status, tally[focus, status])
            for focus in [True, False]
            for status in ("EXACT", "STOP", "UNKNOWN")
        ],
    )
    return pairs


def closest(prices, x):
    distance = {m: abs(v - x) for m, v in prices.items() if m in BASE}
    best = min(distance.values())
    return "|".join(sorted(m for m, v in distance.items() if v == best))


def boundaries(prices, priority):
    regions = defaultdict(list)
    for r in part("astra", "regions"):
        regions[tuple(r[c] for c in KEY)].append(r)
    assert regions.keys() == prices.keys()
    for k, methods in prices.items():
        left = 1
        for r in regions[k]:
            assert left == int(r["first_cent"])
            right = int(r["last_cent"]) if r["last_cent"] else None
            # Разности квадратов расстояний линейны. Для бесконечного хвоста проверяем еще точку за всеми оценками
            end = right if right is not None else max(left + 1, int(max(methods.values())) + 1)
            assert end >= left and closest(methods, left) == r["winners"] == closest(methods, end)
            left = None if right is None else right + 1
        assert left is None
    thresholds = index(part("sol_2", "thresholds"), KEY + ["method"])
    assert set(thresholds) == {
        k + (m,) for k, v in prices.items() if not priority[k]["rate_usd"] for m in v
    }
    for (*key, m), r in thresholds.items():
        d = prices[tuple(key)]
        assert F(r["price_cents"]) == d[m] and F(r["break_even_usd"]) == max(0, d["PREV"] - d[m]) / 100
    by_day = defaultdict(list)
    for k, v in prices.items():
        by_day[k[:3]].append(v)
    bounds = index(part("sol_1", "bounds"), KEY[:3])
    assert len(by_day) == 19 and bounds.keys() == by_day.keys()
    for day, stocks in by_day.items():
        assert 1 <= len(stocks) <= 2
        for exclude, suffix in [(set(), ""), ({"CANDIDATE"}, "_without_candidate")]:
            common = set.intersection(*(set(d) for d in stocks)) - exclude
            joint = max(
                sum(1000 * max(0, d[a] - d[b]) / d["PREV"] for d in stocks)
                for a, b in product(common, repeat=2)
            )
            separate = 0
            for d in stocks:
                values = [v for m, v in d.items() if m not in exclude]
                separate += 1000 * (max(values) - min(values)) / d["PREV"]
            assert F(bounds[day]["common" + suffix + "_bp_exact"]) == joint
            assert F(bounds[day]["independent" + suffix + "_bp_exact"]) == separate
    return regions


def main():
    priority = index(read(R.parent / "r86/acceptance/output/priority.csv"))
    links = index(read(R / "shared/links.csv"))
    pairs = crosscheck_cta(priority, links)
    prices = {
        k: {m: F(r[m.lower() + "_cents"]) for m in BASE + ["CANDIDATE"] if r[m.lower() + "_cents"]}
        for k, r in priority.items()
    }
    regions = boundaries(prices, priority)
    components = index(part("sol_3", "components"))
    positions = index(part("sol_2", "positions"))
    events = index(read(R / "shared/events.csv"))
    assert len(priority) == 20 and priority.keys() == components.keys() == events.keys() == positions.keys()
    detail = []
    score = []
    for k, r in sorted(priority.items()):
        row, ev, cash = components[k], events[k], positions[k]
        assert (
            ev["symbol"] == row["symbol"] == links[k]["symbol"]
            and ev["terms_n"] == "0"
            and not ev["primary_amount"]
        )
        provider, reference, ratio = map(
            F, (ev["provider_amount"], ev["independent_amount"], links[k]["scale"])
        )
        scaled = provider * ratio
        assert (
            abs(F(row["provider_scaled_usd"]) - scaled) <= F(1, 2 * 10**12)
            and F(row["reference_usd"]) == reference
        )
        tol = max(F("0.00051"), reference / 2000)
        for v, label in [(provider, "unscaled_check"), (scaled, "scale_check")]:
            assert row[label] == ("MATCH" if abs(v - reference) <= tol else "CONFLICT")
        d = prices[k]
        delta = d["CANDIDATE"] - d["PREV"]
        assert F(cash["opening_usd"]) == d["PREV"]
        if r["conditional_cents"]:
            assert cash["status"] == "OK" and d["CANDIDATE"] == F(r["conditional_cents"])
            assert F(cash["right_usd"]) == 100 * F(r["rate_usd"]) and F(cash["change_usd"]) == delta + F(
                cash["right_usd"]
            )
        else:
            assert cash["status"] == "UNKNOWN" and all(
                cash[field] == "" for field in ("stock_usd", "right_usd", "total_usd", "change_usd")
            )
        x = pairs.get(k)
        winners = ""
        if x is not None:
            assert x.denominator == 1
            winners = closest(d, x)
            assert [
                r["winners"]
                for r in regions[k]
                if int(r["first_cent"]) <= x and (not r["last_cent"] or x <= int(r["last_cent"]))
            ] == [winners]
            for m in BASE:
                if m in d:
                    score.append(
                        [
                            *k,
                            m,
                            fmt(abs(x - d[m]) * 10000 / x),
                            int(m in winners.split("|")),
                            int(len(d) == 5),
                        ]
                    )
        lo, hi = delta + 100 * reference, delta + 100 * scaled
        detail.append(
            [
                *k,
                ev["symbol"],
                d["CANDIDATE"],
                x if x is not None else "",
                winners,
                row["scale_check"],
                row["unscaled_check"],
                fmt(reference),
                fmt(scaled),
                fmt(delta),
                fmt(lo),
                fmt(hi),
                int(lo * hi < 0),
                cash["status"],
                row["payment_scope"],
            ]
        )
    save("estimates.csv", KEY + ["method", "absolute_bp", "nearest", "four_methods"], score)
    save(
        "joint.csv",
        KEY
        + [
            "symbol",
            "candidate_cents",
            "cta_cents",
            "closest",
            "scale_check",
            "unscaled_check",
            "secondary_usd",
            "scaled_usd",
            "stock_change_usd",
            "change_secondary_usd",
            "change_scaled_usd",
            "opposite_signs",
            "r86_position",
            "payment_scope",
        ],
        detail,
    )
    print("R87 307 keys, 95 pairs, 20 positions, 19 daily bounds")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Используйте обычный режим проверки")
    OUT.mkdir()
    main()

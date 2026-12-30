"""Совместная проверка численностей и датированных примеров."""

import csv
import gzip
import json
from collections import Counter
from fractions import Fraction
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import panel as p

SHARED = p.P / "shared"
H = (12, 36, 60)


def check(test, key):
    if not test:
        raise ValueError(f"STOP {key}")


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as src:
        for i, row in enumerate(csv.DictReader(src), 2):
            check(None not in row and None not in row.values(), (path.name, i))
            yield row


def table(role, filename, size, *names):
    result = {}
    for row in read(p.P / "results" / role / "output" / (filename + ".csv")):
        key = tuple(int(row[n]) for n in names)
        check(key not in result, (filename, key))
        result[key] = row
    check(len(result) == size, filename)
    return result


def match(row, **vals):
    for k, v in vals.items():
        check(row[k] == ("" if v is None else str(v)), (k, row[k], v))


def opt(x):
    return None if x == "" else int(x)


def write(dest, rows):
    with dest.open("x", encoding="utf-8", newline="") as out:
        wr = csv.DictWriter(out, fieldnames=rows[0], lineterminator="\n")
        wr.writeheader()
        wr.writerows(rows)


def ranges(f, k, n, c, j):
    if c is None or k is None or n is None:
        return (None, None)
    check(j is not None, "неполная пара")
    lo, hi = c
    min_pair = p.quotes.bounds(f, k, n, lo, j[0])[0]
    max_pair = p.quotes.bounds(f, k, n, hi, j[1])[1]
    check(
        (min_pair, max_pair) == (max(0, lo - n), min(hi, f - n)), "совместимость концов"
    )
    return min_pair, max_pair


def history(dest):
    raw = list(read(SHARED / "series.csv"))
    check(len(raw) == 600, "размер панели")
    fs = [opt(x["f"]) for x in raw]
    ks = [opt(x["k"]) for x in raw[:-1]]
    sizes = table("sol_1", "spans", 1800, "t", "h")
    support = table("sol_4", "support", 600, "t")
    training = table("sol_1", "training", 600, "u")
    seq = {h: p.spans(fs, ks, h) for h in (*H, 13, 37, 61, 119, 120)}
    results = []
    for t, r in enumerate(raw):
        f, k, n = fs[t], opt(r["k"]), opt(r["no_next"])
        match(r, t=t, status="UNKNOWN" if f is None else "OK")
        unavailable = t == 599 or f is None or fs[t + 1] is None
        check(
            (k is None) == (n is None) == (r["exit_positive"] == "") == unavailable,
            ("стык сигналов", t),
        )
        match(
            support[t,],
            f=f,
            k=k,
            missing=n,
            positive=None if n is None else f - n,
            exit_positive=r["exit_positive"],
            other_positive=None if n is None else f - n - k - int(r["exit_positive"]),
        )
        a, b = (seq[119][t - 1] if t >= 120 else None) or (None, None)
        c, d = seq[120][t] or (None, None)
        match(
            training[t,],
            train_only_low=a,
            train_only_high=b,
            train_current_low=c,
            train_current_high=d,
        )
        for h in H:
            pair = seq[h][t]
            if t >= h and None not in fs[t - h : t + 1] and None not in ks[t - h : t]:
                loss = sum(fs[i] - ks[i] for i in range(t - h, t))
                check(
                    pair == (max(0, fs[t - h] - loss), min(ks[t - h : t])),
                    ("история", t, h),
                )
            else:
                check(pair is None, (t, h))
            low, high = pair or (None, None)
            match(sizes[t, h], low=low, high=high)
            lo, hi = ranges(f, k, n, pair, seq[h + 1][t + 1] if t < 599 else None)
            results.append(
                dict(
                    t=t,
                    signal=r["signal"],
                    h=h,
                    low=low,
                    high=high,
                    with_price_low=lo,
                    with_price_high=hi,
                )
            )
    write(dest / "history.csv", results)
    groups = []
    for years in (25, 35, 40, 50):
        start = 600 - years * 12
        for h in H:
            rows = [r for r in results if r["h"] == h and r["t"] >= start]
            for w in (8, 500, 2000):

                def enough(r, col):
                    return r[col] is not None and r[col] >= w

                groups.append(
                    dict(
                        years=years,
                        h=h,
                        width=w,
                        signals=len(rows),
                        with_history=sum(r["low"] is not None for r in rows),
                        guaranteed=sum(enough(r, "low") for r in rows),
                        possible=sum(enough(r, "high") for r in rows),
                        with_pair=sum(r["with_price_low"] is not None for r in rows),
                        positive_guaranteed=sum(
                            enough(r, "with_price_low") for r in rows
                        ),
                        positive_possible=sum(
                            enough(r, "with_price_high") for r in rows
                        ),
                    )
                )
    write(dest / "width.csv", groups)


def vintages(panel):
    cuts = table("sol_2", "cuts", 600, "asof")
    intervals = table("sol_3", "intervals", 599, "end")
    counts = Counter()
    for r in p.tape(SHARED / "tape.csv.gz"):
        counts[r["published"], r["kind"]] += 1
        counts[r["published"], "rev"] += r["rev"] > 1
    qs = es = rev = 0
    for u in range(600):
        qs += counts[u, "Q"]
        es += counts[u, "E"]
        rev += counts[u, "rev"]
        match(cuts[u,], published=qs + es, quotes=qs, events=es, revisions=rev)
    members = list(read(SHARED / "members.csv.gz"))
    check(
        {(x["key"], int(x["t"])) for x in members}
        == {(k, t) for k in p.CODES for t in range(600)}
        and len(members) == 14400,
        "состав",
    )
    for x in members:
        match(x, eligible=panel.member(x["key"], int(x["t"])))
    inputs = [
        read(SHARED / (n + ".csv.gz")) for n in ("versions", "normalized", "returns")
    ]
    seen = set()
    for vr, normalized, ret in zip(*inputs, strict=True):
        k, s, u = vr["key"], int(vr["end"]), int(vr["asof"])
        check((k, s, u) not in seen and 1 <= s <= u <= min(599, s + 2), (k, s, u))
        seen.add((k, s, u))
        pair = p.versions.pair(panel.book, k, s, u)
        match(
            vr,
            **{
                n: row["rev"] if row else None
                for n, row in zip(("left", "right", "event"), pair)
            },
        )
        a, b, e = pair
        event = p.event(e) or dict.fromkeys(("mode", "num", "den", "cash", "complete"))
        match(
            normalized,
            key=k,
            end=s,
            asof=u,
            p0=p.quotes.price(a),
            p1=p.quotes.price(b),
            **event,
        )
        actual = panel.ret(k, s, u)
        check(actual is None or type(actual) is Fraction, (k, s, u))
        match(
            ret,
            key=k,
            end=s,
            asof=u,
            numerator=actual.numerator if actual is not None else None,
            denominator=actual.denominator if actual is not None else None,
        )
    check(len(seen) == 43056, "версии")
    for s in range(1, 600):
        v = [(panel.ret(k, s, s), panel.ret(k, s, 599)) for k in p.CODES]
        match(
            intervals[s,],
            known_at_end=sum(a is not None for a, b in v),
            known_final=sum(b is not None for a, b in v),
            newly_known=sum(a is None and b is not None for a, b in v),
            changed=sum(a is not None and b is not None and a != b for a, b in v),
        )


def samples(panel, dest):
    levels = table("astra", "samples", 1800, "t", "h")
    windows = table("astra", "windows", 1800, "u", "h")
    compiled = []
    for h in H:
        known = {}
        for t in range(600):
            eligible = sum(panel.member(k, t) == 1 for k in p.CODES)
            entries = {
                k: x for k in p.CODES if (x := panel.row(k, t, h, 599)) is not None
            }
            known[t] = set(entries)
            for k, (history, label) in entries.items():
                check(
                    history
                    == tuple(panel.ret(k, s, t) for s in range(t - h + 1, t + 1))
                    and None not in history,
                    (k, t, h),
                )
                check(label == (panel.ret(k, t + 1, 599) if t < 599 else None), (k, t))
            lag = {
                f"known{i}": (
                    sum(panel.ret(k, t + 1, t + i) is not None for k in entries)
                    if t + i <= 599
                    else None
                )
                for i in (1, 2, 3)
            }
            match(
                levels[t, h],
                eligible=eligible,
                features=len(entries),
                final_known=sum(y is not None for x, y in entries.values()),
                **lag,
            )
            if t < h + 60:
                continue
            groups = [
                {k for k in known[s] if panel.ret(k, s + 1, t) is not None}
                for s in range(t - 60, t)
            ]
            full = set.intersection(*groups)
            count = sum(map(len, groups))
            match(
                windows[t, h],
                status="COMPLETE",
                rows=count,
                months=sum(map(bool, groups)),
                full60=len(full),
            )
            check(full == set(json.loads(windows[t, h]["keys"])), ("ключи", t, h))
            compiled.append(
                dict(
                    asof=t,
                    h=h,
                    examples=count,
                    complete60=len(full),
                    current=len(entries),
                    both=len(full & known[t]),
                )
            )
    write(dest / "eligible.csv", compiled)
    examples = [p.Panel(u).explain("X00", 299, 60) for u in (299, 300, 301, 302)]
    check(
        [x["label"] for x in examples] == [None, None, None, "7/50"],
        "произошедшее и опубликованное",
    )
    check(
        all(x["history"] == examples[0]["history"] for x in examples),
        "пересмотр истории",
    )
    (dest / "example.json").write_text(
        json.dumps(examples, ensure_ascii=False, indent=2) + "\n"
    )


def main(dest):
    dest.mkdir()
    history(dest)
    panel = p.Panel(599)
    vintages(panel)
    samples(panel, dest)
    print("MATCH R110 600 сигналов, 43 056 вариантов срока, 1 800 срезов TEST")


if __name__ == "__main__":
    main(Path(sys.argv[1]))

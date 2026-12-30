"""Входы R110 из выпущенной сводки и искусственных сообщений с датами."""

import csv
import gzip
import hashlib
import io
import sys
from collections import defaultdict
from datetime import date
from fractions import Fraction
from pathlib import Path

HERE = Path(__file__).resolve().parent
REF = HERE.parent / "r108/reference"
ROOT = HERE.parents[2]
CODES = [f"X{i:02d}" for i in range(24)]
FIELDS = "kind key month published rev ticker eligible price mode num den cash complete".split()


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def projection(current, links):
    if len(current) != 600 or len(links) != 599:
        raise ValueError("сетка")
    for t, row in enumerate(current):
        day = date.fromisoformat(row["signal"])
        if (day.year - 1971) * 12 + day.month - 12 != t:
            raise ValueError("дата")
        dest = dict(
            t=t,
            signal=row["signal"],
            status=row["status"],
            f=row["full"] if row["status"] == "OK" else "",
            k="",
            no_next="",
            exit_positive="",
        )
        if t < 599:
            link = links[t]
            nxt = current[t + 1]
            if (link["signal"], link["next_signal"]) != (row["signal"], nxt["signal"]):
                raise ValueError("стык")
            if row["status"] == nxt["status"] == "OK":
                dest.update(
                    k=link["full_kept"],
                    no_next=link["full_no_positive"],
                    exit_positive=link["full_exit_positive"],
                )
                if not 0 <= int(dest["k"]) <= int(nxt["full"]) or not 0 <= int(
                    dest["exit_positive"]
                ) <= int(dest["f"]) - int(dest["no_next"]) - int(dest["k"]):
                    raise ValueError("вложение")
        yield dest


def tape():
    for i, key in enumerate(CODES):
        stop = {13: 182, 14: 281, 15: 399, 16: 423, 17: 530, 22: 598}.get(i, 600)
        start = {18: 63, 19: 166, 20: 303, 21: 420, 22: 502, 23: 580}.get(i, 0)

        def record(kind, t, lag=0, rev=1, **kwargs):
            return dict(
                dict.fromkeys(FIELDS, ""),
                kind=kind,
                key=key,
                month=t,
                published=t + lag,
                rev=rev,
                **kwargs,
            )

        for t in range(start, min(600, stop + 1)):
            if t < stop:
                p = 4000 + 80 * i + (t * (7 + i) + i * 13) % 1700
                alias = f"SYM{i:02d}"
                if i == 3 and t >= 311:
                    alias = "RENAMED"
                if i == 18 and t >= 200:
                    alias = "SYM13"
                q = dict(
                    ticker=alias,
                    eligible=int(
                        not (i == 8 and 155 <= t < 220 or i == 9 and t >= 536)
                    ),
                    price=p,
                )
                if i == 0:
                    q["price"] = (
                        10000 - (299 - t) * 5 if t < 300 else 5500 + (t - 300) * 3
                    )
                if i == 1 and t >= 151:
                    q["price"] = 3 * p
                if i == 4 and t % 83 == 33:
                    q["price"] = -p
                if i == 5 and t % 101 == 61:
                    q["price"] = 0
                if i == 6 and t % 61 == 44:
                    q["price"] = ""
                if not (i == 7 and t in (191, 302, 423, 425)):
                    yield record("Q", t, int(i == 10 and t % 113 == 9), **q)
                    if i == 11 and t % 89 == 29:
                        q["price"] += 87
                        yield record("Q", t, 2, 2, **q)
                    if i == 12 and t in (196, 316):
                        q["eligible"] = 0
                        yield record("Q", t, 1, 2, **q)
            if t == start:
                continue
            ev = dict(
                mode="LIVE",
                num=1,
                den=1,
                cash=20 if (i + t) % 6 == 0 else 0,
                complete=1,
            )
            if t == stop:
                ev.update(mode="EXIT", num=0, cash=0 if i == 15 else 6500)
                if i == 16:
                    ev["complete"] = 0
                if i == 17:
                    continue
            if (i, t) == (0, 300):
                ev.update(num=2, cash=400, complete=0)
            if (i, t) == (1, 151):
                ev.update(num=1, den=3, cash=0)
            lag = 2 if i == 2 and t % 47 == 11 or (i, t) == (14, 281) else 0
            yield record("E", t, lag, **ev)
            if (i, t) == (0, 300) or i == 9 and t % 79 == 6:
                if i == 9:
                    ev["cash"] += 117
                ev["complete"] = 1
                yield record("E", t, 2, 2, **ev)


def latest(versions, u):
    choices = [r for r in versions if r["month"] <= u and r["published"] <= u]
    return max(choices, key=lambda r: r["rev"], default=None)


def positive(row):
    return row["price"] if row and row["price"] != "" and row["price"] > 0 else ""


def value(left, right, event):
    if left == "" or not event or not event["complete"]:
        return None
    factor = Fraction(event["num"], event["den"])
    if factor and right == "":
        return None
    gross = event["cash"] + (factor * right if factor else 0)
    return Fraction(gross, left) - 1


def materialize(records):
    versions = defaultdict(list)
    for r in records:
        versions[r["kind"], r["key"], r["month"]].append(r)
    members = []
    views = []
    inputs = []
    returns = []
    for key in CODES:
        for t in range(600):
            q = latest(versions["Q", key, t], t)
            members.append(dict(key=key, t=t, eligible=q["eligible"] if q else ""))
            if not t:
                continue
            for u in range(t, min(600, t + 3)):
                pk = dict(key=key, end=t, asof=u)
                a, b, e = [
                    latest(versions[k, key, v], u)
                    for k, v in (("Q", t - 1), ("Q", t), ("E", t))
                ]
                views.append(
                    dict(
                        **pk,
                        **{
                            n: r["rev"] if r else ""
                            for n, r in zip(("left", "right", "event"), (a, b, e))
                        },
                    )
                )
                x, y = positive(a), positive(b)
                inputs.append(
                    dict(
                        **pk,
                        p0=x,
                        p1=y,
                        **{
                            n: e[n] if e else ""
                            for n in ("mode", "num", "den", "cash", "complete")
                        },
                    )
                )
                ans = value(x, y, e)
                returns.append(
                    dict(
                        **pk,
                        numerator=ans.numerator if ans is not None else "",
                        denominator=ans.denominator if ans is not None else "",
                    )
                )
    return dict(members=members, versions=views, normalized=inputs, returns=returns)


def save(folder, name, rows):
    target = folder / (name + ".csv")
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data = buf.getvalue().encode()
    if name == "series":
        target.write_bytes(data)
    else:
        stream = io.BytesIO()
        with gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0) as f:
            f.write(data)
        target.with_suffix(".csv.gz").write_bytes(stream.getvalue())


def main(folder):
    for line in (HERE / "inputs.sha256").read_text().splitlines():
        sha, path = line.split("  ", 1)
        if hashlib.sha256((ROOT / path).read_bytes()).hexdigest() != sha:
            raise ValueError("вход")
    rows = list(tape())
    ref = list(projection(read(REF / "current.csv"), read(REF / "changes.csv")))
    d = dict(series=ref, tape=rows, **materialize(rows))
    folder.mkdir()
    for name, table in d.items():
        save(folder, name, table)
        print(name, len(table))


if __name__ == "__main__":
    main(Path(sys.argv[1]))

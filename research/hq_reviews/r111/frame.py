"""Фиксация общих исторических окон из R101 без чтения величин доходности."""

from collections import defaultdict
import csv
from datetime import datetime, timezone
import gzip
import hashlib
import io
from pathlib import Path
import sys

P = Path(__file__).resolve().parent
R = P.parent / "r101"
ROOT = P.parents[2]
OBS = {"observed_archive_proxy", "observed_saved_snapshot_proxy"}


def need(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def utc(value):
    dt = datetime.fromisoformat(value)
    need(dt.tzinfo is not None, "нет зоны")
    return dt.astimezone(timezone.utc)


def number(stamp):
    return (int(stamp[:4]) - 1971) * 12 + int(stamp[5:7]) - 12


def read(path):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8-sig", newline="") as src:
        for i, row in enumerate(csv.DictReader(src), 2):
            need(None not in row and None not in row.values(), (path.name, i))
            yield row


def save(path, rows):
    stream = io.StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    data = stream.getvalue().encode()
    if path.suffix == ".gz":
        buf = io.BytesIO()
        with gzip.GzipFile(filename="", fileobj=buf, mode="wb", mtime=0) as out:
            out.write(data)
        data = buf.getvalue()
    path.write_bytes(data)


def validate(manifest):
    for line in (P / manifest).read_text().splitlines():
        sha, name = line.split("  ", 1)
        need(hashlib.sha256((ROOT / name).read_bytes()).hexdigest() == sha, name)


def code(key):
    return "A" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:16]


def complete(t, flags, ready, cutoff, mask):
    active = {k for k, r in flags[t].items() if r[mask] == "1"}
    for s in range(t - 61, t - 1):
        active = {
            k
            for k in active
            if k in flags[s]
            and flags[s][k][mask] == "1"
            and (s, k) in ready
            and ready[s, k] < cutoff
        }
    return sorted(active)


def choose(keys):
    return {"FIRST": keys[:16], "LAST": keys[-16:]} if len(keys) >= 16 else {}


def source():
    dates = {}
    cut = {}
    for x in read(R / "reference/cohorts.csv"):
        t = number(x["signal_date"])
        if t > 599:
            continue
        dates[t] = x["signal_date"]
        cut[t] = utc(x["signal_at_utc"])
        need(cut[t].date().isoformat() == dates[t], t)
    need(sorted(dates) == list(range(337, 600)), "календарь")
    flags = defaultdict(dict)
    seen = set()
    for x in read(R / "shared/signals.csv"):
        t = number(x["signal_date"])
        if t > 599:
            continue
        k = x["security_id"]
        need(
            (t, k) not in seen
            and x["signal_date"] == dates[t]
            and all(x[n] in ("0", "1") for n in ("price7", "price2", "bars2", "cfo")),
            ("признак", t),
        )
        flags[t][k] = x
        seen.add((t, k))
    ready = {}
    for x in read(R / "shared/feedback.csv"):
        s = number(x["signal_date"])
        if s > 599:
            continue
        k = x["security_id"]
        need((s, k) in seen and x["signal_date"] == dates[s], ("ключ", s))
        seen.remove((s, k))
        if s <= 597 and x["status"] in OBS:
            stamp = utc(x["available_at_utc"])
            need(
                dates[s + 1] == x["label_end_date"] <= stamp.date().isoformat(),
                ("конец", s),
            )
            ready[s, k] = stamp
    need(not seen, "полнота")
    return dates, cut, flags, ready


def main(folder):
    validate("inputs.sha256")
    dates, cut, flags, ready = source()
    proof = {number(x["month"]): x for x in read(R / "acceptance/output/months.csv")}
    registry = {}
    features = []
    timing = []
    for s in sorted(dates):
        for rank, k in enumerate(sorted(flags[s])):
            name = code(k)
            need(registry.setdefault(name, k) == k, "совпадение кодов")
            row = flags[s][k]
            features.append(
                dict(
                    t=s,
                    key=name,
                    rank=rank,
                    price7=row["price7"],
                    price2=row["price2"],
                    bars2=row["bars2"],
                    cfo=row["cfo"],
                )
            )
            if (s, k) in ready and ready[s, k] < cut[599]:
                timing.append(
                    dict(
                        s=s,
                        key=name,
                        end=dates[s + 1],
                        available=ready[s, k].isoformat(),
                    )
                )
    calendar = []
    members = []
    for t in range(300, 600):
        r = proof[t]
        base = dict(
            t=t,
            month=r["month"],
            return_month=r["return_month"],
            signal=dates.get(t),
            cutoff=cut[t].isoformat() if t in cut else None,
        )
        if t < 398:
            calendar.append(
                dict(
                    **base,
                    status="NO_PANEL" if t < 337 else "WARMUP",
                    price7=None,
                    price2=None,
                    market=None,
                    full=None,
                    overlap=None,
                )
            )
            continue
        pool = complete(t, flags, ready, cut[t], "price7")
        alt = complete(t, flags, ready, cut[t], "price2")
        prev = complete(
            t, {s: flags[s] for s in range(t - 61, t + 1)}, ready, cut[t], "price7"
        )
        need(pool == prev and set(pool) <= set(alt), ("маска", t))
        bars = [k for k in pool if flags[t][k]["bars2"] == "1"]
        cfo = [k for k in bars if flags[t][k]["cfo"] == "1"]
        need(
            [len(pool), len(bars), len(cfo)]
            == [int(r[n]) for n in ("price_pool", "market_pool", "full_pool")],
            ("R101", t),
        )
        groups = choose(pool)
        for group, keys in groups.items():
            for j, k in enumerate(keys):
                members.append(dict(t=t, group=group, slot=j, key=code(k)))
        calendar.append(
            dict(
                **base,
                status="READY" if groups else "THIN",
                price7=len(pool),
                price2=len(alt),
                market=len(bars),
                full=len(cfo),
                overlap=len(set(pool[:16]) & set(pool[-16:])) if groups else None,
            )
        )
    need(len(members) == 175 * 32 and len(calendar) == 300, "отбор")
    folder.mkdir()
    for file, rows in [
        ("calendar.csv", calendar),
        ("members.csv", members),
        ("features.csv.gz", features),
        ("timing.csv.gz", timing),
    ]:
        save(folder / file, rows)
        print(file, len(rows))


if __name__ == "__main__":
    main(Path(sys.argv[1]))

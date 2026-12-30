"""Вторая стадия. Только завершенные метки из зафиксированного выпуска S03."""

from collections import defaultdict
import math
from pathlib import Path
import sys
import pyarrow as pa
import pyarrow.parquet as pq

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frame as f

FIELDS = "signal_date security_id label_end_date available_at_utc status provider_adjusted_return_proxy".split()
BASE = f.P / "frame"
LABELS = f.ROOT / "research/stages/s03/feature_release/development_labels.parquet"


def historical(calendar, members):
    request = defaultdict(set)
    for (t, g), cols in members.items():
        f.need(len(cols) == len(set(cols)) == 16, (t, g))
        for s in range(t - 61, t - 1):
            for key in cols:
                request[s, key].add(t)
        f.need(calendar[t]["status"] == "READY", t)
    return request


def load(calendar, request):
    f.need(pa.__version__ == "21.0.0", "PyArrow")
    # Сначала определить индексы нужных строк, затем проецировать величины
    keys = pq.read_table(LABELS, columns=FIELDS[:-1]).to_pylist()
    picked = []
    pos = []
    timing = {
        (int(r["s"]), r["key"]): f.utc(r["available"])
        for r in f.read(BASE / "timing.csv.gz")
    }
    for i, r in enumerate(keys):
        date = r["signal_date"].date().isoformat()
        s = f.number(date)
        if s > 597:
            continue
        k = s, f.code(r["security_id"])
        if k not in request:
            continue
        end = r["label_end_date"]
        stamp = r["available_at_utc"]
        f.need(
            r["status"] in f.OBS
            and date == calendar[s]["signal"]
            and end is not None
            and end.date().isoformat() == calendar[s + 1]["signal"],
            ("дата", k),
        )
        f.need(
            stamp is not None
            and stamp == timing[k]
            and all(stamp < f.utc(calendar[t]["cutoff"]) for t in request[k]),
            ("зрелость", k),
        )
        pos.append(i)
        picked.append(k)
    f.need(
        len(picked) == len(set(picked)) and set(picked) == set(request), "полнота меток"
    )
    col = FIELDS[-1]
    values = (
        pq.read_table(LABELS, columns=[col])[col]
        .take(pa.array(pos, type=pa.int64()))
        .to_pylist()
    )
    f.need(
        all(x is not None and math.isfinite(x) and x >= -1 for x in values),
        "недопустимый прокси",
    )
    return dict(zip(picked, values, strict=True))


def matrix(members, rates):
    for (t, g), cols in members.items():
        for s in range(t - 61, t - 1):
            yield dict(
                t=t,
                group=g,
                s=s,
                **{f"x{j}": repr(rates[s, key]) for j, key in enumerate(cols)},
            )


def after(members, calendar):
    chosen = {(t, k) for (t, _), keys in members.items() for k in keys}
    next_keys = {(int(x["t"]), x["key"]) for x in f.read(BASE / "features.csv.gz")}
    status = {}
    events = []
    for typ in ("paths", "events"):
        for r in f.read(f.R / "shared" / (typ + ".csv")):
            t = f.number(r["signal_date"])
            if t > 599:
                continue
            k = t, f.code(r["security_id"])
            if k not in chosen:
                continue
            f.need(r.pop("signal_date") == calendar[t]["signal"], ("сигнал", k))
            del r["security_id"]
            if typ == "paths":
                f.need(k not in status, ("путь", k))
                status[k] = dict(t=t, key=k[1], **r)
            else:
                f.need(k in status, ("событие", k))
                events.append(dict(t=t, key=k[1], **r))
    flags = [
        dict(t=t, key=k, present_next=int((t + 1, k) in next_keys) if t < 599 else None)
        for t, k in sorted(chosen)
    ]
    for row in [*status.values(), *events]:
        f.need((row["t"], row["key"]) in chosen, "ключ ретроспективы")
    return dict(presence=flags, paths=list(status.values()), events=events)


def main(dest):
    f.validate("inputs.sha256")
    f.validate("fixed.sha256")
    calendar = {int(r["t"]): r for r in f.read(BASE / "calendar.csv")}
    members = defaultdict(list)
    for r in f.read(BASE / "members.csv"):
        key = int(r["t"]), r["group"]
        f.need(len(members[key]) == int(r["slot"]), key)
        members[key].append(r["key"])
    f.need(len(calendar) == 300 and len(members) == 350, "охват")
    req = historical(calendar, members)
    rates = load(calendar, req)
    data = list(matrix(members, rates))
    f.need(len(data) == 21000, "строки")
    retro = after(members, calendar)
    dest.mkdir()
    f.save(dest / "matrix.csv.gz", data)
    for name, rows in retro.items():
        f.save(dest / (name + ".csv"), rows)
    print(
        "MATCH",
        len(members),
        "матриц,",
        len(req),
        "различных прошлых меток",
        {k: len(v) for k, v in retro.items()},
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]))

"""Однократная локальная подготовка R128. В Git передаем только счетчики"""

import csv
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from datetime import UTC, date, datetime
from hashlib import sha256
from pathlib import Path

import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from r124.prepare import save, store
from r127 import feed

LOW = datetime(1990, 1, 1)
END = datetime(2021, 12, 31)
END_UTC = datetime(2022, 1, 1, tzinfo=UTC)
DAYS = feed.dates()
KEY = ["signal_date", "security_id", "provider_ticker"]
EVENT = [
    "signal_date",
    "security_id",
    "date",
    "source_symbol",
    "event_type",
    "event_status",
    "cash_usd",
    "split_ratio",
    "payable_on",
    "basis_failure",
    "cash_failure",
]
EXTRA = [
    ("overlay", "date", "date security_id symbol pay_date amount_usd"),
    ("split", "event_date", "source_symbol event_date event_type amount_or_ratio"),
    (
        "distribution",
        "effective_date",
        "security_id ticker signal_date label_end_date effective_date first_regular_way_date successor_distribution_ratio new_security treatment",
    ),
]


def pinned():
    files = []
    for line in (HERE / "sources.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        path = HERE.parents[2] / name
        if sha256(path.read_bytes()).hexdigest() != digest:
            raise ValueError(name)
        files.append(path)
    return files


def csv_rows(file, field, columns):
    with file.open(encoding="utf-8-sig", newline="") as src:
        for record in csv.DictReader(src):
            value = date.fromisoformat(record[field])
            if LOW.date() <= value <= END.date():
                yield {k: record[k] or None for k in columns}


def monthly(files):
    blocked = defaultdict(set)
    for path in files[2:6]:
        for row in csv_rows(path, "signal_date", KEY):
            blocked[tuple(row.values())].add(path.name.split("_")[0])
    clock = {}
    for row in pq.read_table(
        files[1],
        columns=["signal_date", "signal_at_utc"],
        filters=[("signal_date", ">=", LOW), ("signal_date", "<=", END)],
    ).to_pylist():
        day = row["signal_date"].date().isoformat()
        stamp = row["signal_at_utc"]
        if (
            day not in DAYS
            or stamp is None
            or stamp.date().isoformat() != day
            or stamp.utcoffset() is None
        ):
            raise ValueError("Время сигнала")
        iso = stamp.isoformat()
        if clock.setdefault(day, iso) != iso:
            raise ValueError("Несколько времен решения")
    filters = [
        ("signal_date", ">=", LOW),
        ("signal_date", "<=", datetime(2021, 11, 30)),
        ("label_end_date", "<=", END),
        ("available_at_utc", "<", END_UTC),
    ]
    result = defaultdict(list)
    for row in pq.read_table(
        files[0],
        columns=KEY
        + [
            "label_end_date",
            "available_at_utc",
            "status",
            "provider_adjusted_return_proxy",
        ],
        filters=filters,
    ).to_pylist():
        s, e = row["signal_date"], row["label_end_date"]
        if not s < e:
            raise ValueError("Интервал")
        end = e.date().isoformat()
        if end not in DAYS:
            raise ValueError("Конец месяца")
        row["signal_date"] = s.date().isoformat()
        row["label_end_date"] = end
        row["available_at_utc"] = row["available_at_utc"].isoformat()
        row["quarantine"] = sorted(blocked.get(tuple(row[k] for k in KEY), ()))
        result[end].append(row)
    for d in DAYS:
        yield {"day": d, "decision_at": clock.get(d), "rows": result[d]}


def mask(row, key):
    val = row[key]
    if isinstance(val, datetime):
        val = val.date().isoformat()
    after = val is not None and date.fromisoformat(val) > END.date()
    row[key] = None if after else val
    row[key + "_outside"] = after


def actions(files):
    result = defaultdict(list)

    def add(kind, day, row):
        month = DAYS[bisect_left(DAYS, day)]
        result[month].append({"source": kind, "day": day, **row})

    for src, path in zip(("base", "correction"), files[6:8], strict=True):
        filters = [
            ("signal_date", ">=", LOW),
            ("signal_date", "<=", END),
            ("date", "<=", END),
        ]
        for row in pq.read_table(path, columns=EVENT, filters=filters).to_pylist():
            if row["signal_date"] >= row["date"]:
                raise ValueError("Дата события")
            for key in ("signal_date", "date"):
                row[key] = row[key].date().isoformat()
            mask(row, "payable_on")
            add(src, row["date"], row)
    for (src, field, cols), path in zip(EXTRA, files[8:11], strict=True):
        for row in csv_rows(path, field, cols.split()):
            if src == "overlay":
                mask(row, "pay_date")
            if src == "distribution":
                for key in ("signal_date", "label_end_date", "first_regular_way_date"):
                    mask(row, key)
            add(src, row[field], row)
    for d in DAYS:
        yield {"day": d, "rows": sorted(result[d], key=lambda r: r["day"])}


def prepare(private, public):
    if private.resolve().is_relative_to(HERE.parents[2]):
        raise ValueError("Нужен отдельный каталог вне Git")
    files = pinned()
    private.mkdir(parents=True, exist_ok=False, mode=0o700)
    public.mkdir(parents=True, exist_ok=False)
    summary = []

    def pair():
        for p, a in zip(monthly(files), actions(files), strict=True):
            if p["day"] != a["day"]:
                raise ValueError("Сдвиг")
            counts = Counter(r["source"] for r in a["rows"])
            summary.append(
                dict(
                    day=p["day"],
                    clock=int(p["decision_at"] is not None),
                    panel=len(p["rows"]),
                    blocked=sum(bool(r["quarantine"]) for r in p["rows"]),
                    **{
                        k: counts[k]
                        for k in (
                            "base",
                            "correction",
                            "overlay",
                            "split",
                            "distribution",
                        )
                    },
                )
            )
            yield p, a

    batches = list(pair())
    for i, name in enumerate(("panel", "actions")):
        store(private, name, (x[i] for x in batches))
    save(public / "months.csv", summary)
    print({k: sum(r[k] for r in summary) for k in summary[0] if k != "day"})


if __name__ == "__main__":
    prepare(*(Path(v) for v in sys.argv[1:]))

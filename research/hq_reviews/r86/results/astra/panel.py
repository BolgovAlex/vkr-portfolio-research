"""Входы штаба и последовательная передача смежных сессий в PEERS."""

from collections import defaultdict
import csv
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path
from typing import NamedTuple

from peers import estimate, PeerEstimate

BASE = "908e0b2ae70ff365adea33568d6360745e4c7537"
REVIEWS = Path("research/hq_reviews")
MANIFEST = "c4715b4a87472fa5fe69f898a9d02d5e3a0bc7ddff7b3f45fc1ed428e0b43288"
YEARS = ("2019", "2021")
KEY = ("year", "signal", "date", "security_id")


class Stop(ValueError):
    def __init__(self, key, reason):
        self.key = "/".join(key) if isinstance(key, tuple) else key
        self.reason = reason
        super().__init__(self.key, reason)


def require(test, key, reason):
    if not test:
        raise Stop(key, reason)


def verify(root):
    listing = (root / REVIEWS / "r86/astra.sha256").read_bytes()
    require(sha256(listing).hexdigest() == MANIFEST, "astra.sha256", "MANIFEST")
    for line in listing.decode().splitlines():
        expected, file = line.split("  ")
        path = root / file
        require(path.resolve() == path and sha256(path.read_bytes()).hexdigest() == expected,
                file, "INPUT_SHA256")


def read(path):
    with path.open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def keyed(rows, fields=KEY):
    index = {}
    for row in rows:
        k = tuple(row[c] for c in fields)
        require(k not in index, k, "DUPLICATE")
        index[k] = row
    return index


def price(row):
    fields = ("year", "signal", "date", "security_id") if "date" in row else ("year", "signal", "security_id")
    key = tuple(row[c] for c in fields)
    if row["status"] == "UNKNOWN":
        require(not row["cents"] and row["reason"] in ("ABSENT", "BASIS"), key, "MISSING_PRICE")
        return None
    require(row["status"] == "CONDITIONAL" and row["reason"] == "OK"
            and row["rows"] == "1" and row["cents"].isdigit() and int(row["cents"]) > 0,
            key, "INVALID_PRICE")
    return int(row["cents"])


class Forecast(NamedTuple):
    previous_date: str
    ordinal: str
    donor_ordinals: str
    result: PeerEstimate


class Mask(NamedTuple):
    key: tuple
    event: bool
    errors: dict


def sessions(window, dates, marks, closes):
    """Каждый новый сигнал сбрасывает предыдущую дату и все цены."""
    y, s = window
    universe = {code: row["ordinal"] for code, row in marks.items()}
    active = {code: rank for code, rank in universe.items() if rank}
    require(sorted(map(int, active.values())) == list(range(1, 17)), window, "ACTIVE_ORDER")
    previous = {code: price(row) for code, row in marks.items()}
    prior = s
    for date in dates:
        day = (y, s, date)
        rows = closes[day]
        require(prior < date and {k: v["ordinal"] for k, v in rows.items()} == universe,
                day, "SESSION_KEYS")
        current = {code: price(row) for code, row in rows.items()}
        panel = {}
        for code in sorted(universe):
            # Для каждой маски одна исходная строка. Цель не читается внутри estimate
            result = estimate(code, active, previous, current)
            ranks = " ".join(str(i) for i in sorted(int(active[t]) for t in result.donors))
            panel[code] = Forecast(prior, universe[code], ranks, result)
        yield day, panel
        prior, previous = date, current


def forecasts(base):
    src = base / "r82/shared"
    windows = keyed(read(src / "schedule.csv"), ("year", "signal"))
    calendar = keyed(read(src / "calendar.csv"), ("year", "date"))
    marks, closes = defaultdict(dict), defaultdict(dict)
    for (y, s, code), row in keyed(read(src / "marks.csv"), ("year", "signal", "security_id")).items():
        marks[y, s][code] = row
    for year in YEARS:
        path = base / f"r80/panel/closes_{year}.csv"
        for (y, s, d, code), row in keyed(read(path)).items():
            require(y == year, (y, s, d, code), "YEAR")
            closes[y, s, d][code] = row
    require(len(windows) == 24 and set(windows) == set(marks), "schedule", "WINDOW_KEYS")
    result, truth = {}, {}
    seen = set()
    for (y, s), window in sorted(windows.items()):
        dates = sorted(d for (year, d), row in calendar.items()
                       if year == y and s < d <= window["end"] and row["trading"] == "1")
        require(dates and dates[0] == window["next_session"] and dates[-1] == window["end"],
                (y, s), "SESSION_RANGE")
        for day, panel in sessions((y, s), dates, marks[y, s], closes):
            require((y, day[2]) not in seen, day, "AMBIGUOUS_SESSION")
            seen.add((y, day[2]))
            for code, item in panel.items():
                key = day + (code,)
                result[key] = item
                truth[key] = closes[day][code]
    require(len(seen) == len(closes) == 504 and len(result) == 18085, "CLOSE", "CALENDAR")
    return result, truth


def labels(base, forecasts, truth):
    """Факт, событие и статус восстановления присоединяются только после оценок."""
    src = base / "r86"
    masked = keyed(read(src / "baseline/masked.csv"))
    require(masked.keys() == forecasts.keys() == truth.keys(), "masked", "MASK_KEYS")
    gaps = keyed(r for r in read(src / "queue.csv") if r["kind"] == "CLOSE")
    recovered = keyed(r for r in read(src / "shared/recovery.csv") if r["kind"] == "CLOSE")
    require(gaps.keys() == recovered.keys() == {k for k, r in truth.items() if not r["cents"]},
            "queue", "GAP_KEYS")
    masks, missing = [], {}
    for key in sorted(masked):
        r, source = masked[key], truth[key]
        pred = forecasts[key].result
        require((source["cents"], source["status"], source["event_rows"]) ==
                (r["close_cents"], r["original"], r["event_rows"]), key, "MASK_TRUTH")
        require((int(r["prev_cents"]) if r["prev_cents"] else None) == pred.anchor,
                key, "PREV_NOT_ADJACENT")
        if key in gaps:
            issue = gaps[key]
            require(issue["focus"] == r["focus"] == recovered[key]["focus"]
                    and issue["reason"] == source["reason"], key, "GAP_FIELDS")
            missing[key] = dict(focus=r["focus"], original=source["reason"], event=int(r["event_rows"] != "0"),
                                recovery=recovered[key]["result"], fact="UNKNOWN")
            continue
        prices = {"PEERS": pred.cents, "PREV": pred.anchor,
                  "MEAN5": Q(int(r["sum5_cents"]), 5) if r["sum5_cents"] else None}
        actual = int(r["close_cents"])
        errors = {m: 10000 * (Q(value) / actual - 1) for m, value in prices.items() if value is not None}
        masks.append(Mask(key, int(r["event_rows"]) > 0, errors))
    require(len(masks) == 17677 and sum(m.event for m in masks) == 246
            and len(missing) == 408 and sum(g["focus"] == "1" for g in missing.values()) == 20,
            "masked", "SAMPLE_COUNTS")
    return masks, missing

"""R95. Два входа из описи и годовые группы общих календарных месяцев"""

from collections import defaultdict, Counter
import csv
from datetime import date
from fractions import Fraction as Q
from hashlib import sha256
import io
from itertools import product


BASE = "a3ec951c215cd1f6594c767f945606b6074690cc"
PINS = {
    "r95/shared/months.csv": "b310a96d849d1906a7d17e143f7132908ab0c229a1c9b6721888d502892c302a",
    "r68/shared/starts_12.csv": "15c99dc2b4fa4a2a87ef1eaa261a4d3a667e7ce9d6401636e549db1f36d8d3cd",
}
YEARS = ("2019", "2020", "2021")
BOOKS = ("B", "H", "M")
PAIRS = ("B-M", "B-H", "H-M")
LENGTHS = (6, 3, 12)


def source(root, name):
    data = (root / "research/hq_reviews" / name).read_bytes()
    if sha256(data).hexdigest() != PINS[name]:
        raise ValueError("source hash: "+name)
    return csv.DictReader(io.StringIO(data.decode("utf-8")))


def indices(rows):
    by_length = {length: {} for length in LENGTHS}
    for r in rows:
        length, number = int(r["block"]), int(r["draw"])
        starts = tuple(map(int, r["starts"].split()))
        if (length not in by_length or number in by_length[length] or not 0 <= number < 10_000
                or len(starts) != 12//length or not all(0 <= i < 12 for i in starts)):
            raise ValueError("index grid")
        by_length[length][number] = starts
    if any(len(draws) != 10_000 for draws in by_length.values()):
        raise ValueError("incomplete index grid")
    return {length: [draws[i] for i in range(10_000)] for length, draws in by_length.items()}


def patterns(length, simulations):
    """Сохраняем кратности всех порядков. Общая таблица для всех пар"""
    full = Counter()
    mc = Counter()
    examples = {}
    for pick in product(range(12), repeat=12//length):
        full[tuple(sorted(pick))] += 1
    for pick in simulations:
        key = tuple(sorted(pick))
        mc[key] += 1
        examples.setdefault(key, pick)
    return [(key, count, mc[key], examples.get(key)) for key, count in sorted(full.items())]


def group(rows):
    groups = defaultdict(list)
    for r in rows:
        year, book = r["year"], r["model"]
        if year not in YEARS or book not in BOOKS:
            raise ValueError("outside assigned accounts")
        groups[year, book].append(r)
    return groups


def account(records, year, book):
    by_month = {}
    for row in records:
        i = int(row["month"])
        if i not in range(1, 13) or i in by_month:
            return "STOP", book+" month key", []
        by_month[i] = row
    if len(by_month) != 12:
        return "UNKNOWN", book+" missing month", []
    chain = []
    previous_end = f"{int(year)-1}-12-31"
    previous_nav = Q(100_000)
    for i in range(1, 13):
        r = by_month[i]
        if not all(r.get(k) for k in ("start", "end", "start_nav_usd", "end_nav_usd")):
            return "UNKNOWN", f"{book}/{i} missing boundary", []
        try:
            a, b = Q(r["start_nav_usd"]), Q(r["end_nav_usd"])
            end = date.fromisoformat(r["end"])
        except (ValueError, ZeroDivisionError):
            return "STOP", f"{book}/{i} invalid boundary", []
        if (r["start"] != previous_end or end.isoformat() != r["end"]
                or (end.year, end.month) != (int(year), i) or a != previous_nav
                or b <= 0 or (i == 12 and r["end"] != year+"-12-31")):
            return "STOP", f"{book}/{i} date or NAV", []
        chain.append((r["start"], r["end"], b/a))
        previous_end, previous_nav = r["end"], b
    return "OK", "", chain


def year_data(groups, year):
    """Общая шкала дат обязательна. Денежная ошибка затрагивает только свою книгу"""
    def refusal(status, reason):
        return {m: (status, reason, []) for m in BOOKS}

    dates = []
    for m in BOOKS:
        rows = groups[year, m]
        if len({r.get("month") for r in rows}) != len(rows):
            return refusal("STOP", m+" duplicate month")
        if len(rows) != 12 or not all(r.get(k) for r in rows for k in ("month", "start", "end")):
            return refusal("UNKNOWN", m+" incomplete calendar")
        dates.append(sorted((r["month"], r["start"], r["end"]) for r in rows))
    if dates[0] != dates[1] or dates[1] != dates[2]:
        return refusal("STOP", "different calendar boundaries")
    return {m: account(groups[year,m], year, m) for m in BOOKS}

"""Охват исходных переходов непересекающимися окнами R217"""

from collections import Counter
from itertools import accumulate, pairwise
from math import comb
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r217 import feed


SIGNS = ("negative", "zero", "positive")
EDGES = {
    (True, True): "both",
    (True, False): "first_only",
    (False, True): "last_only",
    (False, False): "neither",
}
BOUNDARY = (
    "270 переходов STRICT, прежние решения. Доли наборов характеризуют календарь "
    "разработки, без вероятностного вывода о следующем годе"
)


def _multiplicities(months, width):
    size, slack = divmod(months, width)
    windows = [0] * (months - width + 1)
    changes = [0] * (months + 1)
    for rank in range(size):
        for prefix in range(slack + 1):
            start = rank * width + prefix
            count = comb(prefix + rank, rank) * comb(
                slack - prefix + size - rank - 1, size - rank - 1
            )
            windows[start] += count
            changes[start] += count
            changes[start + width] -= count
    return windows, list(accumulate(changes[:-1]))


def _gap_counts(size, slack):
    if slack == 0:
        return {0: 1}
    return {
        gaps: comb(size + 1, gaps) * comb(slack - 1, gaps - 1)
        for gaps in range(1, min(size + 1, slack) + 1)
    }


def _failed(status, reason):
    return {"status": status, "n": None, "reason": reason}


def _coverage(c, months, width, calendar):
    if c is None:
        return _failed("UNKNOWN", "MISSING_CASE")
    try:
        ready = c["ready"]
        books = c["books"]
        logs = tuple(books[book]["log"] for book in feed.BOOKS)
    except KeyError:
        return _failed("UNKNOWN", "MISSING_SERIES")
    except TypeError:
        return _failed("STOP", "INVALID_CASE")

    series = (ready, *logs)
    if any(values is None for values in series):
        return _failed("UNKNOWN", "MISSING_SERIES")
    window_count = months - width + 1
    if any(not isinstance(values, (tuple, list)) or len(values) != window_count
           for values in series):
        return _failed("STOP", "INVALID_CALENDAR_LENGTH")
    if any(value is None for values in series for value in values):
        return _failed("UNKNOWN", "MISSING_VALUE")
    if any(type(value) is not int for values in series for value in values):
        return _failed("STOP", "INVALID_VALUE")
    if any(not 0 <= value <= width for value in ready):
        return _failed("STOP", "INVALID_READY_COUNT")

    size, slack = divmod(months, width)
    n = comb(size + slack, size)
    windows, transitions = _multiplicities(months, width)
    window_total = sum(windows)
    month_total = sum(transitions)
    if window_total != n * size or month_total != n * size * width:
        return _failed("STOP", "MULTIPLICITY_TOTAL")
    gaps_expected = _gap_counts(size, slack)
    index = {name: i for i, name in enumerate(feed.BOOKS)}
    directions = {pair: tuple(index[name] for name in pair.split("-")) for pair in feed.PAIRS}
    by_gaps = {pair: {gaps: [0, 0, 0] for gaps in gaps_expected} for pair in directions}
    edge_sums = {pair: Counter() for pair in directions}
    edge_counts = dict.fromkeys(EDGES.values(), 0)
    full_ready_counts = Counter()
    seen_windows = [0] * window_count
    seen_gaps = Counter()
    full_ready = tuple(count == width for count in ready)

    for starts in feed.selections(months, width):
        if len(starts) != size or starts[0] < 0 or starts[-1] >= window_count:
            return _failed("STOP", "INVALID_SELECTION")
        distances = tuple(b - a for a, b in pairwise(starts))
        if any(distance < width for distance in distances):
            return _failed("STOP", "OVERLAPPING_WINDOWS")
        edges = (starts[0] == 0, starts[-1] == window_count - 1)
        edge = EDGES[edges]
        gaps = sum(distance > width for distance in distances) + edges.count(False)
        if gaps not in gaps_expected:
            return _failed("STOP", "INVALID_GAPS")
        seen_gaps[gaps] += 1
        edge_counts[edge] += 1
        full_ready_counts[sum(full_ready[i] for i in starts)] += 1
        for i in starts:
            seen_windows[i] += 1

        totals = tuple(sum(logs_for_book[i] for i in starts) for logs_for_book in logs)
        for pair, (left, right) in directions.items():
            total = totals[left] - totals[right]
            by_gaps[pair][gaps][feed.sign(total, size) + 1] += 1
            edge_sums[pair][edge] += total

    if seen_windows != windows or seen_gaps != gaps_expected or sum(seen_gaps.values()) != n:
        return _failed("STOP", "SELECTION_COUNTS")

    pairs = {}
    for pair, (left, right) in directions.items():
        differences = tuple(a - b for a, b in zip(logs[left], logs[right]))
        weighted = sum(value * count for value, count in zip(differences, windows))
        if weighted != sum(edge_sums[pair].values()):
            return _failed("STOP", "WEIGHTED_TOTAL")
        groups = by_gaps[pair]
        pairs[pair] = {
            "net": {name: sum(counts[i] for counts in groups.values()) for i, name in enumerate(SIGNS)},
            "by_gaps": {str(gaps): dict(zip(SIGNS, counts)) for gaps, counts in groups.items()},
            "signs": {
                "all_windows": feed.sign(sum(differences), window_count),
                "weighted_windows": feed.sign(weighted, n * size),
                "calendar": feed.sign(sum(differences[i] for i in calendar), size),
            },
            "by_edges": {
                edge: feed.sign(edge_sums[pair][edge], count * size) if count else None
                for edge, count in edge_counts.items()
            },
        }

    return {
        "status": "OK",
        "n": n,
        "calendar": {
            "window_total": window_total,
            "month_total": month_total,
            "window_min": min(windows),
            "window_max": max(windows),
            "month_min": min(transitions),
            "month_max": max(transitions),
        },
        "gap_counts": {str(gaps): count for gaps, count in gaps_expected.items()},
        "edge_counts": edge_counts,
        "full_ready_counts": {str(years): count for years, count in sorted(full_ready_counts.items())},
        "pairs": pairs,
    }


def coverage(c):
    return _coverage(c, feed.MONTHS, feed.WIDTH, feed.CALENDAR)


def _show_sign(sign):
    return {-1: "-", 0: "0", 1: "+", None: "UNKNOWN"}[sign]


def _panel(row):
    title = "Знак разности роста по непересекающимся годам"
    if row["status"] != "OK":
        status = row["status"]
        return {
            "title": title,
            "answer": status,
            "columns": ["Пара", "Статус"],
            "rows": [[pair, status] for pair in feed.PAIRS[:2]],
            "note": BOUNDARY,
        }

    rows = []
    for pair, values in row["pairs"].items():
        signs = values["signs"]
        rows.append([
            pair,
            _show_sign(signs["all_windows"]),
            _show_sign(signs["weighted_windows"]),
            _show_sign(signs["calendar"]),
            " / ".join(str(values["net"][name]) for name in SIGNS),
            " / ".join(_show_sign(values["by_edges"][edge]) for edge in EDGES.values()),
        ])
    bm = row["pairs"]["B-M"]["net"]["negative"]
    hm = row["pairs"]["H-M"]["net"]["positive"]
    return {
        "title": title,
        "answer": f"B ниже M в {bm} наборах, H выше M в {hm} из {row['n']} наборов",
        "columns": [
            "Пара", "Все окна", "По кратности", "Обычные годы",
            "Наборы (- / 0 / +)", "По включению краев",
        ],
        "rows": rows,
        "note": (
            "Знаки среднегодовой лог-разности слева минус справа. "
            f"{feed.WINDOWS} окон, {feed.SIZE} обычных лет, {row['n']} наборов "
            f"по {feed.SIZE} лет. В последнем столбце оба края, только первый, "
            "только последний и ни одного. 0 обозначает полосу близости"
        ),
    }


def _strict_case():
    try:
        cases = feed.cases()
    except FileNotFoundError:
        return _failed("UNKNOWN", "MISSING_INPUT")
    except ValueError as exc:
        if str(exc) in ("STOP нет локального R217_DATA", "STOP недоступен локальный вход"):
            return _failed("UNKNOWN", "MISSING_INPUT")
        return _failed("STOP", "INPUT_CONFLICT")
    if not cases:
        return _failed("UNKNOWN", "MISSING_CASE")
    if len(cases) != 1:
        return _failed("STOP", "CASE_COUNT")
    return coverage(cases[0])


def study():
    row = _strict_case()
    summary = {"status": row["status"], "n": row["n"], "boundary": BOUNDARY}
    if row["status"] == "OK":
        summary["primary_sign_counts"] = {
            pair: row["pairs"][pair]["net"] for pair in feed.PAIRS[:2]
        }
    else:
        summary["reason"] = row["reason"]
    return {"cases": {"STRICT": row}, "summary": summary, "panel": _panel(row)}

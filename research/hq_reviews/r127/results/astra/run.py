"""Вход для 300 решений, запрос одного окна или одной строки без обучения"""

import csv
import json
import sys
from bisect import bisect_right
from collections import defaultdict
from hashlib import sha256
from itertools import pairwise
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r127 import feed
from r126.results.sol_2.api import window
from r127.results.astra.api import examples
from r127.results.astra import stats
from r127.results.astra.chapter import section


INCLUDE = ("history", "funds", "early")
LAYERS = (stats.DENOM, *feed.NAMES, stats.ANY)


def schedule(asof, days, sessions):
    if not isinstance(asof, str) or not feed.FIRST <= asof <= feed.LAST:
        raise ValueError(f"{asof} - вне дат решений")
    span = window(asof, days, sessions)
    pairs = span["pairs"]
    if len({p["start"] for p in pairs}) != 60 or pairs[-1]["end"] >= asof:
        raise ValueError(f"{asof} - нужны 60 разных завершенных пар")
    return span


def _stream(pairs, sessions, root):
    """Физически читать только от первого старта до последнего конца"""
    frames = feed.frames(pairs[-1]["end"], root, include=INCLUDE, first=pairs[0]["start"])
    for spec, (previous, current) in zip(pairs, pairwise(frames), strict=True):
        s, e = spec["start"], spec["end"]
        left, right = bisect_right(sessions, s), bisect_right(sessions, e)
        if (previous["day"] != s or current["day"] != e or left < 253
                or spec["first_session"] != sessions[left-253] or right-left != spec["sessions"]
                or current["span"] != sessions[left-1:right]):
            raise ValueError(f"{s} - {e} - нарушен календарь")
        rows = examples(previous, current, sessions[:left])
        # Исходные поля и происхождение остаются в памяти, без новой сборки признаков
        additions = defaultdict(list)
        for extra in previous["extra"]:
            additions[extra["ticker"]].append(extra)
        for base in previous["base"]:
            rows[base["ticker"]]["feature_inputs"] = {
                "base": base, "extra": additions[base["ticker"]]
            }
        yield spec, rows


def batch(asof, root):
    """Итератор по 60 интервалам, для каждого пара границ и словарь всех строк"""
    sessions = feed.sessions(asof)
    spec = schedule(asof, feed.dates(asof), sessions)
    yield from _stream(spec["pairs"], sessions, root)


def lookup(asof, start, ticker, root) -> dict:
    """В памяти вернуть одну строку по точной метке из выбранного прошлого окна"""
    sessions = feed.sessions(asof)
    spec = schedule(asof, feed.dates(asof), sessions)
    selected = [p for p in spec["pairs"] if p["start"] == start]
    if not selected:
        raise ValueError(f"{start} - вне окна {asof}")
    (pair, rows), = _stream(selected, sessions, root)
    if ticker not in rows:
        raise ValueError(f"{start} - метки нет в исходном составе")
    return dict(asof=asof, ticker=ticker, **pair, **rows[ticker])


def _digest(rows):
    # Отпечаток фактической выдачи нужен только для сравнения в памяти
    return sha256(json.dumps(rows, sort_keys=True, allow_nan=False).encode()).digest()


def _roll(plan, current):
    keys = [(cohort, screen, v) for cohort in stats.COHORTS
            for screen in stats.SCREENS for v in LAYERS]
    empty = {k: sum(not m["counts"][k] for m in current) for k in keys}
    return dict(asof=plan["asof"], start=current[0]["start"], end=current[-1]["end"],
                first_session=current[0]["first_session"], signal_first=plan["signal_first_session"],
                counts=stats.add(m["counts"] for m in current), empty=empty)


def collect(root):
    days, sessions = feed.dates(feed.LAST), feed.sessions(feed.LAST)
    plans = [schedule(t, days[:i+1], sessions[:bisect_right(sessions, t)])
             for i, t in enumerate(days) if t >= feed.FIRST]
    pairs = plans[0]["pairs"] + [p["pairs"][-1] for p in plans[1:]]
    if len(plans) != 300 or len(pairs) != 359 or len(set(p["start"] for p in pairs)) != 359:
        raise ValueError("Размер календаря R127")
    prefix = {p["start"]: _digest(rows) for p, rows in batch(feed.FIRST, root)}
    months, windows = [], []
    for i, (pair, rows) in enumerate(_stream(pairs, sessions, root)):
        if i < 60 and prefix[pair["start"]] != _digest(rows):
            raise ValueError(f"{pair['start']} - прежняя строка изменилась после расширения")
        counts, reasons = stats.tally(rows, feed.NAMES)
        months.append(dict(**pair, counts=counts, reasons=reasons))
        if i >= 59:
            plan = plans[i-59]
            if pairs[i-59:i+1] != plan["pairs"]:
                raise ValueError(f"{plan['asof']} - ошибка переноса 60 пар")
            windows.append(_roll(plan, months[-60:]))
    return months, windows


def period_table(items, rolling):
    for m in items:
        period = dict(start=m["start"], end=m["end"], first_session=m["first_session"])
        if rolling:
            period.update(asof=m["asof"], signal_first=m["signal_first"])
        else:
            period.update(sessions=m["sessions"])
        counts = m["counts"]
        for v in LAYERS:
            row: dict = dict(**period, version=v, **stats.breakdown(counts, v))
            outgoing = stats.breakdown(counts, v, "LEAVING")
            row.update({"leaving_" + k: n for k, n in outgoing.items()})
            if rolling:
                for screen in stats.SCREENS:
                    row["empty_" + screen] = m["empty"]["ALL", screen, v]
            if v in feed.NAMES:
                sign = stats.signs(counts, v)
                row.update({k: sign[k] for k in ("negative", "zero", "positive", "lower", "upper")})
            else:
                row.update(dict.fromkeys(("negative", "zero", "positive", "lower", "upper")))
            yield row


def tables_for(months, windows):
    first = windows[0]["counts"]
    total = stats.add(m["counts"] for m in months)
    early = stats.add(m["counts"] for m in months[:38])
    periods = {"ALL_359": total, "EARLY_38": early, "FIRST_60": first}
    screens, cohorts = stats.SCREENS, stats.COHORTS
    reasons = stats.add(m["reasons"] for m in months)
    tables = {
        "months": list(period_table(months, False)),
        "s02_ceiling": [dict(start=m["start"], end=m["end"], **stats.s02_ceiling(m["counts"]))
                        for m in months],
        "windows": list(period_table(windows, True)),
        "availability": [stats.availability(months, windows, v, c, s)
                         for v in LAYERS for c in cohorts for s in screens],
        "loss": [stats.loss(months, windows, v, c, key)
                 for v in LAYERS for c in cohorts for key in (False, True)],
        "missing": [dict(period=p, cohort=c, version=v, **stats.breakdown(t, v, c))
                    for p, t in periods.items() for c in cohorts for v in LAYERS],
        "bounds": [dict(period=p, cohort=c, version=v, screen=s, **stats.signs(t, v, c, s))
                   for p, t in periods.items() for c in cohorts for v in feed.NAMES for s in screens],
        "exit_bias": [dict(period=p, **stats.exit_bias(t, v, s))
                      for p, t in periods.items() for v in (*feed.NAMES, stats.ANY) for s in screens],
        "signs": [dict(period=p, cohort=c, screen=s, left=stats.PAIR[0], right=stats.PAIR[1],
                       **stats.comparison(t, c, s))
                  for p, t in periods.items() for c in cohorts for s in screens],
        "reasons": [dict(version=v, reason=r, leaving=int(leaving), rows=n)
                    for (v, r, leaving), n in sorted(reasons.items())],
    }
    return total, tables


def analyze(root):
    months, windows = collect(root)
    total, tables = tables_for(months, windows)
    first = windows[0]
    control = lookup(feed.FIRST, first["start"], "AAPL", root)
    summary = {
        "scope": "US_INDEX_RETROSPECTIVE", "periods": len(months), "decisions": len(windows),
        "pairs_per_decision": 60, "versions": list(feed.NAMES),
        "first_signal": first["asof"], "last_signal": windows[-1]["asof"],
        "first_start": first["start"], "first_end": months[0]["end"],
        "first_last_end": first["end"], "last_end": windows[-1]["end"],
        "first_session": first["first_session"], "first_signal_session": first["signal_first"],
        "physical_prefix_equal": True, "prefix_through": first["end"],
        "first_control": {k: control[k] for k in ("ticker", "eight", "full", "identified",
                                                   "leaving", "end_status", "reasons")},
        "start": stats.breakdown(total, stats.DENOM),
        "any": stats.breakdown(total, stats.ANY),
        "first_any": stats.breakdown(first["counts"], stats.ANY),
        "leaving_any": stats.breakdown(total, stats.ANY, "LEAVING"),
        "bounds": {v: stats.signs(total, v) for v in feed.NAMES},
        "snapshot_s03": stats.comparison(total, "ALL", "members"),
        "full_id_windows60": {r["version"]: r["windows60"] for r in tables["availability"]
                              if r["cohort"] == "ALL" and r["screen"] == "full_id"},
        "s02": "NOT_SUPPLIED", "s02_ceiling": stats.s02_ceiling(total),
        "first_s02_ceiling": stats.s02_ceiling(first["counts"]),
        "strict_availability": "UNKNOWN",
        "total_holder_return": "UNKNOWN", "strict_admission": "STOP", "broad_market": "STOP",
        "training": "STOP", "trading": "STOP", "new_account_years": 0,
    }
    return summary, tables


def write(out, summary, tables):
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / (name + ".csv")).open("w", newline="", encoding="utf-8") as file:
            writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})
    (out / "section.md").write_text(section(summary, tables), encoding="utf-8")
    (out / "summary.json").write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
                                      encoding="utf-8")


def main(root, out, data):
    if root.resolve() / "research/hq_reviews/r127" != Path(__file__).resolve().parents[2]:
        raise ValueError("Корень R127")
    write(out, *analyze(data))


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))

"""Астра R126 - агрегаты на месячных срезах, без наблюдения будущих исходов"""

import csv
import json
import sys
from bisect import bisect_right
from collections import Counter
from hashlib import sha256
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r126 import feed
from r126.results.astra.api import FIELDS, assess
from r126.results.astra.chapter import section


# Глубина вместе с текущей сессией по определениям market_features.py
DEPTH = {
    "momentum_21": 22, "momentum_63": 64, "momentum_126": 127, "momentum_252": 253,
    "volatility_21_annualized": 22, "volatility_63_annualized": 64, "drawdown_252": 252,
    "rsi_14": 101, "relative_volume_20": 21, "parkinson_21_annualized": 21, "atr_14_pct": 64,
}
CLOSE = frozenset(FIELDS[:7])
WITH_RSI = frozenset(FIELDS[:8])
SCREENS = ("calendar253", "momentum252", "close7", "base8", "close8", "base11", "all11",
           "early253", "early_m252", "early_all11", "fund253", "fund_m252", "fund_all11")
WINDOW_COUNTS = ("members", *SCREENS, "lost", "added_all11")
INCLUDE = ("early", "funds")


def snapshot(frame, sessions):
    """Фиксировать знаменатель месяца до появления правого конца пары"""
    if tuple(DEPTH) != FIELDS:
        raise ValueError("Изменился состав полей R124")
    day = frame["day"]
    states = assess(frame, sessions)
    n = len(states)
    if not n:
        raise ValueError(f"{day} - пустой исходный состав")
    base = {r["ticker"]: r for r in frame["base"]}
    s = Counter()
    known, raw, gaps = Counter(), Counter(), Counter()
    digest = sha256()
    for ticker, row in states.items():
        fields = set(row["fields"])
        original = {k for k, v in base[ticker]["values"].items() if v is not None}
        raw.update(original)
        known.update(fields)
        momentum = "momentum_252" in fields
        s["calendar253"] += row["first_session"] is not None
        s["momentum252"] += momentum
        s["base8"] += WITH_RSI <= original
        s["base11"] += len(original) == 11
        s["close7"] += CLOSE <= fields
        s["close8"] += WITH_RSI <= fields
        s["all11"] += row["complete"]
        s["added_all11"] += row["complete"] and len(original) < 11
        if WITH_RSI <= fields:
            missing = tuple(k for k in FIELDS[8:] if k not in fields)
            gaps[missing] += 1
        for source in ("early", "fund"):
            key = source + "253"
            ok = row[key] is True
            s[key] += ok
            s[source + "_false"] += row[key] is False
            s[source + "_unknown"] += row[key] is None
            s[source + "_m252"] += ok and momentum
            s[source + "_all11"] += ok and row["complete"]
        # Сравнение префиксов по меткам и статусам, без цен и индикаторных значений
        digest.update(json.dumps([day, ticker, row], sort_keys=True).encode())
    s["lost"] = s["close8"] - s["all11"]
    first = sessions[-253] if len(sessions) >= 253 else None
    month = dict(day=day, first_session=first, members=n, **s)
    detail = []
    for field, depth in DEPTH.items():
        detail.append(dict(day=day, field=field, observations=depth, lag=depth-1,
                           start=sessions[-depth] if len(sessions) >= depth else None,
                           members=n, original=raw[field], added=known[field]-raw[field],
                           known=known[field], unknown=n-known[field]))
    reasons = [
        dict(day=day, close8=s["close8"], missing="+".join(group) or "NONE", rows=count)
        for group, count in sorted(gaps.items())
    ]
    return month, detail, reasons, digest.digest()


def _next(start, end):
    return int(start[:4]) * 12 + int(start[5:7]) + 1 == int(end[:4]) * 12 + int(end[5:7])


def window(history):
    """Только префикс через t включительно, исходы до t-1, признаки до t-2"""
    if len(history) != 62:
        raise ValueError("Нужны 60 стартов, последний конец и сигнал")
    for left, right in zip(history, history[1:]):
        if not _next(left["day"], right["day"]):
            raise ValueError(f"Месячный переход после {left['day']}")
    starts, signal = history[:-2], history[-1]
    result = dict(asof=signal["day"], first=starts[0]["day"], first_end=history[1]["day"],
                  last=starts[-1]["day"], last_end=history[-2]["day"],
                  first_session=starts[0]["first_session"], last_first_session=starts[-1]["first_session"],
                  signal_first_session=signal["first_session"], pairs=len(starts))
    for key in WINDOW_COUNTS:
        nums = [m[key] for m in starts]
        result.update({key + "_first": nums[0], key + "_last": nums[-1],
                       key + "_starts": sum(nums), key + "_min": min(nums),
                       key + "_signal": signal[key]})
    return result


def gates(windows):
    """Два точных критерия для каждого набора требований на 60 стартах и на сигнале"""
    output = []
    for key in SCREENS:
        for mode in ("NONEMPTY", "FULL"):
            valid = []
            for w in windows:
                if mode == "NONEMPTY":
                    accepted = min(w[key + "_min"], w[key + "_signal"]) > 0
                else:
                    # Каждый счетчик ограничен исходным составом соответствующей даты
                    accepted = (w[key + "_starts"] == w["members_starts"] and
                                w[key + "_signal"] == w["members_signal"])
                if accepted:
                    valid.append(w["asof"])
            output.append(dict(screen=key, rule=mode, windows=len(windows), passed=len(valid),
                               first=valid[0] if valid else "STOP",
                               first_decision="PASS" if windows[0]["asof"] in valid else "STOP"))
    return output


def scan(asof, data):
    days, sessions = feed.dates(asof), feed.sessions(asof)
    last = {s[:7]: s for s in sessions}
    stream = feed.frames(asof, data, include=INCLUDE)
    months, windows, fields, gaps, proofs = [], [], [], [], []
    for day, frame in zip(days, stream, strict=True):
        if frame["day"] != day or last.get(day[:7]) != day:
            raise ValueError(f"Календарь закрытия {day}")
        x, f, g, proof = snapshot(frame, sessions[:bisect_right(sessions, day)])
        months.append(x)
        fields.extend(f)
        gaps.extend(g)
        proofs.append(proof)
        if feed.FIRST <= day <= feed.LAST:
            windows.append(window(months[-62:]))
    return months, windows, fields, gaps, proofs


def aggregate(rows):
    return {key: sum(m[key] for m in rows) for key in rows[0] if key not in ("day", "first_session")}


def write_table(out, name, rows):
    with (out / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=rows[0], lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})


def analyze(data):
    prefix = scan(feed.FIRST, data)
    months, windows, fields, gaps, proofs = scan(feed.END, data)
    for partial, full in zip(prefix, (months, windows, fields, gaps, proofs), strict=True):
        if not partial or full[:len(partial)] != partial:
            raise ValueError("Зависимость от будущего на первом сигнале")
    if len(months) != 384 or len(windows) != 300 or windows[-1]["asof"] != feed.LAST:
        raise ValueError("Неполный календарь R126")
    first = windows[0]
    starts = [m for m in months if first["first"] <= m["day"] <= windows[-1]["last"]]
    signals = [m for m in months if feed.FIRST <= m["day"] <= feed.LAST]
    if len(starts) != 359 or len(signals) != 300:
        raise ValueError("Стартовые составы или сигналы")
    rules = gates(windows)
    first_starts = starts[:60]
    empty = [m["day"] for m in first_starts if not m["base11"]]
    groups = Counter()
    for r in gaps:
        if first["first"] <= r["day"] <= first["last"]:
            groups[r["missing"]] += r["rows"]
    summary = {
        "scope": "US_DATED_INDEX_RETROSPECTIVE",
        "frames": len(months), "decisions": len(windows), "unique_starts": len(starts),
        "pairs_per_window": 60, "prefix_through": feed.FIRST, "prefix_frames": len(prefix[0]),
        "prefix_equal": True, "all_frames": aggregate(months),
        "starts_once": aggregate(starts), "signals_once": aggregate(signals),
        "first_window": first, "last_signal": windows[-1]["asof"],
        "first_window_missing_among_close8": dict(sorted(groups.items())),
        "first_window_base11_empty": len(empty),
        "first_window_base11_last_empty": empty[-1] if empty else None,
        "first_window_min_day": min(first_starts, key=lambda x: x["all11"])["day"],
        "start_min_day": min(starts, key=lambda x: x["all11"])["day"],
        "minimum_all11_per_start": min(m["all11"] for m in starts),
        "minimum_all11_per_signal": min(m["all11"] for m in signals),
        "first_nonempty": {r["screen"]: r["first"] for r in rules if r["rule"] == "NONEMPTY"},
        "full_all11_windows": next(r["passed"] for r in rules
                                    if r["screen"] == "all11" and r["rule"] == "FULL"),
        "version_available_at": "UNKNOWN", "fund_identity": "UNKNOWN",
        "all_outcomes": "UNKNOWN", "training": "STOP", "trading": "STOP",
        "wide_universe": "STOP", "new_account_years": 0,
    }
    tables = {"months.csv": months, "fields.csv": fields, "gaps.csv": gaps,
              "windows.csv": windows, "gates.csv": rules}
    return summary, tables


def main(root, out, data):
    if (root.resolve() / "research/hq_reviews/r126") != Path(__file__).resolve().parents[2]:
        raise ValueError("Корень R126")
    summary, tables = analyze(data)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        write_table(out, name, rows)
    (out / "section.md").write_text(section(summary, tables), encoding="utf-8")
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )


if __name__ == "__main__":
    main(*map(Path, sys.argv[1:]))

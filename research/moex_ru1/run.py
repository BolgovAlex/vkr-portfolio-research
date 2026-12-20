"""RU1. Проверка долей по рублевым отметкам без сделок или подбора параметров"""

import argparse
import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import date
from decimal import Decimal
from fractions import Fraction as Q
from itertools import pairwise
from pathlib import Path
from statistics import median

HERE = Path(__file__).resolve().parent
PINS = json.loads((HERE / "inputs.json").read_bytes())
CANDIDATES = tuple(
    [
        "AFKS",
        "AFLT",
        "ALRS",
        "CBOM",
        "CHMF",
        "DSKY",
        "FEES",
        "GAZP",
        "GMKN",
        "HYDR",
        "IRAO",
        "LKOH",
        "LSRG",
        "MAGN",
        "MGNT",
        "MOEX",
        "MTSS",
        "NLMK",
        "NVTK",
        "PHOR",
        "PIKK",
        "PLZL",
        "ROSN",
        "RTKM",
        "SBER",
        "SNGS",
        "TATN",
        "UPRO",
        "VTBR",
    ]
)
PRICE = ("LEGALCLOSEPRICE", "CLOSE")
FIRST, LAST = "2019-10-01", "2021-12-31"
MONTHS = tuple(f"{y}-{m:02}" for y in (2020, 2021) for m in range(1, 13))
BASE, STRESS = Q(4, 5), Q(1, 10)
GUARD = BASE / (1 + (1 - BASE) * STRESS)
RULES = {"base": BASE, "buffer": GUARD}


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def source(root, name):
    path = root / name
    pin = PINS[name]
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1024**2), b""):
            h.update(chunk)
    check(path.stat().st_size == pin["bytes"] and h.hexdigest() == pin["sha256"], name)
    with path.open(encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


def positive(text):
    if not text:
        return None
    n = Decimal(text)
    return Q(n) if n.is_finite() and n > 0 else None


def decimal(x):
    return "" if x is None else format(Decimal(x.numerator) / Decimal(x.denominator), ".9f")


def selected(row):
    d = row["TRADEDATE"]
    if not FIRST <= d <= LAST or date.fromisoformat(d).isoformat() != d:
        return False
    return (row["BOARDID"], row["TRADINGSESSION"], row["CURRENCYID"]) == ("TQBR", "3", "SUR")


def load(root):
    mapping = {}
    for r in source(root, "security_descriptions.csv"):
        k = r["SECID"]
        if k not in CANDIDATES:
            continue
        check(
            k not in mapping
            and r["TYPE"] == "common_share"
            and r["ISIN"].startswith("RU")
            and len(r["ISIN"]) == 12,
            "идентификатор выпуска",
        )
        mapping[k] = r["ISIN"]
    check(len(mapping) == len(set(mapping.values())) == len(CANDIDATES) == 29, "справочник")
    dates, panel = set(), {}
    for row in source(root, "market_history.csv"):
        if not selected(row):
            continue
        d, k = row["TRADEDATE"], row["SECID"]
        dates.add(d)
        if k not in mapping:
            continue
        check((d, k) not in panel, "повтор даты и бумаги")
        liquid = positive(row["NUMTRADES"]) is not None and positive(row["VOLUME"]) is not None
        panel[d, k] = {field: positive(row[field]) if liquid else None for field in ("VALUE", *PRICE)}
    for k in mapping:
        check(any((d, k) in panel for d in dates if d.startswith("2019-12")), "нет декабрьского якоря")
    return sorted(dates), panel


def event_controls():
    groups = defaultdict(list)
    keys = set()
    for r in source(HERE.parents[1], "data/moex_event_cases/daily_main_board_observations.csv"):
        d = r["date"]
        if not "1900-01-01" <= d <= LAST:
            continue
        key = r["series_id"], d
        check(key not in keys and r["has_observed_trade_price"] in ("True", "False"), "дубль события")
        keys.add(key)
        groups[key[0]].append((d, r["ticker"], r["board"], r["has_observed_trade_price"] == "True"))
    check(set(groups) == {"URKA", "YUKO", "TNBP_RNHS"}, "контрольные серии")
    out = []
    for group, items in sorted(groups.items()):
        x = sorted(items)
        known = [t[0] for t in x if t[-1]]
        switches = [b[0] for a, b in pairwise(x) if a[1] != b[1]]
        boards = [b[0] for a, b in pairwise(x) if a[2] != b[2]]
        check(known and known[-1] < x[-1][0], "конец торгов")
        if group == "TNBP_RNHS":
            check(switches == ["2013-10-28"] and x[0][1] == "TNBP" and x[-1][1] == "RNHS", "смена тикера")
        out.append(
            {
                "series_id": group,
                "rows": len(x),
                "observed": len(known),
                "missing": len(x) - len(known),
                "last_observed": known[-1],
                "trailing_unknown": sum(t[0] > known[-1] for t in x),
                "ticker_changes": "|".join(switches),
                "board_changes": "|".join(boards),
                "final_cash": "UNKNOWN",
            }
        )
    return out


def basket(panel, lookback):
    check(len(lookback) == 20 and len(set(lookback)) == 20, "нужно 20 сессий")
    scores = {}
    for k in CANDIDATES:
        values = [panel.get((d, k), {}).get("VALUE") for d in lookback]
        if None in values:
            return []
        scores[k] = median(values)
    return sorted(scores, key=lambda k: (-scores[k], k))[:10]


def valuation(ratios, w):
    check(len(ratios) == 10 and min(ratios) > 0, "корзина")
    equity = w * sum(ratios) / 10
    nav = 1 - w + equity
    share = equity / nav
    single = w * max(ratios) / (10 * nav)
    return nav, share, single, int(share > BASE), int(single > Q(1, 10))


def evaluate(month, anchor, days, names, panel, field):
    def prices(d):
        return [panel.get((d, k), {}).get(field) for k in names]

    ref = prices(anchor)
    previous = ref
    out = []
    for d in days:
        cur = prices(d)
        ok = len(names) == 10 and None not in ref and None not in cur
        row = {
            "month": month,
            "field": field,
            "session": d,
            "status": "OK" if ok else "UNKNOWN",
            "inside_10pct": None,
            "jump_gt25": None,
        }
        if len(names) == 10 and None not in previous and None not in cur:
            row["jump_gt25"] = int(any(abs(x / y - 1) > Q(1, 4) for x, y in zip(cur, previous)))
        previous = cur
        if ok:
            ratios = [x / y for x, y in zip(cur, ref)]
            row["inside_10pct"] = int(all(abs(x - 1) <= STRESS for x in ratios))
        for mode, w in RULES.items():
            nav = stock = single = total = issue = breach = None
            if ok:
                nav, stock, single, total, issue = valuation(ratios, w)
                breach = max(total, issue)
                if mode == "buffer":
                    check(
                        breach <= row["base_any"] and not (row["inside_10pct"] and breach),
                        "нарушен инвариант",
                    )
            for key, x in (
                ("nav", nav),
                ("stock", stock),
                ("name", single),
                ("total", total),
                ("issue", issue),
                ("any", breach),
            ):
                row[mode + "_" + key] = x
        out.append(row)
    return out


def window(rows, mode):
    valid = [r for r in rows if r["status"] == "OK"]

    def value(r, k):
        return r[mode + "_" + k]

    def count(k):
        return sum(value(r, k) for r in valid)

    def excess(k, cap):
        return max([Q(0)] + [value(r, k) - cap for r in valid]) * 10000 if valid else None

    return {
        "known_days": len(valid),
        "missing_days": len(rows) - len(valid),
        "inside": sum(r["inside_10pct"] for r in valid),
        "outside": sum(1 - r["inside_10pct"] for r in valid),
        "outside_breach": sum((1 - r["inside_10pct"]) * value(r, "any") for r in valid),
        "jumps": sum(r["jump_gt25"] == 1 for r in rows),
        "first_breach": value(rows[0], "any"),
        "last_breach": value(rows[-1], "any"),
        "total_days": count("total"),
        "issue_days": count("issue"),
        "any_days": count("any"),
        "any_low": int(count("any") > 0),
        "any_high": int(count("any") > 0 or len(valid) < len(rows)),
        "peak_total_excess_bp": excess("stock", BASE),
        "peak_issue_excess_bp": excess("name", Q(1, 10)),
        "end_factor": value(rows[-1], "nav"),
    }


def summarize(windows):
    full = {
        m for m in MONTHS if all(windows[m, f, mode]["missing_days"] == 0 for f in PRICE for mode in RULES)
    }
    records = []
    for field in PRICE:
        for year in ("2020", "2021", "all"):
            months = [m for m in MONTHS if year == "all" or m.startswith(year)]
            common = [m for m in months if m in full]
            for mode in RULES:
                known = [windows[m, field, mode] for m in common]
                all_rows = [windows[m, field, mode] for m in months]

                def sums(k, sample=known):
                    return sum(r[k] for r in sample)

                def peak(k, sample=known):
                    return max((r[k] for r in sample), default=None)

                delta = [
                    (windows[m, field, "buffer"]["end_factor"] - windows[m, field, "base"]["end_factor"])
                    * 10000
                    for m in common
                ]
                changes = [(v["end_factor"] - 1) * 10000 for v in known]
                check(all(x["any_low"] <= x["any_high"] for x in all_rows), "неверные границы")
                records.append(
                    {
                        "field": field,
                        "period": year,
                        "mode": mode,
                        "windows": len(months),
                        "common": len(common),
                        "any_low": sum(x["any_low"] for x in all_rows),
                        "any_high": sum(x["any_high"] for x in all_rows),
                        "unknown_days": sum(x["missing_days"] for x in all_rows),
                        "common_days": sums("known_days"),
                        "first": sums("first_breach"),
                        "last": sums("last_breach"),
                        "any_months": sums("any_low"),
                        "total_months": sum(x["total_days"] > 0 for x in known),
                        "issue_months": sum(x["issue_days"] > 0 for x in known),
                        "any_days": sums("any_days"),
                        "total_days": sums("total_days"),
                        "issue_days": sums("issue_days"),
                        "inside": sums("inside"),
                        "outside": sums("outside"),
                        "inside_breach": sums("any_days") - sums("outside_breach"),
                        "outside_breach": sums("outside_breach"),
                        "jump_windows": sum(x["jumps"] > 0 for x in known),
                        "peak_total_excess_bp": peak("peak_total_excess_bp"),
                        "peak_issue_excess_bp": peak("peak_issue_excess_bp"),
                        "mean_end_change_bp": sum(changes) / len(changes) if changes else None,
                        "buffer_minus_base_bp": sum(delta) / len(delta) if delta else None,
                        "rising": sum(d < 0 for d in delta),
                        "falling": sum(d > 0 for d in delta),
                        "mean_delta_rising_bp": mean_sign(delta, -1),
                        "mean_delta_falling_bp": mean_sign(delta, 1),
                    }
                )
    return records


def mean_sign(data, sign):
    group = [x for x in data if x * sign > 0]
    return sum(group) / len(group) if group else None


def compute(root):
    dates, panel = load(root)
    schedule, windows, daily = [], {}, []
    for month in MONTHS:
        days = [d for d in dates if d.startswith(month)]
        check(days, "нет календаря месяца")
        i = dates.index(days[0]) - 1
        check(i >= 20, "нет разогрева")
        anchor = dates[i]
        lookback = dates[i - 20 : i]
        check(lookback[-1] < anchor < days[0], "порядок дат")
        names = basket(panel, lookback)
        schedule.append(
            {
                "month": month,
                "lookback_start": lookback[0],
                "lookback_end": lookback[-1],
                "anchor": anchor,
                "first": days[0],
                "last": days[-1],
                "sessions": len(days),
                "status": "OK" if names else "UNKNOWN",
                "ranked_names": "|".join(names),
            }
        )
        for f in PRICE:
            rows = evaluate(month, anchor, days, names, panel, f)
            daily.extend(rows)
            for mode in RULES:
                windows[month, f, mode] = window(rows, mode)
    monthly = [{"month": m, "field": f, "mode": mde, **v} for (m, f, mde), v in windows.items()]
    coverage = []
    for k in CANDIDATES:
        points = [panel.get((d, k), {}) for d in dates]
        coverage.append(
            {
                "ticker": k,
                "expected": len(dates),
                "seen": sum(bool(r) for r in points),
                "turnover_known": sum(bool(r.get("VALUE")) for r in points),
                "legal_known": sum(bool(r.get(PRICE[0])) for r in points),
                "close_known": sum(bool(r.get(PRICE[1])) for r in points),
                "different": sum(
                    bool(r.get(PRICE[0]) and r.get(PRICE[1]) and r[PRICE[0]] != r[PRICE[1]]) for r in points
                ),
                "selected": sum(k in s["ranked_names"].split("|") for s in schedule),
            }
        )
    return {
        "coverage": coverage,
        "schedule": schedule,
        "daily": daily,
        "windows": monthly,
        "summary": summarize(windows),
        "event_controls": event_controls(),
    }


def emit(name, rows, write):
    buf = io.StringIO()
    table = csv.DictWriter(buf, fieldnames=rows[0], lineterminator="\n")
    table.writeheader()
    for r in rows:
        table.writerow({k: decimal(v) if isinstance(v, Q) else v for k, v in r.items()})
    file = HERE / (name + ".csv")
    data = buf.getvalue().encode()
    if write:
        file.write_bytes(data)
    check(file.read_bytes() == data, name)
    print(file.name, len(rows), hashlib.sha256(data).hexdigest())


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("input_dir", type=Path)
    cli.add_argument("--write", action="store_true")
    args = cli.parse_args()
    for name, rows in compute(args.input_dir).items():
        emit(name, rows, args.write)

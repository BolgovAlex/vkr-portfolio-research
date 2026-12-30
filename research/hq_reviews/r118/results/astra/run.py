"""Статическая диагностика по единственной проекции wide.csv"""

import csv
import importlib.util
import json
import sys
from collections import Counter
from datetime import date
from fractions import Fraction
from pathlib import Path


def load(name):
    spec = importlib.util.spec_from_file_location(name, Path(__file__).with_name(name + ".py"))
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


api = load("api")
BASE = "d8077784ba7c6fcd84a0175c562d8498d0bb674c"
SOURCE = Path("research/hq_reviews/r118/shared/wide.csv")
HORIZONS = (25, 35, 40, 50)
PARTS = ("last_only", "last_no_ret", "prior_break")
INNER = ("p60", "p60_incomplete", "p60_no_positive", "p60_incomplete_positive", *PARTS)
P9 = ("p_features", "p_label", "missing", "low", "high", "end_price_cap")


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def month_name(i):
    return f"{1972 + i//12:04d}-{i%12+1:02d}"


def validate_calendar(rows):
    if len(rows) != 600:
        raise ValueError("Ожидается 600 месяцев R118")
    for i, row in enumerate(rows):
        if row["month"] != month_name(i):
            raise ValueError("Нарушена последовательность месяцев")
        signal = date.fromisoformat(row["signal"])
        end = date.fromisoformat(row["end"])
        if (signal.isoformat()[:7] != month_name(i-1) or end.isoformat()[:7] != month_name(i)
                or (i and row["signal"] != rows[i-1]["end"]) or not api.count(row, "sessions")):
            raise ValueError("Нарушена граница сигнала")


def month_facts(row):
    x = api.overlap(row)
    result = {k: row[k] for k in ("month", "signal", "end")}
    result.update({k: api.count(row, k) for k in ("p_features", "p_label", *INNER)})
    result.update(x)
    observed = result["p60"] is not None
    if any((result[k] is not None) != observed for k in PARTS):
        raise ValueError("Причины разрыва и наличие p60 не согласованы")
    if observed and sum(result[k] for k in PARTS) != x["p60_no_positive"]:
        raise ValueError("Не все причины отсутствия положительного конца учтены ровно один раз")
    # За пределами наблюдаемой p60 нельзя исключить разрыв только в последнюю сессию
    cap = x["high"]
    if observed and cap is not None:
        cap -= result["last_no_ret"] + result["prior_break"]
    result["end_price_cap"] = cap
    return result


def witness(row, facts):
    if facts["missing"] is None:
        return []
    result = []
    for side in ("low", "high"):
        endpoint = facts[side]
        allocation = api.partition(row, endpoint)
        for group, (bad, positive, good) in allocation.items():
            result.append(dict(month=row["month"], bound=side, x=endpoint, group=group,
                               no_positive=bad, incomplete_positive=positive, complete=good))
    return result


def window(months, t):
    """На сигнале t допускаются численности исходов только с t-61 до t-2"""
    current = months[t]
    indices = range(max(0, t-61), max(0, t-1))
    available = [i for i in indices if i >= 9 and months[i]["missing"] is not None]
    if any(months[i]["end"] >= current["signal"] for i in available):
        raise ValueError("Исход еще не завершен до сигнала")
    history = t >= 60 and current["p60"] is not None
    ready = history and len(available) == 60
    record = dict(month=current["month"], signal=current["signal"], p60_current=current["p60"],
                  observed_months=len(indices), usable_months=len(available),
                  status="FULL" if ready else "SHORT_HISTORY" if not history
                  else "SHORT_WINDOW",
                  first=months[available[0]]["month"] if available else None,
                  last=months[available[-1]]["month"] if available else None)
    for k in P9:
        record[k] = sum(months[i][k] for i in available) if ready else None
    known = [i for i in available if months[i]["p60"] is not None]
    record["p60_months"] = len(known) if ready else None
    for k in ("p60_no_positive", "last_only"):
        record["observed_" + k] = sum(months[i][k] for i in known) if ready and known else None
    return record


def weights(windows, years):
    start = len(windows) - 12*years
    signals = [t for t in range(start, len(windows)) if windows[t]["status"] == "FULL"]
    if not signals:
        raise ValueError("Нет полных окон")
    # Месяц s встречается на сигналах от s+2 до s+61 включительно
    counts = Counter(s for t in signals for s in range(t-61, t-1))
    if sum(counts.values()) != 60*len(signals):
        raise AssertionError("Не совпало число месяцев в окнах")
    return signals, counts


def level(months, years, signals, frequencies, unit):
    w = {i: (1 if unit == "PAIR" else f) for i, f in frequencies.items()}
    observed = [i for i in w if months[i]["p60"] is not None]
    unseen = [i for i in w if months[i]["p60"] is None]
    result = dict(years=years, unit=unit, planned=12*years, available=len(signals),
                  first_t=months[signals[0]]["month"], last_t=months[signals[-1]]["month"],
                  first_s=months[min(w)]["month"], last_s=months[max(w)]["month"],
                  months=len(w), p60_months=len(observed), total_weight=sum(w.values()))
    for k in P9:
        result[k] = sum(w[i]*months[i][k] for i in w)
    result["positive_low"] = result["missing"] - result["high"]
    result["positive_high"] = result["missing"] - result["low"]
    for k in INNER:
        result["observed_" + k] = sum(w[i]*months[i][k] for i in observed) if observed else None
    result["p60_status"] = "PARTIAL" if unseen else "FULL"
    result["outside_observation_high"] = sum(w[i]*months[i]["high"] for i in unseen)
    result["residual_floor"] = result["missing"] - result["end_price_cap"]
    for k in ("p60_no_positive", "last_only"):
        result[k] = None if unseen else result["observed_" + k]
    for k in ("low", "high", "end_price_cap", "observed_last_only"):
        result[k + "_share"] = (Fraction(result[k], result["missing"])
                                if result[k] is not None and result["missing"] else None)
    if result["missing"] != result["p_features"] - result["p_label"]:
        raise AssertionError("Несогласованное число неизвестных меток")
    return result


def horizon(months, windows, years):
    signals, freq = weights(windows, years)
    levels = [level(months, years, signals, freq, unit) for unit in ("PAIR", "USE")]
    for item in levels:
        item["windows_with_observed_last_only"] = sum(
            windows[t]["observed_last_only"] not in (0, None) for t in signals)
    for field in (*P9, "observed_last_only", "observed_p60_no_positive"):
        if sum(windows[t][field] for t in signals) != levels[1][field]:
            raise AssertionError("Сумма по сигналам расходится с суммой по весам")
    strata = []
    histogram = {}
    for weight in sorted(set(freq.values()), reverse=True):
        indices = [i for i in freq if freq[i] == weight]
        size = sum(months[i]["missing"] for i in indices)
        histogram[weight] = size
        strata.append(dict(years=years, weight=weight, months=len(indices),
                           first=months[min(indices)]["month"], last=months[max(indices)]["month"],
                           missing_pairs=size, missing_uses=weight*size))
    repairs = [dict(years=years, **api.minimum_repairs(histogram, pct)) for pct in (50, 80, 95)]
    return levels, strata, repairs, freq


def analyze(rows):
    validate_calendar(rows)
    months = [month_facts(r) for r in rows]
    windows = [window(months, t) for t in range(len(months))]
    examples = []
    for row, m in zip(rows, months):
        proof = witness(row, m)
        if row["month"] in ("1972-10", "1997-06"):
            examples.extend(proof)
    levels, strata, repairs = [], [], []
    for years in HORIZONS:
        stats, groups, solutions, freq = horizon(months, windows, years)
        levels.extend(stats)
        strata.extend(groups)
        repairs.extend(solutions)
        for i, m in enumerate(months):
            m[f"w{years}"] = freq[i]

    first = next(i for i, w in enumerate(windows) if w["status"] == "FULL")
    p9 = [m for m in months if m["missing"] is not None]
    planned = months[-300:]
    base = {k: sum(m[k] for m in planned) for k in INNER}
    summary = dict(source_sha=BASE, scope="US_DEVELOPMENT_R118_GROUPS_ONLY",
                   calendar=dict(first=months[0]["month"], last=months[-1]["month"],
                                 months=len(months), first_p9=p9[0]["month"],
                                 first_p60=next(m["month"] for m in months if m["p60"] is not None),
                                 first_window=windows[first], excluded=first,
                                 full_calendar_years=(len(months) - first)//12),
                   identification=dict(months=len(p9), exact=sum(m["low"] == m["high"] for m in p9),
                                       no_p60=sum(m["p60"] is None for m in p9),
                                       same_as_full=sum(m["p_features"] == api.count(r, "full")
                                                        for m, r in zip(months, rows))),
                   calendar_1997_2021_p60=base,
                   horizons=[dict(years=r["years"], available=r["available"],
                                  missing_pairs=levels[i-1]["missing"], missing_uses=r["missing"],
                                  no_positive_low=r["low"], no_positive_high=r["high"],
                                  p60_status=r["p60_status"],
                                  last_only_observed=r["observed_last_only"],
                                  end_price_cap=r["end_price_cap"], residual_floor=r["residual_floor"],
                                  minimum_pairs={str(x["percent"]): x["minimum"]
                                                 for x in repairs if x["years"] == r["years"]})
                             for i, r in enumerate(levels) if r["unit"] == "USE"],
                   limits=dict(trading="STOP", training="STOP", identity="UNKNOWN",
                               publication_time="UNKNOWN", actual_repair="UNKNOWN",
                               account_years_verified=0, market_25_years="UNKNOWN"))
    tables = dict(months=months, windows=windows, levels=levels, weights=strata,
                  repairs=repairs, witnesses=examples)
    return summary, tables


def write(root, out):
    summary, tables = analyze(read(root / SOURCE))
    out.mkdir(parents=True, exist_ok=True)
    for name, records in tables.items():
        with (out / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(records[0]), lineterminator="\n")
            writer.writeheader()
            for row in records:
                writer.writerow({k: "UNKNOWN" if v is None else v for k, v in row.items()})
    (out / "summary.json").write_text(
        json.dumps(summary, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
    (out / "section.md").write_text(load("chapter").render(summary, tables), encoding="utf-8")


if __name__ == "__main__":
    write(Path(sys.argv[1]), Path(sys.argv[2]))

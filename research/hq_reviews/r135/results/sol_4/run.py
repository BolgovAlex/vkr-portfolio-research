"""Один опыт Sol 4 и бессделочная передача прогнозов в общем календаре"""

import csv
import json
import re
import sys
from pathlib import Path
from time import perf_counter

import numpy as np
from threadpoolctl import threadpool_limits

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r135 import feed
from r135.results.sol_4.api import predict
from r135.results.sol_4.metrics import (
    MIN_DATES, SCHEMES, auc_summary, brier_summary, calibration, make_month, publish_calibration,
)
from r135.results.sol_4.report import section

BASE = "83f1a38d6a2699c9b5ccf9ce848569110f6f32f2"
SCOPE = ("signals", "ready", "strict_signals", "strict_ready", "strict_rank_ok", "strict_link_ok")
TABLES = {
    "brier": "brier.csv", "intervals": "brier_intervals.csv", "auc": "auc.csv",
    "calibration": "calibration.csv", "decomposition": "brier_decomposition.csv",
}


class Collector:
    def __init__(self):
        self.by_day = {}
        self.last = None
        self.fit_dates = 0
        self.seconds = 0.0

    def collect(self, s):
        self.last = s["day"]
        if self.last in self.by_day:
            raise ValueError("DUPLICATE_FORECAST_DATE")
        start = perf_counter()
        predictions = predict(s)
        if s["link_ok"]:
            self.fit_dates += 1
            self.seconds += perf_counter() - start
            scores = s["scores"]
            predictions = predictions | {
                name: -np.asarray(scores[name], dtype=float) for name in ("tenure", "logit")
            }
        self.by_day[self.last] = predictions
        return {}


def reason(error):
    detail = str(error)
    if re.fullmatch(r"[A-Z][A-Z_]{2,64}", detail):
        return detail
    return type(error).__name__


def read_full(data, collector):
    observed = {}
    scope = dict.fromkeys(SCOPE, 0)
    coverage = dict(ready_forecast=0, matched_labels=0, censored_dates=0, censored_rows=0, no_h_buy_dates=0)
    stops = []
    closes = (*feed.DAYS[1:], feed.prior.END)
    try:
        iterator = feed.walk(data, collector.collect)
        for day, close, row in zip(feed.DAYS, closes, iterator, strict=True):
            if (day, close) != (row["day"], row["end"]):
                raise ValueError("WALK_CALENDAR")
            scope["signals"] += 1
            scope["ready"] += int(row["ready"])
            if close <= feed.STRICT_END:
                scope["strict_signals"] += 1
                scope["strict_ready"] += int(row["ready"])
                scope["strict_rank_ok"] += int(row["rank_ok"])
                scope["strict_link_ok"] += int(row["link_ok"])
            if not row["link_ok"]:
                continue
            forecasts = collector.by_day[day]
            coverage["ready_forecast"] += 1
            if row["lost"] is None:
                if day != feed.DAYS[-1] or row["next_ready"] is not None:
                    raise ValueError("UNEXPECTED_MISSING_LINK_LABEL")
                coverage["censored_dates"] += 1
                coverage["censored_rows"] += len(forecasts["logit"])
                continue
            month = make_month(row, forecasts)
            observed[day] = month
            coverage["matched_labels"] += 1
            coverage["no_h_buy_dates"] += int(month.buy_weights is None)
    except (ValueError, KeyError, TypeError, OSError, EOFError) as error:
        stops.append({"day": collector.last, "reason": reason(error), "status": "STOP"})
    return scope, coverage, observed, stops


def match_prefix(full, prefix, days):
    if tuple(prefix) != tuple(days):
        raise ValueError("PREFIX_CALENDAR")
    comparisons = 0
    for day in days:
        keys = full[day].keys()
        if keys != prefix[day].keys() or any(
            not np.array_equal(full[day][name], prefix[day][name]) for name in keys
        ):
            raise ValueError("PREFIX_PREDICTIONS")
        comparisons += int(bool(keys))
    return comparisons


def check_prefix(data, collector):
    through = feed.STRICT_END
    days = feed.DAYS[:feed.DAYS.index(through) + 1]
    prefix = Collector()
    for _ in feed.walk(data, prefix.collect, through=through):
        pass
    matched = match_prefix(collector.by_day, prefix.by_day, days)
    return {
        "status": "OK", "through": through, "signals": len(days),
        "forecast_dates_identical": matched, "fit_dates_per_model": prefix.fit_dates,
        "forecast_values_identical": sum(len(values) for day in days for values in prefix.by_day[day].values()),
    }


def small_window(months):
    return any(
        0 < sum(
            m is not None and m.weights(weight) is not None and (sample == "all" or m.next_ready)
            for m in months
        ) < MIN_DATES
        for weight in SCHEMES for sample in ("all", "next_ready")
    )


def metrics(observed):
    months = tuple(observed.get(day) for day in feed.DAYS)
    n = feed.DAYS.index(feed.STRICT_END)
    windows = {"strict": months[:n], "late": months[n:], "full": months}
    hidden_full = any(small_window(windows[k]) for k in ("strict", "late"))
    tables = {key: [] for key in TABLES}
    for period, window in windows.items():
        hidden = period == "full" and hidden_full
        scores, intervals = brier_summary(period, window, hidden)
        cells, decomp = calibration(period, window, hidden)
        auc = auc_summary(window)
        late_auc = auc_summary(windows["late"]) if period == "full" else None
        if late_auc and 0 < late_auc["auc_days"] < MIN_DATES:
            for name in ("tenure", "vol_only", "age_vol", "logit"):
                auc[name] = None
            auc["status"] = "UNKNOWN"
        tables["brier"].extend(scores)
        tables["intervals"].extend(intervals)
        tables["calibration"].extend(cells)
        tables["decomposition"].extend(decomp)
        tables["auc"].append({"period": period, **auc})
    tables["calibration"] = publish_calibration(tables["calibration"])
    return tables


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def main(repo, output, data):
    if not (repo / "research/hq_reviews/r135/CONTRACT.md").is_file():
        raise ValueError("Нужен корень частичной копии R135")
    output.mkdir(parents=True, exist_ok=False)
    collector = Collector()
    started = perf_counter()
    with threadpool_limits(limits=1):
        scope, coverage, observed, stops = read_full(data, collector)
        full_seconds = perf_counter() - started
        prefix_start = perf_counter()
        prefix = {"status": "UNKNOWN"}
        if not stops:
            try:
                prefix = check_prefix(data, collector)
            except (ValueError, KeyError, TypeError, OSError, EOFError) as error:
                prefix = {"status": "STOP"}
                stops.append({"day": feed.STRICT_END, "reason": reason(error), "status": "STOP"})
        prefix_seconds = perf_counter() - prefix_start
        table_start = perf_counter()
        tables = metrics(observed)
        table_seconds = perf_counter() - table_start
    coverage["last_link_outcome"] = "UNKNOWN"
    summary = {
        "status": "STOP" if stops else "OK", "base_sha": BASE, "scope": scope, "coverage": coverage,
        "full_fit_dates_per_added_model": collector.fit_dates, "prefix_check": prefix,
        **tables, "stops": stops,
        "restrictions": {"new_orders": "STOP", "execution": "UNKNOWN", "independent_window": "UNKNOWN"},
    }
    text = json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
    (output / "summary.json").write_text(text + "\n", encoding="utf-8")
    (output / "section.md").write_text(section(summary), encoding="utf-8")
    for key, name in TABLES.items():
        write_csv(output / name, summary[key])
    print(json.dumps({
        "status": summary["status"], "scope": scope, "coverage": coverage,
        "fits_per_added_model": collector.fit_dates, "prefix_check": prefix,
        "seconds": {
            "full_stream": round(full_seconds, 4), "two_local_models": round(collector.seconds, 4),
            "prefix_replay": round(prefix_seconds, 4), "metrics": round(table_seconds, 4),
        },
    }, allow_nan=False))


if __name__ == "__main__":
    if len(sys.argv) != 4:
        raise SystemExit("Использование: run.py REPO NEW_OUTPUT R135_DATA")
    main(*(Path(value) for value in sys.argv[1:]))

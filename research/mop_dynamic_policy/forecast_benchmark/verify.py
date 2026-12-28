"""Пересчитать два контрольных прогноза квантилей S05 на данных разработки."""

import argparse
import hashlib
import json
import math
from pathlib import Path

import duckdb
import numpy as np


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
RELEASE = REPO / "research" / "stages/s03/feature_release"
FEATURES = RELEASE / "development_features.parquet"
LABELS = RELEASE / "development_labels.parquet"
SOURCE_REVISION = "a43f2ffb4b5dbd0b58579d40caa5de26c2abc0b9"
EXPECTED_SHA256 = {
    FEATURES: "f5dd6b7a54cd9a19d5a898c0f2cd4a5988a8d988433350893c3cae549947ed67",
    LABELS: "856de6a06b8754e8c4c2fe4fbabde91840867d9b7b61a83adcc00d71d8e97d9e",
    HERE / "PROTOCOL.md": "04b2e4cee720d4af2476dc230596527b725419f120cdf9e6a0f318f34cd5b53b",
}
WINDOW_DATES = 60
PERCENTILES = (5, 50, 95)
PROBABILITIES = np.array(PERCENTILES) / 100
QUANTILES = tuple(f"q{percentile:02d}" for percentile in PERCENTILES)
MODEL_NAMES = ("historical", "volatility_scaled")
METRICS = (
    *(f"pinball_{quantile}" for quantile in QUANTILES),
    *(f"below_{quantile}" for quantile in QUANTILES),
    "mean_q95_q05_width",
)


def load_panel():
    with duckdb.connect() as connection:
        connection.execute("SET TimeZone = 'UTC'")
        connection.read_parquet(str(FEATURES)).create_view("features")
        connection.read_parquet(str(LABELS)).create_view("labels")
        rows = connection.execute("""
            SELECT CAST(f.signal_date AS DATE),
                   coalesce(epoch_ns(l.available_at_utc), 0),
                   l.status IN ('observed_archive_proxy', 'observed_saved_snapshot_proxy'),
                   l.provider_adjusted_return_proxy,
                   f.volatility_21_annualized
            FROM features AS f
            JOIN labels AS l USING (signal_date, security_id)
            ORDER BY f.signal_date, f.security_id
        """).fetchall()
    dates, available, observed, outcomes, volatilities = zip(*rows)
    return (
        np.array(dates, dtype="datetime64[D]"),
        np.array(available, dtype=np.int64),
        np.array(observed, dtype=bool),
        np.array(outcomes, dtype=float),
        np.array(volatilities, dtype=float),
    )


def weighted_quantiles(values, weights, total_weight):
    ordered = np.argsort(values, kind="stable")
    quantiles = []
    cumulative = 0
    for index in ordered:
        cumulative += weights[index]
        # Целые массы сохраняют точное сравнение на границе эмпирического квантиля
        while cumulative * 100 >= PERCENTILES[len(quantiles)] * total_weight:
            quantiles.append(values[index])
            if len(quantiles) == len(PERCENTILES):
                return np.array(quantiles)
    raise ValueError("Недостаточная масса для расчета квантилей")


def control_forecasts(train_dates, train_outcomes, train_volatilities, test_volatilities):
    unique_dates, date_indexes, date_counts = np.unique(
        train_dates, return_inverse=True, return_counts=True
    )
    date_weight = math.lcm(*map(int, date_counts))
    weight_by_date = [date_weight // int(count) for count in date_counts]
    weights = [weight_by_date[index] for index in date_indexes]
    total_weight = date_weight * len(unique_dates)
    historical = weighted_quantiles(train_outcomes, weights, total_weight)
    standardized = weighted_quantiles(train_outcomes / train_volatilities, weights, total_weight)
    return {
        "historical": (historical, np.broadcast_to(historical, (len(test_volatilities), len(QUANTILES)))),
        "volatility_scaled": (standardized, test_volatilities[:, None] * standardized),
    }


def score(outcomes, forecasts):
    residuals = outcomes[:, None] - forecasts
    pinball = np.maximum(residuals * PROBABILITIES, residuals * (PROBABILITIES - 1))
    values = [
        *np.mean(pinball, axis=0),
        *np.mean(outcomes[:, None] < forecasts, axis=0),
        np.mean(forecasts[:, -1] - forecasts[:, 0]),
    ]
    return dict(zip(METRICS, map(float, values)))


def benchmark():
    hashes = {}
    for path, expected_hash in EXPECTED_SHA256.items():
        relative_path = str(path.relative_to(REPO))
        hashes[relative_path] = hashlib.sha256(path.read_bytes()).hexdigest()
        if hashes[relative_path] != expected_hash:
            raise ValueError(f"{relative_path} отличается от версии, зафиксированной до расчета")

    dates, available, observed, outcomes, volatilities = load_panel()
    eligible = observed & np.isfinite(outcomes) & np.isfinite(volatilities) & (volatilities > 0)
    if np.any(eligible & (available == 0)):
        raise ValueError("Для наблюдаемого исхода отсутствует время готовности")

    in_test_period = (dates >= np.datetime64("2018-01-01")) & (dates < np.datetime64("2022-01-01"))
    test_dates = np.unique(dates[in_test_period])
    by_date = []
    for date in test_dates:
        test = dates == date
        test_eligible = test & eligible
        date_receipt = {
            "signal_date": str(date),
            "panel_rows": int(np.count_nonzero(test)),
            "observed_rows": int(np.count_nonzero(test & observed)),
            "eligible_rows": int(np.count_nonzero(test_eligible)),
        }
        by_date.append(date_receipt)
        if not date_receipt["eligible_rows"]:
            continue

        cutoff = date.astype("datetime64[ns]").astype(np.int64)
        mature = eligible & (dates < date) & (available < cutoff)
        training_dates = np.unique(dates[mature])[-WINDOW_DATES:]
        if len(training_dates) != WINDOW_DATES:
            raise ValueError(f"{date}: менее {WINDOW_DATES} зрелых дат обучения")
        train = mature & (dates >= training_dates[0])
        date_receipt["training"] = {
            "first_date": str(training_dates[0]),
            "last_date": str(training_dates[-1]),
            "dates": len(training_dates),
            "rows": int(np.count_nonzero(train)),
            "last_label_available_at_utc": f"{np.datetime64(int(available[train].max()), 'ns')}Z",
        }
        forecasts = control_forecasts(
            dates[train], outcomes[train], volatilities[train], volatilities[test_eligible]
        )
        date_receipt["models"] = {
            name: {
                "training_quantiles": dict(zip(QUANTILES, training_quantiles.tolist())),
                **score(outcomes[test_eligible], predictions),
            }
            for name, (training_quantiles, predictions) in forecasts.items()
        }

    scored = [date for date in by_date if date["eligible_rows"]]
    return {
        "source_revision": SOURCE_REVISION,
        "sha256": hashes,
        "parameters": {
            "scope": "development",
            "evaluation_years": [2018, 2019, 2020, 2021],
            "training_dates": WINDOW_DATES,
            "label_cutoff": "strictly_before_signal_midnight_utc",
            "weights": "equal_dates_equal_issues_within_date",
            "quantiles": dict(zip(QUANTILES, PROBABILITIES.tolist())),
            "primary_metric": "pinball_q05",
        },
        "coverage": {
            "panel_dates": len(by_date),
            "scored_dates": len(scored),
            "dates_without_evaluable_labels": [
                date["signal_date"] for date in by_date if not date["eligible_rows"]
            ],
            **{
                field: sum(date[field] for date in by_date)
                for field in ("panel_rows", "observed_rows", "eligible_rows")
            },
        },
        "equal_date_metrics": {
            model: {
                metric: math.fsum(date["models"][model][metric] for date in scored) / len(scored)
                for metric in METRICS
            }
            for model in MODEL_NAMES
        },
        "by_date": by_date,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Сверить пересчет с квитанцией result.json")
    args = parser.parse_args()
    result = benchmark()
    if args.check:
        if result != json.loads((HERE / "result.json").read_text(encoding="utf-8")):
            parser.exit(1, "Пересчет прогноза расходится с result.json\n")
        print("Проверка контрольных прогнозов S05 пройдена")
    else:
        print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()

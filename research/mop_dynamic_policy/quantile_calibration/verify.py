"""Последовательная калибровка q05 бустинга на прогнозах S05."""

import argparse
import csv
import hashlib
import io
import json
import math
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import numpy as np

from research.mop_dynamic_policy.quantile_ml import verify as parent


HERE = Path(__file__).resolve().parent
RESULT = HERE / "result.json"
PROTOCOL_SHA256 = "a971be57530a9f317546ee0c2e743d53e7ede2ac1dcdd03e9729f98f399f80ff"
PARENT_RESULT_SHA256 = "9b5cfa8606be3a061bbfde057048b89d73e80b20a41356d445a729b0611ec949"
EVAL_START = np.datetime64("2019-01-01")
WINDOW = 12
LEVEL = 0.05
MODELS = ("historical", "raw", "calibrated")
METRICS = ("pinball_q05", "below_q05")
PAIRS = (("calibrated", "raw"), ("calibrated", "historical"), ("raw", "historical"))


@dataclass(frozen=True)
class ForecastPanel:
    dates: np.ndarray
    available_ns: np.ndarray
    observed: np.ndarray
    outcomes: np.ndarray
    history: np.ndarray
    raw: np.ndarray
    raw_q50: np.ndarray


def read_checked(path, expected_sha256):
    content = path.read_bytes()
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError(f"{path}: не совпал SHA-256 зафиксированного входа")
    return content


def load_forecasts(path, receipt):
    raw_csv = read_checked(path, receipt["transfer_csv"]["sha256"])
    reader = csv.DictReader(io.StringIO(raw_csv.decode("utf-8")))
    fields = [
        "signal_date", "security_id",
        *(f"{model}_{quantile}" for model in parent.TRANSFER_MODELS for quantile in parent.controls.QUANTILES),
    ]
    if reader.fieldnames != fields:
        raise ValueError("Столбцы выгрузки отличаются от опубликованной пары S05")
    rows = list(reader)
    panel = parent.load_panel()
    market = (
        np.all(np.isfinite(panel.features[:, :len(parent.MARKET)]), axis=1)
        & (panel.features[:, parent.VOLATILITY] > 0)
    )
    select = market & (panel.dates >= parent.EVAL_START)
    dates = panel.dates[select]
    keys = [(str(date), issue) for date, issue in zip(dates, panel.security_ids[select])]
    csv_keys = [(row["signal_date"], row["security_id"]) for row in rows]
    if csv_keys != keys or len(keys) != receipt["transfer_csv"]["rows"]:
        raise ValueError("Ключи выгрузки должны совпадать с упорядоченной поддержкой M")
    if len(set(csv_keys)) != len(csv_keys):
        raise ValueError("Повтор ключа в выгрузке")

    quantiles = np.array([
        [float(row[name]) for name in ("historical_q05", "boosting_market_q05", "boosting_market_q50")]
        for row in rows
    ])
    history, raw, raw_q50 = quantiles.T
    if not np.all(np.isfinite(quantiles)) or np.any(quantiles < -1) or np.any(raw > raw_q50):
        raise ValueError("Нарушена область значений исходных прогнозов")
    return ForecastPanel(
        dates, panel.available_ns[select], panel.observed[select], panel.outcomes[select], history, raw, raw_q50,
    )


def utc_string(epoch_ns):
    return f"{np.datetime64(int(epoch_ns), 'ns')}Z"


def calibration_offset(panel, signal):
    cutoff = parent.midnight_ns(signal)
    mature = (
        panel.observed & (panel.dates < signal)
        & (panel.available_ns > 0) & (panel.available_ns < cutoff)
    )
    dates = np.unique(panel.dates[mature])
    audit = {
        "mature_prior_forecast_dates": len(dates),
        "label_cutoff_utc": f"{signal}T00:00:00Z",
    }
    if len(dates) < WINDOW:
        return None, audit

    dates = dates[-WINDOW:]
    train = np.flatnonzero(mature & (panel.dates >= dates[0]))
    train_dates, counts = np.unique(panel.dates[train], return_counts=True)
    latest = panel.available_ns[train].max()
    if not np.array_equal(train_dates, dates) or train_dates[-1] >= signal or latest >= cutoff:
        raise ValueError(f"{signal}: окно нарушило отсечку зрелости")
    errors = panel.outcomes[train] - panel.raw[train]
    offset = float(parent.residual_quantiles(panel.dates[train], errors)[0])
    audit.update({
        "selected_prior_forecasts": {str(date): int(count) for date, count in zip(train_dates, counts)},
        "selected_rows": len(train),
        "last_label_available_at_utc": utc_string(latest),
    })
    return offset, audit


def score(outcomes, prediction):
    under = outcomes - prediction
    return {
        "pinball_q05": float(np.maximum(LEVEL * under, (LEVEL - 1) * under).mean()),
        "below_q05": float((under < 0).mean()),
    }


def evaluate(panel):
    dates = np.unique(panel.dates[panel.dates >= EVAL_START])
    expected_months = np.arange(EVAL_START, parent.DEV_END, dtype="datetime64[M]")
    if not np.array_equal(dates.astype("datetime64[M]"), expected_months):
        raise ValueError("Ожидается один целевой сигнал на месяц с 2019 по 2021 год")

    calibrated_digest = hashlib.sha256()
    by_date = []
    for signal in dates:
        offset, audit = calibration_offset(panel, signal)
        predict = np.flatnonzero(panel.dates == signal)
        observed = panel.observed[predict]
        row = {
            "signal_date": str(signal),
            "forecast_rows": len(predict),
            "rows_with_observed_outcome": int(observed.sum()),
            "rows_without_observed_outcome": int((~observed).sum()),
            "calibrated_rows": 0,
            "scored_rows": 0,
            "status": "insufficient_mature_forecast_dates",
            "offset_q05": offset,
            "calibration_window": audit,
            "models": None,
        }
        by_date.append(row)
        if offset is None:
            continue

        shifted = panel.raw[predict] + offset
        calibrated = np.maximum(shifted, -1)
        calibrated_digest.update(f"{signal}\n".encode())
        calibrated_digest.update(calibrated.astype("<f8").tobytes())
        row.update({
            "calibrated_rows": len(predict),
            "scored_rows": int(observed.sum()),
            "status": "scored" if np.any(observed) else "no_evaluable_outcomes",
            "clipped_key_rows": int((shifted < -1).sum()),
            "calibrated_q05_above_raw_q50_rows": int((calibrated > panel.raw_q50[predict]).sum()),
        })
        if np.any(observed):
            targets = panel.outcomes[predict][observed]
            row["models"] = {
                "historical": score(targets, panel.history[predict][observed]),
                "raw": score(targets, panel.raw[predict][observed]),
                "calibrated": score(targets, calibrated[observed]),
            }

    last = by_date[-1]
    if last["signal_date"] != "2021-12-31" or last["status"] != "no_evaluable_outcomes":
        raise ValueError("Нарушена граница наблюдаемости последнего сигнала")
    return by_date, calibrated_digest.hexdigest()


def paired_comparisons(scored):
    n_dates = len(scored)
    blocks = math.ceil(n_dates / parent.BLOCK_SIZE)
    rng = np.random.default_rng(parent.SEED)
    starts = rng.integers(n_dates, size=(parent.BOOTSTRAP_REPEATS, blocks, 1))
    indexes = (starts + np.arange(parent.BLOCK_SIZE)) % n_dates
    indexes = indexes.reshape(parent.BOOTSTRAP_REPEATS, -1)[:, :n_dates]
    pairs = []
    for candidate, control in PAIRS:
        effects = {}
        for metric in METRICS:
            delta = np.array([
                row["models"][candidate][metric] - row["models"][control][metric] for row in scored
            ])
            sample_means = delta[indexes].mean(axis=1)
            effects[metric] = {
                "mean_difference": float(delta.mean()),
                "percentile_95_interval": np.quantile(sample_means, [0.025, 0.975], method="linear").tolist(),
                "lower_value_dates": int((delta < 0).sum()),
            }
        pairs.append({
            "candidate": candidate,
            "control": control,
            "primary": (candidate, control) == PAIRS[0],
            "scored_dates": n_dates,
            "effects": effects,
        })
    return pairs


def run(path):
    protocol_file = HERE / "PROTOCOL.md"
    read_checked(protocol_file, PROTOCOL_SHA256)
    parent_receipt = json.loads(read_checked(parent.RESULT, PARENT_RESULT_SHA256))
    parent_file = Path(parent.__file__)
    parent_code_hash = parent_receipt["implementation_sha256"]
    read_checked(parent_file, parent_code_hash)
    input_hashes = parent.input_hashes()
    input_hashes.update({
        file.relative_to(parent.REPO).as_posix(): digest for file, digest in (
            (protocol_file, PROTOCOL_SHA256),
            (parent.RESULT, PARENT_RESULT_SHA256),
            (parent_file, parent_code_hash),
        )
    })
    installed = {name: version(name) for name in ("numpy", "duckdb")}
    if any(value != parent.VERSIONS[name] for name, value in installed.items()):
        raise ValueError(f"Версии NumPy и DuckDB должны совпадать с предыдущим S05: {installed}")

    panel = load_forecasts(path, parent_receipt)
    by_date, forecast_digest = evaluate(panel)
    scored = [row for row in by_date if row["scored_rows"]]
    if not scored:
        raise ValueError("Нет общих оцененных дат")
    result_metrics = {}
    for model in MODELS:
        metrics = {
            metric: math.fsum(row["models"][model][metric] for row in scored) / len(scored)
            for metric in METRICS
        }
        result_metrics[model] = {**metrics, "below_q05_minus_nominal": metrics["below_q05"] - LEVEL}

    calibrated_rows = sum(row["calibrated_rows"] for row in by_date)
    crosses_q50 = sum(row.get("calibrated_q05_above_raw_q50_rows", 0) for row in by_date)
    return {
        "source_revision": parent.controls.SOURCE_REVISION,
        "sha256": input_hashes,
        "implementation_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "versions": installed,
        "parent_forecast_csv": parent_receipt["transfer_csv"],
        "parameters": {
            "target_support": "M",
            "evaluation_start_inclusive": str(EVAL_START),
            "development_end_exclusive": str(parent.DEV_END),
            "prior_forecast_window_dates": WINDOW,
            "label_cutoff": "strictly_before_signal_midnight_utc",
            "quantile": LEVEL,
            "forecast_floor": -1,
            "bootstrap": {
                "block_dates": parent.BLOCK_SIZE,
                "repeats": parent.BOOTSTRAP_REPEATS,
                "seed": parent.SEED,
                "interval_level": 0.95,
            },
        },
        "coverage": {
            "target_dates": len(by_date),
            "calibrated_dates": sum(row["calibrated_rows"] > 0 for row in by_date),
            "scored_dates": len(scored),
            "calibrated_rows": calibrated_rows,
            "calibrated_q05_above_raw_q50_rows": crosses_q50,
            "calibrated_q05_above_raw_q50_rate": crosses_q50 / calibrated_rows,
            "dates_without_offset": [row["signal_date"] for row in by_date if row["offset_q05"] is None],
            "dates_without_evaluable_outcomes": [
                row["signal_date"] for row in by_date if not row["rows_with_observed_outcome"]
            ],
            **{name: sum(row.get(name, 0) for row in by_date) for name in (
                "forecast_rows", "rows_with_observed_outcome", "rows_without_observed_outcome",
                "scored_rows", "clipped_key_rows",
            )},
        },
        "calibrated_q05_float64_sha256": forecast_digest,
        "equal_date_metrics": result_metrics,
        "paired_comparisons": paired_comparisons(scored),
        "by_date": by_date,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", type=Path, required=True, help="опубликованная пара S05 в CSV")
    parser.add_argument("--check", action="store_true", help="сверить пересчет с result.json")
    args = parser.parse_args()
    receipt = json.dumps(run(args.predictions), ensure_ascii=False, indent=2, allow_nan=False)
    if args.check:
        if json.loads(receipt) != json.loads(RESULT.read_text()):
            raise SystemExit("Пересчет калибровки не совпал с result.json")
        print("Совпали окна зрелости, покрытие, метрики, интервалы и хеши калибровки")
    else:
        print(receipt)


if __name__ == "__main__":
    main()

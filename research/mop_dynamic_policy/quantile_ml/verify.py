"""Последовательная проверка месячных квантилей на панели разработки S03."""

import argparse
import csv
import hashlib
import io
import json
import math
import platform
from collections import Counter
from dataclasses import dataclass
from importlib.metadata import version
from pathlib import Path

import duckdb
import numpy as np
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.linear_model import Ridge
from threadpoolctl import threadpool_limits

from research.mop_dynamic_policy.forecast_benchmark import verify as controls


HERE = Path(__file__).resolve().parent
REPO = controls.REPO
RESULT = HERE / "result.json"
BASELINE = HERE.parent / "forecast_benchmark"
EVAL_START = np.datetime64("2018-01-01")
DEV_END = np.datetime64("2022-01-01")
MARKET = ("momentum_21", "volatility_21_annualized", "relative_volume_20", "atr_14_pct")
CFO = "reported_operating_cashflow_total_to_assets_end"
VOLATILITY = MARKET.index("volatility_21_annualized")
OBSERVED_STATUSES = ("observed_archive_proxy", "observed_saved_snapshot_proxy")
VERSIONS = {
    "duckdb": "2.0.1",
    "numpy": "2.5.5",
    "scikit-learn": "1.9.1",
    "scipy": "1.18.1",
    "threadpoolctl": "3.8.0",
}
EXPECTED_SHA256 = {
    HERE / "PROTOCOL.md": "8d81676376b04c75f50c0367350bcc7ff4199007902e876e252e1ccffab06221",
    BASELINE / "result.json": "ae99039675b6ecdc09b9de4f69226b4df0bc367b0953c4572a06bfef45b13912",
    BASELINE / "verify.py": "3a3bc8c42980fb617819786ae98dc00b45bb06e51a16cd89de29efb2010bb98f",
    controls.FEATURES: controls.EXPECTED_SHA256[controls.FEATURES],
    controls.LABELS: controls.EXPECTED_SHA256[controls.LABELS],
}
SEED = 20261209
BLOCK_SIZE = 6
BOOTSTRAP_REPEATS = 10_000
RIDGE_ALPHA = 10
BOOSTING_PARAMS = {
    "max_iter": 100,
    "max_leaf_nodes": 15,
    "min_samples_leaf": 60,
    "learning_rate": 0.05,
    "l2_regularization": 1.0,
    "early_stopping": False,
    "random_state": SEED,
}
SCORE_FIELDS = (*controls.METRICS, "interval_coverage_inclusive")
CONTROLS = ("historical", "volatility_scaled", "ridge_residuals")
TRANSFER_MODELS = ("historical", "boosting_market")


@dataclass(frozen=True)
class Panel:
    dates: np.ndarray
    security_ids: np.ndarray
    features: np.ndarray
    available_ns: np.ndarray
    statuses: np.ndarray
    outcomes: np.ndarray
    observed: np.ndarray


def input_hashes():
    hashes = {}
    baseline_receipt = json.loads((BASELINE / "result.json").read_text())
    for path, expected in EXPECTED_SHA256.items():
        relative = path.relative_to(REPO).as_posix()
        actual = hashlib.sha256(path.read_bytes()).hexdigest()
        if actual != expected:
            raise ValueError(f"{relative}: изменился зафиксированный SHA-256")
        if path in (controls.FEATURES, controls.LABELS) and actual != baseline_receipt["sha256"][relative]:
            raise ValueError(f"{relative}: SHA-256 не совпадает с квитанцией базового опыта")
        hashes[relative] = actual
    return hashes


def load_panel():
    with duckdb.connect(config={"threads": 1, "TimeZone": "UTC"}) as connection:
        feature_rows = connection.execute(
            f"""
            SELECT CAST(signal_date AS DATE), security_id, {", ".join((*MARKET, CFO))}
            FROM read_parquet(?)
            ORDER BY signal_date, security_id
            """,
            [str(controls.FEATURES)],
        ).fetchall()
        label_rows = connection.execute(
            """
            SELECT CAST(signal_date AS DATE), security_id, CAST(label_end_date AS DATE),
                   coalesce(epoch_ns(available_at_utc), 0), status, provider_adjusted_return_proxy
            FROM read_parquet(?)
            ORDER BY signal_date, security_id
            """,
            [str(controls.LABELS)],
        ).fetchall()

    keys = [row[:2] for row in feature_rows]
    if keys != [row[:2] for row in label_rows] or len(keys) != len(set(keys)):
        raise ValueError("Ключи признаков и меток должны совпадать и быть уникальны")
    if any(date is None or not security_id for date, security_id in keys):
        raise ValueError("Пропуск в ключе признаков")
    dates, security_ids = zip(*keys)
    dates = np.array(dates, dtype="datetime64[D]")
    if dates[-1] >= DEV_END:
        raise ValueError("Дата сигнала вне периода разработки")

    ends, available_ns, statuses, outcomes = zip(*(row[2:] for row in label_rows))
    ends = np.array(ends, dtype="datetime64[D]")
    available_ns = np.array(available_ns, dtype=np.int64)
    statuses = np.array(statuses, dtype=str)
    outcomes = np.array(outcomes, dtype=float)
    observed = np.isin(statuses, OBSERVED_STATUSES) & np.isfinite(outcomes)
    if np.any(ends[~np.isnat(ends)] >= DEV_END) or available_ns.max() >= midnight_ns(DEV_END):
        raise ValueError("Горизонт или время готовности метки вне периода разработки")
    if np.any(observed & (
        (available_ns == 0) | np.isnat(ends) | (ends <= dates)
        | (available_ns < ends.astype("datetime64[ns]").astype(np.int64))
    )):
        raise ValueError("Наблюдаемая метка имеет некорректный горизонт или время готовности")
    return Panel(
        dates, np.array(security_ids), np.array([row[2:] for row in feature_rows], dtype=float),
        available_ns, statuses, outcomes, observed,
    )


def midnight_ns(date):
    return int(date.astype("datetime64[ns]").astype(np.int64))


def find_window(panel, eligible, signal):
    cutoff = midnight_ns(signal)
    mature = eligible & (panel.dates < signal) & (panel.available_ns > 0) & (panel.available_ns < cutoff)
    dates = np.unique(panel.dates[mature])[-controls.WINDOW_DATES:]
    if len(dates) < controls.WINDOW_DATES:
        return None
    train = np.flatnonzero(mature & (panel.dates >= dates[0]))
    latest = int(panel.available_ns[train].max())
    if latest >= cutoff or dates[-1] >= signal or not np.all(panel.observed[train]):
        raise ValueError(f"{signal}: обнаружена незрелая метка")
    return train, {
        "first_signal": str(dates[0]),
        "last_signal": str(dates[-1]),
        "dates": len(dates),
        "rows": len(train),
        "label_cutoff_utc": f"{signal}T00:00:00Z",
        "last_label_available_at_utc": f"{np.datetime64(latest, 'ns')}Z",
    }


def ridge_prediction(train_x, train_y, predict_x, weights):
    center = np.average(train_x, axis=0, weights=weights)
    variance = np.average((train_x - center) ** 2, axis=0, weights=weights)
    variable = (np.ptp(train_x, axis=0) > 0) & (variance > 0)
    scale = np.sqrt(variance[variable])
    standardized_train = np.zeros_like(train_x)
    standardized_predict = np.zeros_like(predict_x)
    standardized_train[:, variable] = (train_x[:, variable] - center[variable]) / scale
    standardized_predict[:, variable] = (predict_x[:, variable] - center[variable]) / scale
    model = Ridge(alpha=RIDGE_ALPHA, fit_intercept=True)
    model.fit(standardized_train, train_y, sample_weight=weights)
    return model.predict(standardized_predict)


def residual_quantiles(dates, residuals):
    _, inverse, counts = np.unique(dates, return_inverse=True, return_counts=True)
    # Целые массы дают тот же эмпирический квантиль на границе, что у контролей
    date_mass = math.lcm(*map(int, counts))
    masses = [date_mass // int(count) for count in counts]
    return controls.weighted_quantiles(
        residuals, [masses[index] for index in inverse], date_mass * len(counts),
    )


def boosted_quantiles(train_x, train_y, predict_x, weights):
    columns = []
    for quantile in controls.PROBABILITIES:
        model = HistGradientBoostingRegressor(loss="quantile", quantile=quantile, **BOOSTING_PARAMS)
        model.fit(train_x, train_y, sample_weight=weights)
        columns.append(model.predict(predict_x))
    return np.column_stack(columns)


def evaluate_support(panel, support, support_name, eval_dates, transfer_csv):
    eligible = support & panel.observed
    market_x = panel.features[:, :len(MARKET)]
    ridge_means = np.full(len(panel.dates), np.nan)
    ridge_warmup_skips = []
    prior_ridge_fits = {}
    model_hashes = {}
    keys_digest = hashlib.sha256()
    by_date = []

    for signal in np.union1d(np.unique(panel.dates[support]), eval_dates):
        predict = np.flatnonzero((panel.dates == signal) & support)
        window = find_window(panel, eligible, signal)
        if signal < EVAL_START and window is None:
            ridge_warmup_skips.append(str(signal))
            continue
        if window is None or (signal >= EVAL_START and not len(predict)):
            raise ValueError(f"{support_name}/{signal}: нет окна обучения или ключей прогноза")
        train, audit = window
        _, inverse, counts = np.unique(panel.dates[train], return_inverse=True, return_counts=True)
        weights = len(train) / len(counts) / counts[inverse]
        if not np.allclose(np.bincount(inverse, weights=weights), len(train) / len(counts)):
            raise ValueError(f"{support_name}/{signal}: различаются массы дат обучения")
        y_train = panel.outcomes[train]
        ridge_means[predict] = ridge_prediction(market_x[train], y_train, market_x[predict], weights)
        if signal < EVAL_START:
            prior_ridge_fits[str(signal)] = audit
            continue

        residual_window = find_window(panel, eligible & np.isfinite(ridge_means), signal)
        if residual_window is None:
            raise ValueError(f"{support_name}/{signal}: менее 60 зрелых дат остатков Ridge")
        residual_train, residual_audit = residual_window
        ridge_quants = residual_quantiles(
            panel.dates[residual_train], panel.outcomes[residual_train] - ridge_means[residual_train],
        )
        historical = controls.control_forecasts(
            panel.dates[train], y_train, market_x[train, VOLATILITY], market_x[predict, VOLATILITY],
        )
        predictions = {model: values for model, (_, values) in historical.items()}
        predictions["ridge_residuals"] = ridge_means[predict, None] + ridge_quants
        predictions["boosting_market"] = boosted_quantiles(
            market_x[train], y_train, market_x[predict], weights,
        )
        if support_name == "F":
            predictions["boosting_market_cfo"] = boosted_quantiles(
                panel.features[train], y_train, panel.features[predict], weights,
            )

        # Количество прогнозов определяется только по признакам. Метки используются для оценки ниже
        scored = panel.observed[predict]
        excluded_status = Counter(panel.statuses[predict][~scored].tolist())
        models = {}
        date_key = str(signal)
        key_batch = json.dumps([date_key, panel.security_ids[predict].tolist()], separators=(",", ":"))
        keys_digest.update(f"{key_batch}\n".encode())
        for model, raw in predictions.items():
            orders = np.any(raw[:, :-1] > raw[:, 1:], axis=1)
            if np.any(orders) and model not in ("boosting_market", "boosting_market_cfo"):
                raise ValueError(f"{support_name}/{signal}/{model}: пересеклись контрольные квантили")
            forecast = np.maximum(np.sort(raw, axis=1), -1)
            if not np.all(np.isfinite(forecast)):
                raise ValueError(f"{support_name}/{signal}/{model}: неконечные прогнозы")
            predictions[model] = forecast

            digest = model_hashes.setdefault(model, hashlib.sha256())
            digest.update(f"{date_key}\n".encode())
            digest.update(forecast.astype("<f8").tobytes())
            score = None
            if np.any(scored):
                actual = panel.outcomes[predict][scored]
                quants = forecast[scored]
                score = {
                    **controls.score(actual, quants),
                    "interval_coverage_inclusive": float(np.mean(
                        (quants[:, 0] <= actual) & (actual <= quants[:, -1])
                    )),
                }
            models[model] = {
                "crossings_before_sort": int(orders.sum()),
                "clipped_key_rows": int(np.any(raw < -1, axis=1).sum()),
                "forecast_mean_interval_width": float(np.mean(forecast[:, -1] - forecast[:, 0])),
                "scored_metrics": score,
            }

        if support_name == "M":
            for issue, historical_q, boosted_q in zip(
                panel.security_ids[predict], *(predictions[name] for name in TRANSFER_MODELS),
            ):
                transfer_csv.writerow([date_key, issue, *historical_q.tolist(), *boosted_q.tolist()])

        by_date.append({
            "signal_date": date_key,
            "feature_rows": int(np.count_nonzero(panel.dates == signal)),
            "forecast_rows": len(predict),
            "scored_rows": int(scored.sum()),
            "excluded_label_rows": int((~scored).sum()),
            "excluded_by_label_status": dict(sorted(excluded_status.items())),
            "training": audit,
            "ridge_residual_training": residual_audit,
            "models": models,
        })

    scored_dates = [row for row in by_date if row["scored_rows"]]
    forecast_rows = sum(row["forecast_rows"] for row in by_date)
    if not scored_dates or len(by_date) != len(eval_dates):
        raise ValueError(f"{support_name}: нарушено покрытие оценочных дат")

    summary = {}
    for model in model_hashes:
        crossings = sum(row["models"][model]["crossings_before_sort"] for row in by_date)
        summary[model] = {
            "equal_date_scored_metrics": {
                field: math.fsum(row["models"][model]["scored_metrics"][field] for row in scored_dates)
                / len(scored_dates)
                for field in SCORE_FIELDS
            },
            "crossings_before_sort": crossings,
            "crossing_rate_per_forecast_row": crossings / forecast_rows,
            "clipped_key_rows": sum(row["models"][model]["clipped_key_rows"] for row in by_date),
            "forecast_float64_sha256": model_hashes[model].hexdigest(),
        }

    return {
        "coverage": {
            "evaluation_dates": len(by_date),
            "forecast_dates": sum(row["forecast_rows"] > 0 for row in by_date),
            "scored_dates": len(scored_dates),
            "dates_without_evaluable_labels": [
                row["signal_date"] for row in by_date if not row["scored_rows"]
            ],
            "dates_with_excluded_labels": [
                row["signal_date"] for row in by_date if row["excluded_label_rows"]
            ],
            **{
                field: sum(row[field] for row in by_date)
                for field in ("feature_rows", "forecast_rows", "scored_rows", "excluded_label_rows")
            },
        },
        "forecast_keys_sha256": keys_digest.hexdigest(),
        "ridge_warmup_dates_without_60_training_dates": ridge_warmup_skips,
        "ridge_fits_before_evaluation": prior_ridge_fits,
        "models": summary,
        "by_date": by_date,
    }


def paired_contrast(by_date, candidate, control, primary):
    differences = np.array([
        row["models"][candidate]["scored_metrics"]["pinball_q05"]
        - row["models"][control]["scored_metrics"]["pinball_q05"]
        for row in by_date if row["scored_rows"]
    ])
    blocks = math.ceil(len(differences) / BLOCK_SIZE)
    rng = np.random.default_rng(SEED)
    starts = rng.integers(len(differences), size=(BOOTSTRAP_REPEATS, blocks, 1))
    indexes = ((starts + np.arange(BLOCK_SIZE)) % len(differences)).reshape(BOOTSTRAP_REPEATS, -1)
    means = differences[indexes[:, :len(differences)]].mean(axis=1)
    interval = np.quantile(means, [0.025, 0.975], method="linear")
    return {
        "candidate": candidate,
        "control": control,
        "primary": primary,
        "scored_dates": len(differences),
        "lower_error_dates": int(np.count_nonzero(differences < 0)),
        "equal_error_dates": int(np.count_nonzero(differences == 0)),
        "mean_pinball_q05_difference": float(np.mean(differences)),
        "percentile_95_interval": interval.tolist(),
    }


def run():
    hashes = input_hashes()
    installed = {package: version(package) for package in VERSIONS}
    if installed != VERSIONS or platform.python_version_tuple()[:2] != ("3", "12"):
        raise ValueError(f"Используйте Python 3.12 и версии {VERSIONS}, установлены {installed}")
    panel = load_panel()
    market = np.all(np.isfinite(panel.features[:, :len(MARKET)]), axis=1)
    market &= panel.features[:, VOLATILITY] > 0
    fundamental = market & np.isfinite(panel.features[:, -1])
    eval_dates = np.unique(panel.dates[panel.dates >= EVAL_START])
    expected_months = np.arange(EVAL_START, DEV_END, dtype="datetime64[M]")
    if not np.array_equal(eval_dates.astype("datetime64[M]"), expected_months):
        raise ValueError("Ожидается один сигнал на каждый месяц 2018-2021")

    transfer = io.StringIO(newline="")
    writer = csv.writer(transfer, lineterminator="\n")
    writer.writerow(["signal_date", "security_id", *(
        f"{model}_{quantile}" for model in TRANSFER_MODELS for quantile in controls.QUANTILES
    )])
    with threadpool_limits(limits=1):
        supports = {
            "M": evaluate_support(panel, market, "M", eval_dates, writer),
            "F": evaluate_support(panel, fundamental, "F", eval_dates, writer),
        }
    for support_name, support in supports.items():
        by_date = support["by_date"]
        if by_date[-1]["signal_date"] != "2021-12-31" or by_date[-1]["scored_rows"]:
            raise ValueError(f"{support_name}: нарушена граница наблюдаемости последнего сигнала")
        support["paired_pinball_q05"] = [
            paired_contrast(by_date, "boosting_market", control, support_name == "M" and control == "historical")
            for control in CONTROLS
        ]
        if support_name == "F":
            support["paired_pinball_q05"].append(
                paired_contrast(by_date, "boosting_market_cfo", "boosting_market", True)
            )

    export = transfer.getvalue().encode("utf-8")
    return {
        "source_revision": controls.SOURCE_REVISION,
        "sha256": hashes,
        "implementation_sha256": hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        "versions": {"python": platform.python_version(), **installed},
        "parameters": {
            "data_scope": "S03 development artifacts only",
            "observed_label_statuses": OBSERVED_STATUSES,
            "market_fields": MARKET,
            "additional_fundamental_field": CFO,
            "evaluation_start_inclusive": str(EVAL_START),
            "development_end_exclusive": str(DEV_END),
            "training_dates": controls.WINDOW_DATES,
            "label_cutoff": "strictly_before_signal_midnight_utc",
            "weights": "equal_date_mass_equal_issue_weight_within_date_mean_weight_one",
            "quantiles": dict(zip(controls.QUANTILES, controls.PROBABILITIES.tolist())),
            "forecast_floor": -1,
            "threadpool_limit": 1,
            "ridge_alpha": RIDGE_ALPHA,
            "boosting": {"loss": "quantile", **BOOSTING_PARAMS},
            "paired_circular_bootstrap": {
                "block_dates": BLOCK_SIZE, "repeats": BOOTSTRAP_REPEATS, "seed": SEED, "interval_level": 0.95,
            },
        },
        "inputs": {
            "rows_with_unique_aligned_keys": len(panel.dates),
            "dates": len(np.unique(panel.dates)),
            "first_signal": str(panel.dates[0]),
            "last_signal": str(panel.dates[-1]),
            "last_labels_available_at_utc": f"{np.datetime64(int(panel.available_ns.max()), 'ns')}Z",
        },
        "transfer_csv": {
            "support": "M",
            "models": TRANSFER_MODELS,
            "rows": supports["M"]["coverage"]["forecast_rows"],
            "sha256": hashlib.sha256(export).hexdigest(),
        },
        "supports": supports,
    }, export


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="сверить пересчет с result.json")
    parser.add_argument("--predictions", type=Path, help="выгрузить CSV для истории и бустинга на M")
    args = parser.parse_args()
    if args.predictions and args.predictions.resolve() == RESULT:
        parser.error("--predictions не может перезаписать result.json")

    result, export = run()
    receipt = json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False)
    if args.check:
        if json.loads(receipt) != json.loads(RESULT.read_text()):
            raise SystemExit("Пересчет не совпал с result.json")
    else:
        print(receipt)
    if args.predictions:
        args.predictions.write_bytes(export)
    if args.check:
        print("Совпали квитанция, метрики, окна зрелости и хеши прогнозов")


if __name__ == "__main__":
    main()

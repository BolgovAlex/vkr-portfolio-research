"""Reconstruct folds, linear forecasts and paired rank statistics without fitting."""

import argparse
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.stats import rankdata, spearmanr

ROOT = Path(__file__).resolve().parents[2]
REPORT = ROOT / "research/stages/s05/next"
KEYS = ["security_id", "source_symbol", "signal_date"]


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def file_hash(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def key_hash(data):
    return hashlib.sha256(data[KEYS].sort_values(KEYS).to_csv(index=False, lineterminator="\n").encode()).hexdigest()


def require(condition, description):
    if not condition:
        raise ValueError(description)


def ranks(values):
    observed = values.count()
    if not observed:
        return np.zeros(len(values))
    result = (rankdata(values, nan_policy="omit") - 0.5) / observed - 0.5
    return np.where(np.isnan(result), 0.0, result)


def scored_inputs(data, predictors):
    rows = []
    for _, month in data.groupby("signal_date"):
        transformed = month[KEYS].copy()
        for predictor in predictors:
            transformed[predictor] = ranks(month[predictor])
        rows.append(transformed)
    return pd.concat(rows).set_index(KEYS)


def review_folds(joined, x, scores, attempts):
    max_stationarity = 0.0
    max_forecast_error = 0.0
    for year, forecast in scores.groupby(scores.signal_date.str[:4]):
        boundary = pd.Timestamp(forecast.fit_at_utc.unique().item())
        signal_at = pd.to_datetime(forecast.signal_at_utc, utc=True)
        require(signal_at.gt(boundary).all(), f"Prediction before fit in {year}")
        train = joined.loc[
            joined.label_observed
            & pd.to_datetime(joined.source_signal_at_utc, utc=True).lt(boundary)
            & pd.to_datetime(joined.label_end_date, utc=True).lt(boundary)
            & pd.to_datetime(joined.label_available_at_utc, utc=True).lt(boundary)
        ]
        require(not set(train.signal_date) & set(forecast.signal_date), f"Partial date split in {year}")
        past60 = sorted(train.signal_date.unique())[-60:]
        history = train[train.signal_date.isin(past60)]
        fallback = history.groupby("signal_date").y.mean().mean()
        averages = history.groupby("security_id").y.mean()
        historical = forecast.security_id.map(averages).fillna(fallback)
        expected_history = historical.groupby(forecast.signal_date).transform(ranks)
        np.testing.assert_allclose(forecast.historical, expected_history, atol=1e-14, rtol=0)
        score_x = forecast[KEYS].join(x, on=KEYS)
        cfo = "operating_cashflow_total_to_assets_end"
        np.testing.assert_allclose(forecast.reversal, -score_x.momentum_21, atol=1e-14, rtol=0)
        np.testing.assert_allclose(forecast.fixed_blend, (score_x[cfo] - score_x.momentum_21) / 2, atol=1e-14, rtol=0)
        target = train.groupby("signal_date").y.transform(ranks).to_numpy()
        sample_weight = len(train) / (train.signal_date.nunique() * train.groupby("signal_date").y.transform("size"))
        train_x = train[KEYS].join(x, on=KEYS)
        annual = [entry for entry in attempts if entry["base_fit_at_utc"] == boundary.isoformat()]
        require({entry["model"] for entry in annual} == {"ridge_market", "ridge_market_cfo"}, f"Incorrect model pair in {year}")
        for entry in annual:
            require(entry["status"] == "complete", f"Incomplete fit {year}")
            require(entry["training_key_sha256"] == key_hash(train), f"Wrong training rows {year}")
            require(entry["forecast_key_sha256"] == key_hash(forecast), f"Wrong forecast rows {year}")
            require(entry["training_rows"] == len(train) and entry["prediction_rows"] == len(forecast), f"Wrong row counts {year}")
            require(pd.Timestamp(entry["train_label_available_max_at_utc"]) < boundary, f"Late label {year}")
            fields = entry["predictors"]
            values = train_x[fields].to_numpy()
            coef = np.array([entry["coefficients"][field] for field in fields])
            predicted = score_x[fields].to_numpy() @ coef + entry["intercept"]
            max_forecast_error = max(max_forecast_error, np.max(np.abs(forecast[entry["model"]] - predicted)))
            res = values @ coef + entry["intercept"] - target
            weighted_res = res * sample_weight.to_numpy()
            errors = np.r_[values.T @ weighted_res + entry["alpha"] * coef, weighted_res.sum()] / len(train)
            max_stationarity = max(max_stationarity, np.max(np.abs(errors)))
    require(max_forecast_error < 1e-12, "Saved scores differ from saved model coefficients")
    require(max_stationarity < 1e-12, "Coefficients fail weighted ridge normal equations")
    return {"max_linear_score_error": max_forecast_error, "max_normal_equation_error_per_row": max_stationarity}


def review_metrics(cfg, out, scores, joined):
    combined = scores.merge(joined[KEYS + ["y", "label_observed", cfg["predictors"]["fundamental"]]], on=KEYS, validate="one_to_one")
    saved = pd.read_csv(out / "monthly.csv").set_index(["signal_date", "score"])
    controls = pd.read_csv(out / "contrasts.csv")
    matches = 0
    primary = {}
    for date, full in combined.groupby("signal_date"):
        used = full.loc[full.label_observed]
        matched = used.loc[used[cfg["predictors"]["fundamental"]].notna()]
        matches += len(matched)
        primary[date] = {}
        for name in ["historical", "fixed_blend", "reversal", "ridge_market", "ridge_market_cfo"]:
            row = saved.loc[(date, name)]
            require(row.signal_rows == len(full) and row.observed_rows == len(used), f"Wrong monthly support {date}")
            require(row.matched_cfo_rows == len(matched), f"Wrong CFO support {date}")
            scores_for_month = [spearmanr(part[name], part.y).statistic if len(part) > 1 else np.nan for part in (used, matched)]
            np.testing.assert_allclose(row[["rank_ic", "matched_cfo_rank_ic"]], scores_for_month, atol=1e-12, rtol=0)
            primary[date][name] = scores_for_month[0]
    values = pd.DataFrame(primary).T.dropna(how="all")
    b = cfg["evaluation"]["bootstrap"]
    n = len(values)
    rng = np.random.default_rng(cfg["seed"])
    offsets = np.arange(b["block_months"])
    samples = []
    for _ in range(b["replicates"]):
        draws = rng.integers(n, size=(n + len(offsets) - 1) // len(offsets))
        samples.append(np.concatenate([(start + offsets) % n for start in draws])[:n])
    bound = b["family_alpha"] / (2 * len(cfg["evaluation"]["primary_contrasts"]))
    for row in controls.itertuples(index=False):
        marginal = (values[row.candidate] - values[row.control]).to_numpy()
        actual = [marginal[draw].mean() for draw in samples]
        np.testing.assert_allclose(row.delta_rank_ic, marginal.mean(), atol=1e-12, rtol=0)
        np.testing.assert_allclose([row.lo, row.hi], np.quantile(actual, [bound, 1 - bound]), atol=1e-12, rtol=0)
    return {"monthly_rank_rows": len(saved), "paired_intervals": len(controls), "matched_cfo_outcomes": matches}


def verify(out):
    cfg = load(REPORT / "protocol.json")
    frozen = load(REPORT / "prefit.json")
    record = load(out / "run.json")
    require(frozen["protocol_sha256"] == file_hash(REPORT / "protocol.json"), "Changed protocol")
    require(record["prefit_sha256"] == file_hash(REPORT / "prefit.json"), "Changed prefit manifest")
    require(frozen["frozen_at_utc"] <= record["started_at"], "Freeze happened after fit")
    for inputs in [frozen["data_inputs"], frozen["code_and_imported_protocol"]]:
        for path, expected in inputs.items():
            require(file_hash(ROOT / path) == expected, f"Changed frozen input {path}")
    for output in record["outputs"]:
        path = out / output["path"]
        require(file_hash(path) == output["sha256"] and path.stat().st_size == output["bytes"], f"Changed output {path}")
    base = ROOT / "data/release_v1"
    data = pd.read_parquet(base / "integration/features.parquet")
    labels = pd.read_parquet(base / "integration/labels.parquet").rename(columns={"next_month_return_adjusted": "y"})
    calendar = pd.read_csv(base / "market_inputs/monthly_signals.csv")
    joined = data.merge(labels, on=KEYS, validate="one_to_one")
    joined["source_signal_at_utc"] = joined.signal_date.map(calendar.set_index("session_date").monthly_signal_at_utc)
    scores = pd.read_parquet(out / "scores.parquet")
    attempts = load(out / "attempts.json")
    require(len(attempts) == cfg["budget"]["total_fits"], "Wrong fit budget")
    expected = data[data.signal_date.str[:4].astype(int).between(2014, 2021)]
    require(len(expected) == len(scores) and key_hash(expected) == key_hash(scores), "Incomplete signal export")
    require(not set(scores.columns).intersection(labels.columns.difference(KEYS)), "Outcome leaked into exported scores")
    predictors = cfg["predictors"]["market"] + [cfg["predictors"]["fundamental"]]
    x = scored_inputs(data, predictors)
    result = {
        "status": "PASS", "new_fits": 0, "fits_checked": len(attempts), "signal_rows_checked": len(scores),
        **review_folds(joined, x, scores, attempts),
        **review_metrics(cfg, out, scores, joined),
    }
    dest = out.parent / f"{out.name}_verification.json"
    dest.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(result))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("run", type=Path)
    verify(parser.parse_args().run)

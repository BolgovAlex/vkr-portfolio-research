"""Prefreeze, fit and evaluate the v1 ranked-input comparison."""

import argparse
import json
import platform
import sys
import traceback
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow
import scipy
import sklearn
from sklearn.linear_model import Ridge

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "tools/model_v1"))
from common import KEYS, date_weights, dump, finish_run, load_context, make_fold, read, sha, utc_now

REPORT = ROOT / "research/stages/s05/next"
PROTOCOL = REPORT / "protocol.json"
PREFIT = REPORT / "prefit.json"
RUNS = ROOT / "runs/s05_next"
MODELS = ["ridge_market", "ridge_market_cfo"]
SCORES = ["historical", "fixed_blend", "reversal", *MODELS]
CODE = [
    "tools/s05_next/screen.py",
    "tools/s05_next/verify.py",
    "tools/model_v1/common.py",
    "research/studies/model_v1/protocol.json",
]


def centered_midrank(values, dates):
    by_date = values.groupby(dates)
    return (by_date.rank(method="average") - 0.5) / by_date.transform("count") - 0.5


def prepare():
    cfg = read(PROTOCOL)
    source = load_context()
    calendar = cfg["calendar"]
    years = range(calendar["evaluation_first_year"], calendar["last_year"] + 1)
    schedules = [entry for entry in source.schedule if entry["year"] in years]
    if [entry["year"] for entry in schedules] != list(years):
        raise ValueError("Unexpected fold schedule")
    if not all(entry["fit_at"].split("T")[1] == calendar["fit_time_utc"] + "+00:00" for entry in schedules):
        raise ValueError("Fit timestamps differ from the protocol")
    if not source.panel.signal_date.between(
        f'{calendar["training_first_year"]}-01-01', calendar["max_observed_label_end"]
    ).all():
        raise ValueError("Signal outside development scope")
    observed = source.panel.loc[source.panel.label_observed]
    if not observed.label_end_date.le(calendar["max_observed_label_end"]).all():
        raise ValueError("Observed outcome outside development scope")
    if not observed.label_available_at_utc.str[:10].le(calendar["max_observed_label_end"]).all():
        raise ValueError("Outcome availability outside development scope")
    if source.panel.duplicated(["security_id", "signal_date"]).any():
        raise ValueError("Repeated security within a signal")
    market = cfg["predictors"]["market"]
    cfo = cfg["predictors"]["fundamental"]
    if not set([*market, cfo]).issubset(source.predictors):
        raise ValueError("Requested field outside v1 predictor allowlist")
    if not np.isfinite(source.panel[market].to_numpy()).all():
        raise ValueError("Non-finite market field on admitted signals")
    ranked = source.panel[KEYS].copy()
    for field in [*market, cfo]:
        ranked[field] = centered_midrank(source.panel[field], source.panel.signal_date)
    ranked[cfo] = ranked[cfo].fillna(0.0)
    ranked["cfo_observed"] = source.panel[cfo].notna()
    folds = [make_fold(source, year) for year in years]
    if sum(len(fold.predict) for fold in folds) != calendar["expected_signal_rows"]:
        raise ValueError("Unexpected v1 prediction coverage")
    return cfg, source, ranked, folds


def manifest(source, folds):
    return {
        "protocol_sha256": sha(PROTOCOL),
        "data_inputs": source.hashes,
        "code_and_imported_protocol": {name: sha(ROOT / name) for name in CODE},
        "folds": [fold.audit for fold in folds],
    }


def freeze():
    cfg, source, _, folds = prepare()
    frozen = {
        "protocol_id": cfg["id"],
        "frozen_at_utc": utc_now(),
        "fits_before_freeze": 0,
        **manifest(source, folds),
    }
    with PREFIT.open("x", encoding="utf-8") as handle:
        json.dump(frozen, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    print(f"Frozen {cfg['id']} with {len(folds)} chronological folds.")


def new_run(cfg, source, folds):
    frozen = read(PREFIT)
    for field, actual in manifest(source, folds).items():
        if frozen[field] != actual:
            raise ValueError(f"Frozen input differs: {field}")
    RUNS.mkdir(parents=True, exist_ok=True)
    for attempt in range(1, 100):
        out = RUNS / f"run{attempt:02}"
        try:
            out.mkdir()
            break
        except FileExistsError:
            continue
    else:
        raise RuntimeError("Attempt numbering exhausted")
    record = read(ROOT / "research/contracts/experiment_template.json")
    record.update(
        run_id=out.name,
        status="started",
        question_id=cfg["id"],
        reason_for_run=cfg["question"],
        stage="development",
        protocol_id=cfg["id"],
        code_version_or_hash=frozen["code_and_imported_protocol"],
        input_hashes=frozen["data_inputs"],
        data_period=[cfg["calendar"]["training_first_year"], cfg["calendar"]["last_year"]],
        fit_label_cutoff="signal_at, label_end and label_available strictly before the annual fit",
        configuration=cfg,
        seed=cfg["seed"],
        started_at=utc_now(),
        versions={
            "python": platform.python_version(),
            **{package.__name__: package.__version__ for package in [np, pd, scipy, sklearn, pyarrow]},
        },
        prefit_sha256=sha(PREFIT),
    )
    dump(out / "run.json", record)
    return out


def historical_score(train, signal, window):
    monthly = train.groupby("signal_date").y.mean().tail(window)
    if len(monthly) != window:
        raise ValueError("Short historical window")
    observed = train.loc[train.signal_date.isin(monthly.index)]
    means = observed.groupby("security_id").y.mean()
    scores = signal.security_id.map(means).fillna(monthly.mean())
    return centered_midrank(scores, signal.signal_date)


def fit_scores(cfg, ranked, folds, out, attempts):
    market = cfg["predictors"]["market"]
    cfo = cfg["predictors"]["fundamental"]
    model_fields = dict(zip(MODELS, [market, [*market, cfo]]))
    rank_values = ranked.set_index(KEYS)
    parts = []
    for fold in folds:
        train = fold.train[KEYS + ["y"]].join(rank_values, on=KEYS, validate="one_to_one")
        signal = fold.predict[KEYS + ["signal_at_utc"]].join(rank_values, on=KEYS, validate="one_to_one")
        forecast = signal[KEYS + ["signal_at_utc"]].copy()
        forecast["fit_at_utc"] = fold.audit["base_fit_at_utc"]
        forecast["historical"] = historical_score(train, signal, cfg["controls"]["historical_window"])
        forecast["reversal"] = -signal["momentum_21"]
        forecast["fixed_blend"] = (forecast["reversal"] + signal[cfo]) / 2
        target = centered_midrank(train.y, train.signal_date)
        weights = date_weights(train)
        ridge = cfg["models"]["ridge"]
        alpha = ridge["alpha_per_training_row"] * len(train)
        for name, fields in model_fields.items():
            entry = {
                **fold.audit, "model": name, "predictors": fields,
                "alpha": alpha, "status": "started", "started_at": utc_now(),
                "train_cfo_observed": int(train.cfo_observed.sum()),
                "signal_cfo_observed": int(signal.cfo_observed.sum()),
            }
            attempts.append(entry)
            dump(out / "attempts.json", attempts)
            model = Ridge(alpha=alpha, solver=ridge["solver"], fit_intercept=ridge["fit_intercept"])
            model.fit(train[fields], target, sample_weight=weights)
            forecast[name] = model.predict(signal[fields])
            entry.update(
                status="complete", ended_at=utc_now(),
                intercept=float(model.intercept_),
                coefficients=dict(zip(fields, model.coef_.tolist())),
            )
            dump(out / "attempts.json", attempts)
        parts.append(forecast)
    result = pd.concat(parts, ignore_index=True)
    if result.duplicated(KEYS).any() or not np.isfinite(result[SCORES].to_numpy()).all():
        raise ValueError("Non-unique or non-finite forecasts")
    if len(attempts) != cfg["budget"]["total_fits"]:
        raise ValueError("Fit count outside the protocol")
    return result


def rank_ic(part, score):
    if len(part) < 2 or part[score].nunique() < 2 or part.y.nunique() < 2:
        return np.nan
    return part[score].rank().corr(part.y.rank())


def monthly_metrics(assessment):
    output = []
    for date, signals in assessment.groupby("signal_date", sort=True):
        observed = signals.loc[signals.label_observed]
        matched = observed.loc[observed.cfo_observed]
        for score in SCORES:
            ordered = signals.sort_values([score, "security_id", "source_symbol"])
            size = len(ordered) // 5
            low = ordered.head(size).y
            high = ordered.tail(size).y
            output.append({
                "signal_date": date, "score": score,
                "signal_rows": len(signals), "observed_rows": len(observed), "matched_cfo_rows": len(matched),
                "rank_ic": rank_ic(observed, score), "matched_cfo_rank_ic": rank_ic(matched, score),
                "tail_size": size, "top_observed": high.notna().sum(), "bottom_observed": low.notna().sum(),
                "top_minus_bottom": high.mean() - low.mean(),
            })
    return pd.DataFrame(output)


def summarize(monthly, blocks):
    scopes = {"overall": monthly}
    for first, last in blocks:
        years = monthly.signal_date.str[:4].astype(int)
        scopes[f"{first}-{last}"] = monthly.loc[years.between(first, last)]
    rows = []
    for label, scope in scopes.items():
        for name, group in scope.groupby("score", sort=False):
            rows.append({
                "scope": label, "score": name, "rank_ic": group.rank_ic.mean(),
                "rank_ic_dates": group.rank_ic.count(),
                "matched_cfo_rank_ic": group.matched_cfo_rank_ic.mean(),
                "matched_cfo_dates": group.matched_cfo_rank_ic.count(),
                "top_minus_bottom": group.top_minus_bottom.mean(),
                "top_bottom_dates": group.top_minus_bottom.count(),
                "top_observed": group.top_observed.sum(), "bottom_observed": group.bottom_observed.sum(),
            })
    return pd.DataFrame(rows)


def compare(cfg, monthly):
    settings = cfg["evaluation"]
    settings_boot = settings["bootstrap"]
    primary = settings["primary_contrasts"]
    block = settings_boot["block_months"]
    seed = cfg["seed"]
    main = monthly.pivot(index="signal_date", columns="score", values="rank_ic").dropna(how="all")
    matched = monthly.pivot(index="signal_date", columns="score", values="matched_cfo_rank_ic")
    count = len(main)
    if main.isna().any().any() or count != cfg["calendar"]["expected_observed_months"]:
        raise ValueError("Primary metrics must use identical dates")
    matched = matched.dropna(how="all")
    if matched.isna().any().any():
        raise ValueError("CFO matched metrics must use identical dates")
    rng = np.random.default_rng(seed)
    origins = rng.integers(0, count, size=(settings_boot["replicates"], (count + block - 1) // block))
    dates = ((origins[:, :, None] + np.arange(block)) % count).reshape(-1, origins.shape[1] * block)[:, :count]
    tail = settings_boot["family_alpha"] / (2 * len(primary))
    contrasts = []
    for left, right in primary:
        difference = main[left] - main[right]
        interval = np.quantile(difference.to_numpy()[dates].mean(axis=1), [tail, 1 - tail])
        row = {
            "candidate": left, "control": right, "dates": count,
            "delta_rank_ic": difference.mean(), "lo": interval[0], "hi": interval[1],
            "matched_cfo_dates": len(matched), "matched_cfo_delta_rank_ic": (matched[left] - matched[right]).mean(),
        }
        for first, last in cfg["calendar"]["stability_blocks"]:
            years = difference.index.str[:4].astype(int)
            row[f"delta_{first}_{last}"] = difference.loc[(years >= first) & (years <= last)].mean()
        contrasts.append(row)
    return pd.DataFrame(contrasts)


def decision(cfg, contrasts):
    controls = contrasts.set_index("control")
    gates = controls.loc[["historical", "fixed_blend"]]
    block_columns = [f"delta_{first}_{last}" for first, last in cfg["calendar"]["stability_blocks"]]
    main = (gates.lo > 0).all() and (gates[block_columns] > 0).all().all()
    exploratory = (gates.delta_rank_ic > 0).all()
    fundamental = controls.loc["ridge_market"]
    return {
        "transfer": "rank_candidate" if main else "exploratory_only" if exploratory else "no_candidate",
        "candidate_score": "ridge_market_cfo",
        "primary_portfolio_control": "historical",
        "strong_simple_rank_control": "fixed_blend",
        "confirmed_fundamental_increment": bool(fundamental.lo > 0 and fundamental.matched_cfo_delta_rank_ic > 0),
    }


def assess(cfg, source, ranked, forecasts, out):
    labels = source.panel[KEYS + ["y", "label_observed"]]
    match = ranked[KEYS + ["cfo_observed"]]
    assessment = forecasts.merge(labels, on=KEYS, validate="one_to_one").merge(match, on=KEYS, validate="one_to_one")
    coverage = {
        "signal_rows": len(assessment), "signal_months": assessment.signal_date.nunique(),
        "observed_rows": int(assessment.label_observed.sum()),
        "observed_months": assessment.loc[assessment.label_observed, "signal_date"].nunique(),
    }
    if len(assessment) != len(forecasts):
        raise ValueError("Lost forecast rows")
    for key, count in coverage.items():
        if count != cfg["calendar"][f"expected_{key}"]:
            raise ValueError(f"Unexpected coverage for {key}: {count}")
    coverage.update(
        missing_outcomes=int((~assessment.label_observed).sum()),
        matched_cfo_rows=int((assessment.label_observed & assessment.cfo_observed).sum()),
        observed_label_end_max=source.panel.loc[source.panel.label_observed, "label_end_date"].max(),
    )
    monthly = monthly_metrics(assessment)
    summary = summarize(monthly, cfg["calendar"]["stability_blocks"])
    contrasts = compare(cfg, monthly)
    monthly.to_csv(out / "monthly.csv", index=False)
    summary.to_csv(out / "summary.csv", index=False)
    contrasts.to_csv(out / "contrasts.csv", index=False)
    dump(out / "coverage.json", coverage)
    conclusion = decision(cfg, contrasts)
    dump(out / "decision.json", conclusion)
    return coverage, conclusion


def run():
    cfg, source, ranked, folds = prepare()
    out = new_run(cfg, source, folds)
    attempts = []
    try:
        forecasts = fit_scores(cfg, ranked, folds, out, attempts)
        forecasts.to_parquet(out / "scores.parquet", index=False)
        coverage, conclusion = assess(cfg, source, ranked, forecasts, out)
        finish_run(out, source, {"status": "complete", "metrics": {**coverage, **conclusion}})
        print(f"{out.name}: {len(attempts)} fits, {coverage['observed_rows']} outcomes, {conclusion['transfer']}")
    except Exception:
        error = traceback.format_exc()
        if attempts and attempts[-1]["status"] == "started":
            attempts[-1].update(status="failed", ended_at=utc_now(), error=error)
            dump(out / "attempts.json", attempts)
        finish_run(out, source, {"status": "failed", "errors": [error]})
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["freeze", "run"])
    if parser.parse_args().action == "freeze":
        freeze()
    else:
        run()

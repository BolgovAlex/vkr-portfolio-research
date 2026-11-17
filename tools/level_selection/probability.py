"""Annual event probabilities and a binary decomposition of mean return."""

import traceback
import warnings

import numpy as np
import pandas as pd
from sklearn.exceptions import ConvergenceWarning
from sklearn.linear_model import LogisticRegression

from shared import KEYS, context, date_weights, dump, finish, fold_for, start


def standardize(train, predict, columns, weights):
    training = train[columns].to_numpy(dtype=float)
    forecast = predict[columns].to_numpy(dtype=float)
    if not (np.isfinite(training).all() and np.isfinite(forecast).all()):
        raise ValueError("Non-finite logistic predictor")
    center = np.average(training, axis=0, weights=weights)
    scale = np.sqrt(np.average((training - center) ** 2, axis=0, weights=weights))
    scale[scale <= 1e-12] = 1.0
    return (training - center) / scale, (forecast - center) / scale, {
        "columns": columns, "center": center.tolist(), "scale": scale.tolist(),
    }


def history(train, months, threshold):
    dates = sorted(train.signal_date.unique())[-months:]
    if len(dates) != months:
        raise ValueError(f"Expected {months} completed training signal dates")
    sample = train.loc[train.signal_date.isin(dates)]
    weights = date_weights(sample)
    returns = sample.y.to_numpy(dtype=float)
    losses = returns <= threshold
    if not np.isfinite(returns).all() or np.unique(losses).size != 2:
        raise ValueError("Historical window requires finite returns and both outcome classes")
    prob = np.average(losses, weights=weights)
    mu_loss = np.average(returns[losses], weights=weights[losses])
    mu_other = np.average(returns[~losses], weights=weights[~losses])
    mean = np.average(returns, weights=weights)
    if not np.isclose(prob * mu_loss + (1 - prob) * mu_other, mean, rtol=0, atol=1e-12):
        raise ValueError("Historical conditional moments fail the total expectation identity")
    return {
        "first_date": dates[0], "last_date": dates[-1], "dates": dates,
        "rows": len(sample), "loss_rows": int(losses.sum()),
        "latest_label_available": str(sample.label_available_at_utc.max()),
        "latest_label_end": str(sample.label_end_date.max()),
        "prob_hist": prob, "mu_loss": mu_loss, "mu_other": mu_other, "mean": mean,
    }


def run(ctx, out):
    spec = ctx.config["probability"]
    threshold = spec["threshold"]
    attempts = []
    folds = []
    predictions = []
    try:
        for entry in ctx.schedule:
            year = entry["year"]
            fold = fold_for(ctx, year)
            train, predict = fold.train, fold.predict
            weights = date_weights(train)
            if not np.isfinite(train.y).all():
                raise ValueError("Non-finite complete training return")
            event = train.y.to_numpy(dtype=float) <= threshold
            if np.unique(event).size != 2:
                raise ValueError(f"Training set for {year} requires both outcome classes")
            baseline = history(train, spec["window"], threshold)
            audit = {**fold.audit, "historical_window": baseline}
            folds.append(audit)
            forecast = predict[KEYS].copy()
            forecast["prob_hist"] = baseline["prob_hist"]
            for variant in ("risk", "signals"):
                state = {
                    "year": year, "fit_at": entry["fit_at"], "model": f"prob_{variant}",
                    "status": "started", "settings": spec["logistic"],
                }
                attempts.append(state)
                dump(out / "attempts.json", attempts)
                try:
                    x, forecast_x, transform = standardize(
                        train, predict, spec["features"][variant], weights,
                    )
                    state["standardization"] = transform
                    model = LogisticRegression(**spec["logistic"])
                    with warnings.catch_warnings(record=True) as captured:
                        warnings.simplefilter("always", ConvergenceWarning)
                        model.fit(x, event, sample_weight=weights)
                    state.update({
                        "iterations": model.n_iter_.tolist(),
                        "intercept": model.intercept_.tolist(),
                        "coefficients": model.coef_.tolist(),
                        "warnings": [str(item.message) for item in captured],
                    })
                    if any(issubclass(item.category, ConvergenceWarning) for item in captured):
                        raise RuntimeError(f"Logistic convergence warning for {year} {variant}")
                    forecast[f"prob_{variant}"] = model.predict_proba(forecast_x)[:, 1]
                    state["status"] = "complete"
                except Exception as error:
                    state.update(status="failed", error=repr(error))
                    raise
                finally:
                    dump(out / "attempts.json", attempts)

            for variant in ("hist", "risk", "signals"):
                prob = forecast[f"prob_{variant}"]
                if prob.isna().any() or not prob.between(0, 1).all():
                    raise ValueError(f"Invalid predicted probability for {year} {variant}")
                forecast[f"exp_{variant}"] = (
                    prob * baseline["mu_loss"] + (1 - prob) * baseline["mu_other"]
                )
            predictions.append(forecast)
            dump(out / "folds.json", folds)

        result = pd.concat(predictions, ignore_index=True)
        if result.duplicated(KEYS).any():
            raise ValueError("Duplicate forecast keys")
        result.to_parquet(out / "predictions.parquet", index=False)
        finish(out, {"status": "complete", "fits": len(attempts), "prediction_rows": len(result)})
    except Exception:
        dump(out / "folds.json", folds)
        finish(out, {"status": "failed", "fits": len(attempts), "errors": [traceback.format_exc()]})
        raise


if __name__ == "__main__":
    ctx = context()
    run(ctx, start(ctx, "probability"))

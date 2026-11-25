"""Compare variance forecasts on dated admitted 80-stock research baskets."""

from argparse import ArgumentParser
from bisect import bisect_left, bisect_right
from hashlib import file_digest, sha256
import json
from pathlib import Path

import exchange_calendars as xcals
import numpy as np
import pandas as pd


OUT = Path(__file__).resolve().parent


def qlike(actual, estimate):
    ratio = actual / estimate
    assert ratio > 0 and np.isfinite(ratio)
    return float(ratio - np.log(ratio) - 1)


def sampled_interval(first, last, observed, differences):
    calendar_months = pd.period_range(first, last, freq="M")
    grid = np.full(len(calendar_months), np.nan)
    positions = calendar_months.get_indexer([pd.Period(r["date"], freq="M") for r in observed])
    assert (positions >= 0).all() and len(np.unique(positions)) == len(observed)
    grid[positions] = differences
    width = 6
    rng = np.random.default_rng(2605)
    chunks = rng.integers(0, len(grid), (4000, (len(grid) + width - 1) // width))
    positions = (chunks[:, :, None] + np.arange(width)) % len(grid)
    sampled = grid[positions.reshape(4000, -1)[:, :len(grid)]]
    assert np.isfinite(sampled).any(axis=1).all()
    means = np.nanmean(sampled, axis=1)
    return {"calendar_months": len(grid), "unobserved_calendar_months": int(np.isnan(grid).sum()),
            "interval": np.quantile(means, [.025, .975]).tolist()}


def run(root, specification):
    args = specification["windows"]
    files = [root / k for k in specification["inputs"]]
    for path, required in zip(files, specification["inputs"].values(), strict=True):
        with path.open("rb") as stream:
            assert file_digest(stream, "sha256").hexdigest() == required
    first = pd.Timestamp(args["first_month"])
    last = pd.Timestamp(args["last_available"])
    query = pd.Timestamp(args["query_start"])
    source = pd.read_parquet(files[0], columns=["date", "ticker", "adj_close"],
                             filters=[("date", ">=", query), ("date", "<=", last)])
    assert not source.duplicated(["date", "ticker"]).any()
    panel = source.pivot(index="date", columns="ticker", values="adj_close")
    calendar = xcals.get_calendar(args["calendar"], start=query, end=last)
    calendar = calendar.sessions.tz_localize(None)
    panel = panel.reindex(calendar)
    rows = pd.read_parquet(files[1], filters=[("signal_date", ">=", query), ("signal_date", "<=", last)])
    rows = rows[rows["membership_cohort"].eq("SPY")]
    for name in ("membership_available_at_utc", "ticker_known_at_utc", "cusip_known_at_utc"):
        assert (rows[name] <= rows.signal_at_utc).all()
    depth, steps = args["lookback_sessions"], args["horizon_sessions"]
    decay = .94 ** np.arange(depth - 1, -1, -1)
    decay /= decay.sum()
    identity = {}
    for ticker, panel_rows in rows.sort_values("signal_date").groupby("provider_ticker"):
        identity[ticker] = (panel_rows.signal_date.tolist(), panel_rows.security_id.tolist())

    def conflicting(ticker, key, left, right):
        stamps, identifiers = identity[ticker]
        begin, end = bisect_left(stamps, left), bisect_right(stamps, right)
        return any(value != key for value in identifiers[begin:end])

    details = []
    for day, cohort in rows[rows.signal_date.ge(first)].groupby("signal_date", sort=True):
        assert day in calendar
        index = calendar.get_loc(day)
        available = cohort.loc[cohort.provider_ticker.isin(panel.columns)].sort_values("security_id")
        available = available.drop_duplicates("provider_ticker", keep=False)
        history_conflict = [conflicting(t, k, calendar[index - depth], day)
                            for t, k in zip(available.provider_ticker, available.security_id, strict=True)]
        available = available.loc[~np.array(history_conflict, dtype=bool)]
        history = panel.iloc[index - depth:index + 1][available.provider_ticker]
        assert len(history) == depth + 1
        complete = np.isfinite(history).all() & history.gt(0).all()
        tickers = complete[complete].index[:args["basket_size"]]
        receipt = {"date": str(day.date()), "available": int(complete.sum()), "width": len(tickers),
                   "historical_ticker_conflicts": sum(history_conflict)}
        if len(tickers) < args["basket_size"] or index + steps >= len(panel):
            details.append({**receipt, "status": "insufficient_history_or_right_boundary"})
            continue
        prior = history[tickers].to_numpy()
        returns = prior[1:] / prior[:-1] - 1
        agg = returns.mean(axis=1)
        ewma = float(decay @ (agg ** 2))
        diagonal = float(decay @ np.sum(returns ** 2, axis=1) / len(tickers) ** 2)
        forecasts = {"directional_ewma": ewma, "equal_window": float((agg ** 2).mean()),
                     "diagonal_ewma": diagonal, "half_shrinkage": .5 * (ewma + diagonal)}
        receipt |= {"forecasts": forecasts,
                    "basket_sha256": sha256("\n".join(tickers).encode()).hexdigest()}
        ids = available.set_index("provider_ticker").security_id
        if any(conflicting(t, ids[t], day, calendar[index + steps]) for t in tickers):
            details.append({**receipt, "status": "conflicting_outcome_identity"})
            continue
        later = panel.iloc[index:index + steps + 1][tickers].to_numpy()
        if not np.isfinite(later).all() or (later <= 0).any():
            details.append({**receipt, "status": "missing_outcome"})
            continue
        real = (later[1:] / later[:-1] - 1).mean(axis=1)
        second = float((real ** 2).mean())
        details.append({**receipt, "status": "scored", "realized_second_moment": second,
                        "qlike": {k: qlike(second, v) for k, v in forecasts.items()}})
    scored = [r for r in details if r["status"] == "scored"]
    split = args["split"]
    comparison = {}
    for key, subset in (("all", scored), ("early", [r for r in scored if r["date"] < split]),
                        ("late", [r for r in scored if r["date"] >= split])):
        values = {m: float(np.mean([r["qlike"][m] for r in subset])) for m in subset[0]["qlike"]}
        comparison[key] = {"dates": len(subset), "mean_qlike": values,
                           "relative_gain_vs_equal_window": 1 - values["directional_ewma"] / values["equal_window"]}
    gap = np.array([r["qlike"]["directional_ewma"] - r["qlike"]["equal_window"] for r in scored])
    passed = (comparison["all"]["relative_gain_vs_equal_window"] >= .05
              and all(comparison[k]["dates"] >= 36 and comparison[k]["relative_gain_vs_equal_window"] >= 0
                      for k in ("early", "late")))
    diagonal_gap = np.array([r["qlike"]["directional_ewma"] - r["qlike"]["diagonal_ewma"] for r in scored])
    return {"id": specification["id"], "calendar_version": xcals.__version__, "summaries": comparison,
            "paired_block": sampled_interval(first, last, scored, gap),
            "paired_block_vs_diagonal": sampled_interval(first, last, scored, diagonal_gap),
            "provisional_pass": passed, "months": details}


def main():
    p = ArgumentParser(description=__doc__)
    p.add_argument("--root", type=Path, required=True)
    p.add_argument("--check", action="store_true")
    a = p.parse_args()
    result = run(a.root, json.loads((OUT / "protocol.json").read_text()))
    path = OUT / "result.json"
    if a.check:
        assert result == json.loads(path.read_text())
    else:
        path.write_text(json.dumps(result, indent=2) + "\n")
    print(json.dumps({k: v for k, v in result.items() if k != "months"}))


if __name__ == "__main__":
    main()

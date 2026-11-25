"""Screen chronological whole-lot sizing on the eligible buys of archived books."""

from argparse import ArgumentParser
from collections import Counter
from decimal import Decimal, ROUND_FLOOR
import gzip
from hashlib import file_digest
import json
from pathlib import Path

import numpy as np
import pandas as pd
from scipy.optimize import Bounds, LinearConstraint, milp


HERE = Path(__file__).resolve().parent
EXCLUDE_PRIMARY = {"2017-03-31", "2019-12-31"}
METHODS = ("equal", "kelly", "markowitz")
FEE = .0003
HEAD = Decimal("1.05")
CENT = Decimal(".01")
SOURCES = {"yahoo", "tiingo", "crsp", "kaggle", "wiki"}


def read_case(path, technical=False):
    with gzip.open(path) as stream:
        book = json.load(stream)
    return book["pvh_cases"]["2020-03-19"]["methods"] if technical else book["methods"]


def digest(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def select_lots(returns, marks, costs, limits, control, settled):
    budget = float(control @ marks)
    spend = marks + costs
    caps = np.minimum(limits, np.floor(2 * max(control * marks) / marks))
    downside = np.maximum(costs - returns * marks, 0.)
    score = np.sort(downside, axis=0)[-3:].mean(axis=0)
    half_design = [(window * marks - costs).mean(axis=0) for window in np.split(returns, 2)]
    rows = np.stack((marks, spend, *half_design))
    lower = np.array([budget * .995, -np.inf, *(control @ x - .0005 for x in half_design)])
    upper = np.array([budget, min(settled, control @ spend + .0001), np.inf, np.inf])
    if np.any(rows @ control > upper + 1e-9):
        return None, "control_cash_not_verified"
    result = milp(score, integrality=np.ones(len(marks)), bounds=Bounds(0, caps),
                  constraints=LinearConstraint(rows, lower, upper),
                  options={"node_limit": 2000, "mip_rel_gap": .003})
    if result.x is None:
        return None, f"solver_{result.status}"
    candidate = np.rint(result.x).astype(int)
    if not (np.max(abs(result.x - candidate)) <= 1e-6 and np.all(candidate <= caps) and np.all(candidate >= 0)
            and np.all(rows @ candidate <= upper + 1e-8) and np.all(rows @ candidate >= lower - 1e-8)):
        return None, "candidate_not_verified"
    return candidate, {"status": result.status, "gap": round(float(result.mip_gap), 9)}


def series(paths, keys):
    dates = pd.read_csv(paths["calendar"], parse_dates=["session_date"]).set_index("session_date").sort_index()
    admission = pd.read_parquet(paths["admissions"], filters=[("signal_date", "<=", pd.Timestamp("2021-01-31"))])
    keep = admission.provider_ticker.isin(keys)
    identity = admission.loc[keep, ["signal_date", "security_id", "provider_ticker"]]
    references = pd.read_parquet(paths["nominal"], filters=[("signal_date", "<=", pd.Timestamp("2020-12-31"))])
    design = admission.merge(references, on=["signal_date", "security_id"], suffixes=("", "_nominal"),
                             validate="one_to_one")
    design = design[design.nominal_mark_admitted]
    for k in ("membership_available_at_utc", "ticker_known_at_utc", "cusip_known_at_utc", "latest_anchor_published_at_utc"):
        design = design[pd.to_datetime(design[k], utc=True, format="mixed") <= design.signal_at_utc]
    design = design.drop_duplicates(["signal_date", "provider_ticker"], keep=False)
    design = design.set_index(["signal_date", "security_id"], verify_integrity=True)
    tape = pd.read_parquet(paths["prices"], columns=["date", "ticker", "adj_close", "source"],
                           filters=[("date", ">=", pd.Timestamp("2015-12-01")),
                                    ("date", "<=", pd.Timestamp("2021-01-31")), ("ticker", "in", sorted(keys))])
    flags = pd.read_csv(paths["flags"], usecols=["date", "ticker"], parse_dates=["date"]).drop_duplicates()
    tape = tape.merge(flags.assign(flag=True), on=["date", "ticker"], how="left", validate="one_to_one")
    valid = tape.flag.isna() & tape.source.isin(SOURCES) & np.isfinite(tape.adj_close) & (tape.adj_close > 0)
    tape = tape.loc[valid]
    price, source = [tape.pivot(index="date", columns="ticker", values=k).reindex(dates.index)
                     for k in ("adj_close", "source")]
    return dates, identity, design, price, source


def keys_in_books(paths):
    bought = set()
    for name in ("development", "technical"):
        cases = read_case(paths[name], name == "technical")
        for method in METHODS:
            bought.update(key for _, orders in cases[method]["orders_common"] for key, q, _ in orders if float(q) > 0)
    data = pd.read_parquet(paths["admissions"], columns=["security_id", "provider_ticker", "signal_date"],
                           filters=[("signal_date", ">=", pd.Timestamp("2017-01-01")),
                                    ("signal_date", "<=", pd.Timestamp("2020-12-31"))])
    return set(data.loc[data.security_id.isin(bought), "provider_ticker"].dropna())


def bridge_batch(signal, orders, nav, trade, series_inputs):
    dates, identity, design, price, source = series_inputs
    day = pd.Timestamp(signal)
    number = dates.index.get_loc(day)
    current = design.loc[day] if day in design.index.get_level_values(0) else design.iloc[:0]
    timeline = dates.index[number - 252:number + 23]
    if len(timeline) != 275 or timeline[-1] > pd.Timestamp("2021-01-31"):
        return None, "calendar_cutoff"
    assert timeline[253] == pd.Timestamp(trade)
    candidates = []
    reasons = Counter()
    for key, units, limit in orders:
        if key not in current.index:
            reasons["missing_nominal_identity"] += 1
            continue
        row = current.loc[key]
        nom = Decimal(str(row.close_nominal_candidate_usd))
        if not nom.is_finite() or nom <= 0 or (nom * HEAD).quantize(CENT, rounding=ROUND_FLOOR) != Decimal(limit):
            reasons["limit_basis_mismatch"] += 1
            continue
        ticker = row.provider_ticker
        if ticker not in price:
            reasons["no_history"] += 1
            continue
        quotes = price.loc[timeline, ticker].to_numpy()
        venue = source.loc[timeline, ticker]
        identities = identity.loc[identity.provider_ticker.eq(ticker)]
        older = identities.loc[identities.signal_date.between(timeline[0], day)]
        if not np.isfinite(quotes[:253]).all() or venue.iloc[:253].nunique() != 1 or older.security_id.ne(key).any():
            reasons["historical_quote_or_identity_gap"] += 1
            continue
        forward = identities[identities.signal_date.gt(day)].sort_values("signal_date")
        first_forward = forward.iloc[0] if len(forward) else None
        confirmed = (first_forward is not None and first_forward.security_id == key
                     and first_forward.signal_date <= timeline[-1] + pd.Timedelta(days=21)
                     and not forward.loc[forward.signal_date.le(timeline[-1]), "security_id"].ne(key).any())
        scored = bool(confirmed and np.isfinite(quotes[253:]).all() and venue.iloc[252:].nunique() == 1)
        step_cost = float(limit) * (1 + FEE)
        candidates.append({"id": key, "maximum": int(Decimal(units)), "mark": float(nom) / nav,
                           "cost": (step_cost - float(nom)) / nav, "history": quotes[21:253:21] / quotes[:232:21] - 1,
                           "forward_signal": float(quotes[273] / quotes[252] - 1) if scored else None,
                           "forward_execution": float(quotes[274] / quotes[253] - 1) if scored else None})
    return (candidates, dict(reasons)), None


def evaluate_packet(tape, case, method, signal, orders, market):
    buys = [e for e in orders if Decimal(e[1]) > 0]
    row = {"archive": tape, "method": method, "signal": signal, "archived_buys": len(buys),
           "in_primary": signal not in EXCLUDE_PRIMARY}
    if not len(buys) >= 3:
        return {**row, "status": "too_few_archived_buys"}
    decision = case["decisions"][signal]
    trade = decision["after_trade"]["execution_session"]
    nav = float(decision["signal_nav_usd"])
    settled = float(decision["settled_cash_on_signal_usd"]) / nav
    inputs, stop = bridge_batch(signal, buys, nav, trade, market)
    if stop:
        return {**row, "status": stop}
    records, failures = inputs
    row.update(exact_eligible=len(records), exclusions=failures)
    if not len(records) >= 3:
        return {**row, "status": "too_few_supported_buys"}
    marks, costs, limits = (np.array([r[k] for r in records]) for k in ("mark", "cost", "maximum"))
    assert np.all(costs >= 0.)
    returns = np.stack([r["history"] for r in records], axis=1)
    control = limits * 3 // 4
    if not control.sum():
        return {**row, "status": "zero_uniform"}
    candidate, certification = select_lots(returns, marks, costs, limits, control, settled)
    if candidate is None:
        return {**row, "status": certification}
    types = ("uniform", "ranked")
    sizes = dict(zip(types, (control, candidate), strict=True))
    delta = control - candidate
    future = np.array([r["forward_signal"] if r["forward_signal"] is not None else np.nan for r in records])
    known = np.isfinite(future)
    unit_loss = np.maximum(costs[known] - marks[known] * future[known], 0.)
    fixed = float(delta[known] @ unit_loss)
    limits_effect = delta[~known] * (marks[~known] + costs[~known])
    marked_gap = delta @ marks
    observed = {key: (int(Decimal(q)), float(p), float(f))
                for stamp, key, q, p, f in case["fills_common"] if stamp == trade and Decimal(q) > 0}
    fill_qty, fill_px, fill_fee = (np.array(v) for v in zip(*(observed.get(r["id"], (0, 0., 0.))
                                                             for r in records), strict=True))
    fill_unit_fee = np.divide(fill_fee, fill_qty, out=np.zeros(len(fill_fee)), where=fill_qty != 0)
    fill_forward = np.array([r["forward_execution"] if r["forward_execution"] is not None else np.nan for r in records])
    trades = {name: np.minimum(size, fill_qty) for name, size in sizes.items()}
    actual_common = np.isfinite(fill_forward) | ((trades["uniform"] == 0) & (trades["ranked"] == 0))
    actual = {name: {"spend": float(q @ (fill_px + fill_unit_fee) / nav),
                     "buy_pnl": (float(q @ (fill_px * np.nan_to_num(fill_forward) - fill_unit_fee) / nav)
                                 if actual_common.all() else None)}
              for name, q in trades.items()}
    return {**row, "status": "scored", "solver": certification, "planned_notional": float(control @ marks),
            "notional_gap": float(marked_gap), "forward_signal_session": str(market[0].index[
                market[0].index.get_loc(pd.Timestamp(signal)) + 21].date()),
            "future_common": bool(known[delta != 0].all()),
            "effect": (fixed if known[delta != 0].all() else None),
            "effect_bounds": [fixed + float(np.minimum(limits_effect, 0).sum()),
                              fixed + float(np.maximum(limits_effect, 0).sum())],
            "actual_conditional": actual,
            "nonzero": {name: int((v > 0).sum()) for name, v in sizes.items()},
            "same_lots": not bool(delta.any())}


def outcome(rows):
    available = [r for r in rows if r["status"] == "scored" and r["in_primary"]]
    pairs = pd.DataFrame(available)
    labels = pd.PeriodIndex(pairs.signal, freq="M")
    groups = pairs.groupby(labels)
    effects = groups.effect.mean().astype(float)
    periods = pd.period_range(effects.index.min(), effects.index.max(), freq="M")
    values = effects.reindex(periods).to_numpy()
    rng = np.random.default_rng(261126)
    indices = rng.integers(0, len(values), size=(4000, (len(values)+5)//6))
    index = (indices[:, :, None] + np.arange(6)) % len(values)
    samples = values[index.reshape((4000, -1))[:, :len(values)]]
    valid = np.isfinite(samples).any(axis=1)
    bounds = groups.effect_bounds.agg(lambda v: np.asarray(v.tolist()).mean(axis=0).tolist())
    actual_pairs = [r["actual_conditional"] for r in available]
    actual = [(q["ranked"]["buy_pnl"] - q["uniform"]["buy_pnl"], q["ranked"]["spend"] - q["uniform"]["spend"])
              for q in actual_pairs if q["ranked"]["buy_pnl"] is not None]
    complete = pairs.dropna(subset="effect")
    slices = []
    for archive, subset in complete.groupby("archive"):
        by_signal = subset.groupby("signal").effect.mean()
        slices.append({"archive": archive, "packets": len(subset), "dates": len(by_signal),
                       "equal_date_mean_effect": float(by_signal.mean()), "positive_dates": int((by_signal > 0).sum())})
    end_by_signal = complete.groupby("signal").forward_signal_session.first()
    date_effects = complete.groupby("signal").effect.mean()
    disjoint = []
    previous_end = ""
    for signal, end in end_by_signal.items():
        if signal >= previous_end:
            disjoint.append(signal)
            previous_end = end
    return {"primary_packets": len(available), "primary_dates": len(effects),
            "forward_complete_packets": int(pairs.effect.notna().sum()),
            "forward_complete_dates": int(np.isfinite(values).sum()),
            "mean_equal_date_effect": float(np.nanmean(values)),
            "block_interval": np.quantile(np.nanmean(samples[valid], axis=1), [.025, .975]).tolist(),
            "mean_all_dates_bounds": np.asarray(bounds.tolist()).mean(axis=0).tolist(),
            "unchanged_packets": int(pairs.same_lots.sum()), "positive_dates": int((effects > 0).sum()),
            "descriptive_equal_date_by_archive": slices,
            "descriptive_disjoint_dates": {"count": len(disjoint), "mean_effect": float(date_effects.loc[disjoint].mean())},
            "max_notional_mismatch_as_share_of_target": float((pairs.notional_gap / pairs.planned_notional).max()),
            "actual_replay_scoreable_packets": len(actual),
            "actual_replay_equal_packet_mean_pnl_and_spend_delta": np.asarray(actual).mean(axis=0).tolist()}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True, help="Round 2 restored evidence and input hierarchy")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    w = args.workspace
    inputs = w / "hyp_execution/inputs"
    archive = w / "archive_root/.research_work/long_history"
    paths = {"development": w / "evidence/holding_edition.json.gz", "technical": w / "evidence/year_end.json.gz",
             "admissions": inputs / "admissions.parquet", "nominal": inputs / "marks.parquet",
             "calendar": w / "hyp_risk/inputs/sessions.csv",
             "prices": archive / "prices/johnbrick_prices.parquet",
             "flags": archive / "universe/source/johnbrick_no_trade_days.csv"}
    market = series(paths, keys_in_books(paths))
    rows = []
    for tape in ("development", "technical"):
        for method in METHODS:
            case = read_case(paths[tape], tape == "technical")[method]
            for signal, orders in case["orders_common"]:
                rows.append(evaluate_packet(tape, case, method, signal, orders, market))
            print(tape, method, Counter(row["status"] for row in rows if row["archive"] == tape and row["method"] == method), flush=True)
    result = {"receipt": {k: digest(v) for k, v in paths.items()}, "protocol": digest(HERE / "protocol.json"),
              "code": digest(Path(__file__)),
              "coverage": dict(Counter(r["status"] for r in rows)), "summary": outcome(rows), "rows": rows}
    output = HERE / "result.json"
    if args.check:
        assert result == json.loads(output.read_text())
    else:
        output.write_text(json.dumps(result, indent=2, allow_nan=False) + "\n")
    print(result["summary"])


if __name__ == "__main__":
    main()

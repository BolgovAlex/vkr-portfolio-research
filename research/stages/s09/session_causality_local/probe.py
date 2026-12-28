"""Isolated first-session M03 monthly r2 replay; one process per arm."""

import argparse
from datetime import date
from decimal import localcontext
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits
from tools.s06_paths import market_features
from tools.s09 import m03_long_common as common, m03_long_entry_probe as entry
from tools.s09 import m03_long_holding_edition as holding, m03_retained_isrg as retained
from tools.s09 import m03_s01_monthly_replay as monthly, m03_wide_development as development
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, load_json, file_info

DAY = date(2017, 3, 31)
EXEC = date(2017, 4, 3)
KEY = "CUSIP.02209S103"
OUT = ROOT / "research/stages/s09/session_causality_local"


def digest(a):
    return sha256(np.ascontiguousarray(a).tobytes()).hexdigest()


def run(arm):
    p = load_json(common.PROTOCOL)
    base = load_json(gate.replay.PROTOCOL)
    rule = load_json(ROOT / base["s06_protocol"])
    config = load_json(ROOT / base["path_protocol"])
    config = {**config, "fee_bps_per_trade_side": 10}
    gp = load_json(gate.PROTOCOL)
    mp = load_json(monthly.PROTOCOL)
    settings, tape = entry.stage_inputs()
    signals = {DAY: tape[2][DAY]}
    windows = common.scenario_windows(signals, rule, entry.START, entry.END)
    nominations, _ = entry.nominations(signals)
    names, history = windows[DAY]
    assert names == nominations[DAY]
    reference = monthly.forecasts(mp)[DAY.isoformat()]
    assert tuple(reference.index) == names
    bridge = monthly.bridge
    bridge_protocol = load_json(bridge.PROTOCOL)
    calendar = bridge.forecast.calendar_inputs()
    labels = bridge.known_labels(bridge_protocol, calendar)
    decision = calendar.at[pd.Timestamp(DAY), "signal_at_utc"]
    future = labels.available_at_utc.ge(decision)
    assert future.any()
    future_label_rows = int(future.sum())
    if arm == "B":
        labels = labels.copy()
        labels.loc[future, "provider_adjusted_return_proxy"] *= 3
    starts, ends = bridge.mature_months(
        calendar, pd.Timestamp(DAY), decision, bridge_protocol["completed_cohorts"]
    )
    matrix = bridge.historical_matrix(labels, starts, ends, names, decision)
    support = matrix.notna().sum()
    eligible = support.eq(bridge_protocol["completed_cohorts"])
    raw = matrix.loc[:, eligible].to_numpy()
    avg = raw.mean(axis=0)
    shrink = bridge_protocol["mean_shrinkage"]
    calc = (1 - shrink) * avg + shrink * avg.mean()
    np.testing.assert_array_equal(eligible.to_numpy(), reference.notna().to_numpy())
    np.testing.assert_allclose(calc, reference[eligible].to_numpy(), rtol=1e-14, atol=1e-16)
    means = pd.Series(np.nan, index=reference.index, name=reference.name)
    means.loc[eligible] = calc
    features = market_features(history)
    settings = {
        **settings,
        "first_session": str(DAY),
        "last_session": str(EXEC),
        "last_signal": str(DAY),
        "commission_bps_per_side": "10",
    }
    inputs = common.baseline_events(tape)
    corrected, model, _ = holding.prior.prepare(inputs)
    corrected, _ = holding.met.apply(corrected, holding.prior.add_marks)
    corrected, _ = holding.stable_avgo(corrected)
    corrected, _ = retained.apply(corrected)
    selected, account = gate.through(corrected, settings, EXEC)
    marks = selected[0].copy()
    idx = (pd.Timestamp(EXEC), KEY)
    before = float(marks.at[idx, gate.replay.joint.MARK])
    if arm == "B":
        marks.at[idx, gate.replay.joint.MARK] *= 1.2
    selected = (marks, *selected[1:])
    with localcontext() as dec, threadpool_limits(limits=1):
        dec.prec = 50
        context = gate.design_for((names, history), rule, config, gp["selection_seed"])
    native = gate.choose_orders
    capture = {}

    def choose(ctx, profile, cfg, method, held, prices, nav, cash, fee, band, grid, seed):
        target, audit = monthly.target(method, 3, ctx, means, cfg, held, prices, nav, fee)
        n, h, law, cov, targets, factors, draws = ctx
        adapted = (n, h, law, cov, {**targets, method: target}, factors, draws)
        weights, orders, decision = native(
            adapted, profile, cfg, method, held, prices, nav, cash, fee, band, grid, seed
        )
        capture.update(
            {
                "target_hash": digest(target),
                "target_nonzero": int(np.count_nonzero(target)),
                "weights": {k: str(v) for k, v in weights.items()},
                "orders": [[k, str(q), str(l)] for k, q, l in orders],
                "target_audit": audit,
                "risk_status": decision["status"],
            }
        )
        return weights, orders, {**decision, "s01_monthly_target": audit}

    with (
        localcontext() as dec,
        threadpool_limits(limits=1),
        model.adapt(),
        patch.object(gate, "ORIGIN", DAY),
        patch.object(gate, "choose_orders", choose),
        patch.object(gate, "independent_assess", development.active_independent_assess),
    ):
        dec.prec = 50
        result = gate.ledger_case(
            "markowitz",
            selected,
            account,
            lambda d: context,
            lambda d: gp["evaluation_seed"],
            gp["grid"],
            config,
            config["profiles"][p["profile"]],
        )
    trace, audit, daily, decisions = result
    assert len(decisions) == 1 and DAY in decisions
    data = {
        "arm": arm,
        "revision_supplied": "b260c3193cb5fa3b2950c29c9f71820590b93c98",
        "signal": str(DAY),
        "execution": str(EXEC),
        "security": KEY,
        "gamma": 3,
        "fee_bps": 10,
        "mutation": {"original": before, "used": float(marks.at[idx, gate.replay.joint.MARK])},
        "roster_count": len(names),
        "forecast_present_count": int(means.notna().sum()),
        "roster_hash": gate.ledger_hash(names),
        "history_hash": digest(history),
        "market_features_hash": digest(features),
        "mature_label_matrix_hash": sha256(
            pd.util.hash_pandas_object(matrix, index=True).values.tobytes()
        ).hexdigest(),
        "recomputed_forecast_hash": digest(calc),
        "mature_label_window": [str(starts[0].date()), str(ends[-1].date())],
        "future_label_rows_perturbed": future_label_rows if arm == "B" else 0,
        "forecast_hash": sha256(pd.util.hash_pandas_object(means, index=True).values.tobytes()).hexdigest(),
        "law_hash": digest(context[2]),
        "covariance_hash": digest(context[3]),
        "draw_hash": context[-1],
        "decision": capture,
        "prior_marks": [[str(d), str(v), n, str(c)] for d, v, n, c in trace[3] if d < EXEC],
        "fills": [[str(x) for x in row] for row in trace[2]],
        "maximum_independent_nav_error_usd": str(audit["maximum_nav_error_usd"]),
        "last_mark": str(trace[0]["last_completed_session"]),
        "sources": [
            file_info(path)
            for path in (
                monthly.FORECASTS,
                monthly.FORECAST_REPORT,
                bridge.PROTOCOL,
                bridge.LABELS,
                gate.released.BARS,
                gate.released.ADMISSIONS,
                gate.released.WINDOWS,
                monthly.PROTOCOL,
                common.PROTOCOL,
                gate.PROTOCOL,
                Path(__file__),
            )
        ],
        "limitations": "The 24-month label matrix and forecast are rebuilt from saved label snapshots; the optimizer uses the rebuilt forecast. Market features are recomputed from prepared past prices and audited separately. Upstream raw data preparation is not rerun. The probe uses one development signal and does not use reserved archives.",
    }
    (OUT / f"{arm}.json").write_text(json.dumps(data, indent=2, allow_nan=False) + "\n")
    print(
        arm,
        data["roster_count"],
        data["forecast_present_count"],
        len(capture["orders"]),
        data["maximum_independent_nav_error_usd"],
        flush=True,
    )


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("arm", choices=["A", "B"])
    run(ap.parse_args().arm)

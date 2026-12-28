"""Rebuild two nominal S08 ledgers and recheck the original event-free tail grids."""

import argparse
from contextlib import redirect_stdout
from decimal import Decimal, localcontext
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

from tools.s08 import verify, verify_grid
from tools.stage_close.s03 import ROOT, file_info, load_json


REPORT = ROOT / "research/stages/s08/base/independent_ledgers"
PROTOCOL = REPORT / "protocol.json"
D = Decimal


def repeat_grid():
    with patch.object(verify_grid, "save_json") as capture, redirect_stdout(StringIO()):
        verify_grid.main()
    capture.assert_called_once()
    destination, report = capture.call_args.args
    assert destination == REPORT.parent / "grid_verification.json"
    assert report == load_json(destination)
    return report


def capture_ledger(sample, context, settings, checks, fraction, selector):
    observations = {}
    first_day = None

    class ObservedLedger(verify.LedgerAdapter):
        def run_day(self, day, open_prices, decide, close_prices, *, events_before=(), payments=()):
            nonlocal first_day
            if first_day is None:
                first_day = day
            session = (day - first_day).days + 1
            observation = {"before_open": events_before, "payments": payments}

            def reveal(snapshot):
                orders = tuple(decide(snapshot))
                observation.update(opening=snapshot, orders=orders)
                return orders

            closing = super().run_day(day, open_prices, reveal, close_prices,
                                      events_before=events_before, payments=payments)
            observation["closing"] = closing
            assert session not in observations
            observations[session] = observation
            return closing

    with (patch.object(verify, "LedgerAdapter", ObservedLedger),
          patch.object(verify, "trade_plan", return_value=selector) as selection):
        nav, decisions, events = verify.nominal_replay(sample, context, settings, checks, fraction, event_mode=True)
    selection.assert_called_once()
    return nav, decisions, events, observations


def reconcile(sample, nav, decisions, observations, context, settings, checks, fraction, instrument, tolerance):
    """Independently reconstruct all close marks from observed orders and event terms."""
    keys = context["keys"]
    expected_fee_rate = D(str(context["fee"]))
    capital = D(settings["capital"])
    active = capital * D(str(fraction))
    reserve = capital - active
    positions = {key: D(0) for key in keys}
    claim = D(0)
    sd, ex, pay = (checks[name] for name in ("split_day", "dividend_ex_day", "dividend_pay_day"))
    ratio = D(checks["split_ratio"])
    dividend = D(checks["dividend_usd_per_post_split_share"])
    unit = D(checks["initial_nominal_price"])
    limit = D(tolerance)
    snapshot_errors = []
    events = []
    decisions_by_session = {entry["session"]: entry for entry in decisions}

    def compare(observed, expected):
        difference = abs(observed - expected)
        assert difference <= limit, (observed, expected, difference)
        snapshot_errors.append(difference)

    def value(marks):
        return active + claim + sum((positions[key] * marks[key] for key in keys), D(0))

    def check_snapshot(snapshot, prices):
        assert snapshot.reserve == 0
        assert {key: snapshot.positions.get(key, D(0)) for key in keys} == positions
        for key in keys:
            compare(snapshot.marks[key], prices[key])
        compare(snapshot.active_cash, active)
        compare(snapshot.receivables, claim)
        compare(snapshot.nav, value(prices))

    def bare_closes(session):
        if not session:
            return dict.fromkeys(keys, unit)
        return {key: unit * D(str(float(factor))) for key, factor in zip(keys, sample[session - 1], strict=True)}

    closes = [capital]
    with localcontext() as arithmetic:
        arithmetic.prec = 50
        pre_dividend = bare_closes(ex - 1)[instrument] / ratio
        ex_scale = (pre_dividend - dividend) / pre_dividend
        for session in range(1, len(nav)):
            opening_prices = bare_closes(session - 1)
            closing_prices = bare_closes(session)
            for prices in (opening_prices, closing_prices):
                if session >= sd:
                    prices[instrument] /= ratio
                if session >= ex:
                    prices[instrument] *= ex_scale
            move = observations.get(session)
            if session == sd:
                (split,) = move["before_open"]
                assert isinstance(split, verify.B.Split) and split.instrument_id == instrument and split.ratio == ratio
                before = positions[instrument]
                positions[instrument] *= ratio
                compare(reserve + value(opening_prices), closes[-1])
                events.append({"session": sd, "event": "split", "shares_before": str(before),
                               "shares_after": str(positions[instrument])})
            elif session == ex:
                (payment_right,) = move["before_open"]
                assert isinstance(payment_right, verify.B.DividendEntitlement)
                assert payment_right.instrument_id == instrument
                assert payment_right.amount_per_nominal_share == dividend
                claim = positions[instrument] * dividend
                assert claim > 0
                compare(reserve + value(opening_prices), closes[-1])
                events.append({"session": ex, "event": "accrual", "claim_usd": str(claim),
                               "active_cash_usd": str(active)})
            elif move:
                assert not move["before_open"]
            if move:
                check_snapshot(move["opening"], opening_prices)
                fees = D(0)
                for key, quantity, fee_rate in move["orders"]:
                    assert fee_rate == expected_fee_rate
                    fee = abs(quantity) * opening_prices[key] * fee_rate
                    fees += fee
                    active -= quantity * opening_prices[key] + fee
                    positions[key] += quantity
                if session in decisions_by_session:
                    decision = decisions_by_session[session]
                    assert len(move["orders"]) == decision["transactions"]
                    compare(fees, D(decision["fee_usd"]))
                else:
                    assert not move["orders"]
                if session == pay:
                    (payment,) = move["payments"]
                    assert isinstance(payment, verify.B.PayClaim) and payment.claim_id == payment_right.claim_id
                    nav_before_payment = value(closing_prices)
                    active += claim
                    claim = D(0)
                    compare(value(closing_prices), nav_before_payment)
                    events.append({"session": pay, "event": "payment", "claim_usd": str(claim),
                                   "active_cash_usd": str(active)})
                else:
                    assert not move["payments"]
                check_snapshot(move["closing"], closing_prices)
            closes.append(reserve + value(closing_prices))
    reference = np.array([float(mark) for mark in closes])
    return reference, max(snapshot_errors), events


def compare_causality(baseline, shocked, cut):
    nav, decisions, _, observations = baseline
    changed_nav, changed_decisions, _, changed_observations = shocked
    np.testing.assert_array_equal(nav[:cut + 1], changed_nav[:cut + 1])
    sessions = [entry["session"] for entry in decisions]
    assert sessions == [entry["session"] for entry in changed_decisions]
    past = [session for session in sessions if session <= cut + 1]
    assert [entry for entry in decisions if entry["session"] in past] == [
        entry for entry in changed_decisions if entry["session"] in past
    ]
    orders = {session: observations[session]["orders"] for session in sessions}
    changed_orders = {session: changed_observations[session]["orders"] for session in sessions}
    assert all(orders[session] == changed_orders[session] for session in past)
    payload = [
        (session, [(key, str(quantity), str(fee_rate)) for key, quantity, fee_rate in orders[session]])
        for session in past
    ]
    first_change = int(np.flatnonzero(nav != changed_nav)[0])
    assert first_change == cut + 1 and nav[-1] != changed_nav[-1]
    return {
        "causality_daily_marks": cut + 1,
        "causality_decisions": len(past),
        "causality_unchanged_order_sessions": past,
        "causality_submitted_orders": sum(len(orders[session]) for session in past),
        "causality_order_payload_sha256": sha256(json.dumps(payload, separators=(",", ":")).encode()).hexdigest(),
        "future_shock_first_changed_close_session": first_change,
        "future_shock_changed_order_sessions": [
            session for session in sessions if session > cut + 1 and orders[session] != changed_orders[session]
        ],
        "future_shocked_terminal_nav_usd": float(changed_nav[-1]),
    }


def run():
    protocol = load_json(PROTOCOL)
    settings = load_json(ROOT / protocol["policy_protocol"])
    checks = load_json(ROOT / protocol["event_protocol"])
    horizon, block = settings["horizon_sessions"], settings["decision_step_sessions"]
    fraction = protocol["event_replay_fraction"]
    assert fraction == checks["event_replay_fraction"]
    assert [draw["phase"] for draw in protocol["draws"]] == protocol["phase"]
    grid = repeat_grid()
    context, inputs = verify.origin_inputs(settings["origin"])
    keys = context["keys"]
    target, *details = verify.trade_plan(np.zeros(len(keys)), context["caps"][0], context, first=True)
    tied = np.flatnonzero(target.max() - target <= 1e-12)
    selected = min(tied, key=keys.__getitem__)
    assert target[selected] > 0
    fixture_weights = np.zeros_like(target)
    fixture_weights[selected] = target[selected]
    selector = fixture_weights, *details

    runs = []
    for draw in protocol["draws"]:
        phase, seed, index = draw["phase"], draw["validation_seed"], draw["path_index"]
        assert seed == settings[phase]["validation_seed"]
        factors, blocks = verify.make_factors(context, horizon, block, index + 1, seed)
        archive = verify.OUT / phase / f"paths_{seed}.npz"
        with np.load(archive) as saved:
            np.testing.assert_array_equal(blocks[index], saved["blocks"][index])
            expected_no_event = verify.scaled(saved["adaptive"][index:index + 1], settings["capital"], fraction)[0]
        sample = factors[index]
        no_event, ordinary_decisions, no_events = verify.nominal_replay(sample, context, settings, checks, fraction)
        assert not no_events
        difference = float(np.max(np.abs(no_event - expected_no_event)))
        assert difference <= protocol["paired_no_event_tolerance_usd"]

        baseline = capture_ledger(sample, context, settings, checks, fraction, selector)
        nominal, decisions, events, observations = baseline
        assert len(ordinary_decisions) == len(decisions) == horizon // block
        assert len(nominal) == horizon + 1 and len(events) == 3
        assert set(observations) == ({entry["session"] for entry in decisions}
                                     | {checks[key] for key in ("split_day", "dividend_ex_day", "dividend_pay_day")})
        reference, state_error, event_cash = reconcile(
            sample, nominal, decisions, observations, context, settings, checks, fraction, keys[selected],
            protocol["cash_reconciliation_tolerance_usd"],
        )
        error = float(np.max(np.abs(nominal - reference)))
        assert error <= protocol["day_mark_float_tolerance_usd"]

        cut = checks["causality_cut_session"]
        future = sample.copy()
        future[cut:] *= checks["future_mark_shock"]
        shocked = capture_ledger(future, context, settings, checks, fraction, selector)
        causality = compare_causality(baseline, shocked, cut)
        runs.append({
            **draw, "archive": file_info(archive), "source_blocks": blocks[index].tolist(),
            "event_instrument": keys[selected], "decision_count": len(decisions),
            "daily_marks": len(nominal), "state_check_sessions": len(observations),
            "event_cash": event_cash, "max_abs_reconciled_state_error_usd": str(state_error),
            "max_abs_independent_nav_error_usd": error,
            "max_abs_event_free_nav_error_usd": difference,
            "nominal_terminal_nav_usd": float(nominal[-1]), "event_free_terminal_nav_usd": float(no_event[-1]),
            "nominal_nav_sha256": sha256(nominal.astype("<f8", copy=False).tobytes()).hexdigest(),
            **causality,
        })
    assert len({row["validation_seed"] for row in runs}) == len(runs) == 2
    assert runs[0]["source_blocks"] != runs[1]["source_blocks"]
    return {
        "protocol": file_info(PROTOCOL), "scope": protocol["scope"], "inputs": inputs,
        "supporting_code": [file_info(ROOT / path) for path in (
            "tools/s08/verify.py", "tools/s08/verify_grid.py", "tools/s08/simulation.py",
            "tools/s08/replay_event_control.py", "tools/s07/execution.py",
            "integration/ledger_adapter.py", "integration/corporate_events_i1.py",
        )],
        "event_free_tail_verification": grid, "nominal_controls": runs,
        "reserved_outcomes_read": False,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare with the committed receipt")
    options = parser.parse_args()
    with threadpool_limits(1):
        report = run()
    output = json.dumps(report, indent=2, ensure_ascii=False, allow_nan=False) + "\n"
    if options.check:
        assert (REPORT / "result.json").read_text() == output, "S08 receipt changed"
        print("S08: 540 grid metric checks and 2 independent nominal year controls reproduced")
    else:
        print(output, end="")


if __name__ == "__main__":
    main()

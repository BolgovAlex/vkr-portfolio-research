"""Сквозная проверка причинности M03 на нескольких будущих входах."""

import argparse
from datetime import date
from decimal import Decimal
from functools import lru_cache
import gzip
from hashlib import sha256
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import numpy as np
import pandas as pd

from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_holding_edition as holding
from tools.s09 import wide_2020_risk_gate as gate
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = ROOT / "research/stages/s09/multiinput_ledger_prefix"
PROTOCOL = OUT / "protocol.json"
D = Decimal


def altered_windows(signals, rule, start, end, protocol):
    read = pd.read_parquet
    price_day = pd.Timestamp(protocol["price_session"])
    membership_day = pd.Timestamp(protocol["removed_membership_signal"])
    cutoff = pd.Timestamp(protocol["cutoff_utc"])
    mutations = {}

    def read_altered(path, *args, **kwargs):
        frame = read(path, *args, **kwargs)
        if path == gate.released.BARS:
            selected = frame.session_date.eq(price_day) & frame.provider_ticker.eq(protocol["price_ticker"])
            assert selected.sum() == 1
            row = frame.loc[selected].iloc[0]
            assert row.assumed_available_at_utc > cutoff
            original = D(str(row.adjusted_close_archive))
            changed = original * D(protocol["price_multiplier"])
            frame.loc[selected, "adjusted_close_archive"] = float(changed)
            mutations["released_adjusted_close"] = {
                "path": str(path.relative_to(ROOT)), "session": str(price_day.date()),
                "ticker": row.provider_ticker, "available_at_utc": row.assumed_available_at_utc.isoformat(),
                "before_usd": str(original), "after_usd": str(changed),
            }
        if path == gate.released.ADMISSIONS:
            selected = frame.signal_date.eq(membership_day) & frame.security_id.eq(
                protocol["removed_membership_security"]
            )
            assert selected.sum() == 1
            row = frame.loc[selected].iloc[0]
            assert cutoff < row.membership_available_at_utc <= row.signal_at_utc
            mutations["removed_s02_membership"] = {
                "path": str(path.relative_to(ROOT)), "signal": str(membership_day.date()),
                "security_id": row.security_id, "ticker": row.provider_ticker,
                "available_at_utc": row.membership_available_at_utc.isoformat(),
            }
            frame = frame.loc[~selected]
        return frame

    with patch.object(pd, "read_parquet", read_altered):
        windows = common.scenario_windows(signals, rule, start, end)
    assert set(mutations) == {"released_adjusted_close", "removed_s02_membership"}
    return windows, mutations


def altered_tape(tape, protocol):
    marks, events, *other = tape
    price_day = pd.Timestamp(protocol["price_session"])
    cash_day = date.fromisoformat(protocol["synthetic_cash_ex_date"])
    cutoff = date.fromisoformat(protocol["cutoff_signal"])
    assert cutoff < price_day.date() < cash_day
    point = price_day, protocol["price_security"]
    marks = marks.copy()
    field = gate.replay.joint.MARK
    old_price = D(str(marks.at[point, field]))
    new_price = old_price * D(protocol["price_multiplier"])
    marks.at[point, field] = float(new_price)
    assert new_price == D(str(marks.at[point, field]))

    key = protocol["cash_security"]
    original = events[cash_day][key]
    assert original.date.date() == cash_day and not original.basis_failure and not original.cash_failure
    assert original.cash_usd > 0 and original.split_ratio == 1
    assert original.payable_on.date() == date.fromisoformat(protocol["cash_pay_date"])
    new_cash = D(str(original.cash_usd)) + D(protocol["synthetic_cash_per_share_increment_usd"])
    modified = original._replace(cash_usd=float(new_cash))
    assert new_cash == D(str(modified.cash_usd))
    actions = {**events, cash_day: {**events[cash_day], key: modified}}
    return (marks, actions, *other), {
        "nominal_close": {"before_usd": str(old_price), "after_usd": str(new_price)},
        "dividend_per_share": {"before_usd": str(original.cash_usd), "after_usd": str(new_cash)},
    }


def design_receipt(design):
    names, history, law, covariance, targets, _, draws = design
    return {
        "eligible": len(names),
        "roster_sha256": gate.ledger_hash(names),
        "window_sha256": sha256(history.tobytes()).hexdigest(),
        "block_law_sha256": sha256(law.tobytes()).hexdigest(),
        "covariance_sha256": sha256(covariance.tobytes()).hexdigest(),
        "targets_sha256": {method: sha256(weights.tobytes()).hexdigest() for method, weights in targets.items()},
        "selection_draws_sha256": draws,
    }


def compare_prefix(base, changed, cutoff):
    before, before_accounting, before_daily, before_decisions = base
    after, after_accounting, after_daily, after_decisions = changed
    assert before[0]["unknown"] is None and after[0]["unknown"] is None
    assert D(before_accounting["maximum_nav_error_usd"]) == D(after_accounting["maximum_nav_error_usd"]) == 0
    result = {}
    for index, title in ((1, "order_batches"), (2, "fills"), (3, "ledger_marks")):
        rows = [row for row in before[index] if row[0] <= cutoff]
        assert rows == [row for row in after[index] if row[0] <= cutoff], title
        result[title] = len(rows)
    rows = [row for row in before_daily if row["date"] <= cutoff]
    assert rows == [row for row in after_daily if row["date"] <= cutoff]
    assert rows[-1]["date"] == cutoff
    result["independent_daily_rows"] = len(rows)
    for day in (date for date in before_decisions if date <= cutoff):
        weights, audit = before_decisions[day]
        new_weights, new_audit = after_decisions[day]
        assert weights == new_weights
        # Прикладной риск после исполнения заявки последнего сигнала относится уже к будущему.
        audit = {key: value for key, value in audit.items() if day < cutoff or key != "after_trade"}
        new_audit = {key: value for key, value in new_audit.items() if day < cutoff or key != "after_trade"}
        assert audit == new_audit
    result["decisions_and_submitted_weights"] = sum(day <= cutoff for day in before_decisions)
    assert result["decisions_and_submitted_weights"] == sum(day <= cutoff for day in after_decisions)
    result["challenge_independent_nav_error_usd"] = after_accounting["maximum_nav_error_usd"]
    return result


def cash_positive_control(changed, no_cash_shock, protocol):
    key = protocol["cash_security"]
    day = date.fromisoformat(protocol["synthetic_cash_ex_date"])
    holdings = sum((quantity for stamp, asset, quantity, _, _ in changed[0][2] if asset == key and stamp < day), D(0))
    assert holdings > 0
    expected = holdings * D(protocol["synthetic_cash_per_share_increment_usd"])
    last = no_cash_shock[2][-1]
    first = next(row for row in changed[2] if row["date"] == day)
    assert last["date"] == day and D(no_cash_shock[1]["maximum_nav_error_usd"]) == 0
    assert changed[0][2][:len(no_cash_shock[0][2])] == no_cash_shock[0][2]
    assert first["settled_cash_usd"] == last["settled_cash_usd"]
    for field in ("dividend_receivables_usd", "nav_usd"):
        assert first[field] - last[field] == expected, field
    return {"held_shares": str(holdings), "additional_receivable_and_nav_usd": str(expected)}


def experiment(tape, settings, make_design, seed, grid, config, profile, end, native, raw_chooser, protocol):
    base, days, quarter = native(tape, settings, make_design, seed, grid, config, profile, end)
    cutoff = date.fromisoformat(protocol["cutoff_signal"])
    last = date.fromisoformat(protocol["challenge_last_session"])
    changed_tape, economic_inputs = altered_tape(tape, protocol)
    _, _, signals, *_ = gate.through(changed_tape, settings, last)[0]
    assert pd.to_datetime(signals[cutoff].signal_at_utc, utc=True).eq(pd.Timestamp(protocol["cutoff_utc"])).all()
    model_plan = load_json(gate.replay.PROTOCOL)
    rule = load_json(ROOT / model_plan["s06_protocol"])
    windows, release_inputs = altered_windows(signals, rule, min(tape[2]), end, protocol)
    indices = {day: index for index, day in enumerate(tape[2])}
    selection_seed = load_json(gate.PROTOCOL)["selection_seed"]

    with TemporaryDirectory() as directory:
        saved = {}

        @lru_cache(maxsize=2)
        def changed_design(day):
            if day not in saved:
                names, history, law, covariance, targets, factors, digest = gate.design_for(
                    windows[day], rule, config, selection_seed + indices[day]
                )
                file = Path(directory) / f"{day}.npy"
                np.save(file, factors)
                saved[day] = names, history, law, covariance, targets, file, digest
            names, history, law, covariance, targets, file, digest = saved[day]
            return names, history, law, covariance, targets, np.load(file, mmap_mode="r"), digest

        expected = {}
        for day in signals:
            if day <= cutoff:
                original, altered = make_design(day), changed_design(day)
                receipt = design_receipt(original)
                assert receipt == design_receipt(altered)
                assert np.array_equal(original[5], altered[5])
                expected[str(day)] = receipt

        april = date(2018, 4, 30)
        assert make_design(april)[0] == changed_design(april)[0]
        assert not np.array_equal(make_design(april)[1], changed_design(april)[1])
        membership_day = date.fromisoformat(protocol["removed_membership_signal"])
        old_names, new_names = make_design(membership_day)[0], changed_design(membership_day)[0]
        removed = protocol["removed_membership_security"]
        assert removed in old_names and tuple(key for key in old_names if key != removed) == new_names

        with patch.object(gate, "choose_orders", raw_chooser):
            choose = common.development.schedule_hook(profile, config, {seed(day): day for day in signals}, {})
            cash_chooser = common.development.schedule_hook(profile, config, {seed(day): day for day in signals}, {})
        with patch.object(gate, "choose_orders", choose):
            changed, new_days, new_quarter = native(changed_tape, settings, changed_design, seed, grid, config, profile, last)
        assert new_days[-1] == last and new_quarter == new_days
        assert set(base) == set(changed)
        compared = {method: compare_prefix(base[method], changed[method], cutoff) for method in base}

        price_point = date.fromisoformat(protocol["price_session"]), protocol["price_security"]
        for method in ("markowitz", "kelly"):
            old_fill, = [row for row in base[method][0][2] if row[:2] == price_point]
            assert old_fill[2] > 0 and all(row[:2] != price_point for row in changed[method][0][2])
            compared[method]["price_control_original_buy_shares"] = str(old_fill[2])
            compared[method]["price_control_stressed_buy_shares"] = "0"

        cash_day = date.fromisoformat(protocol["synthetic_cash_ex_date"])
        cash_control_tape, cash_settings = gate.through((changed_tape[0], tape[1], *tape[2:]), settings, cash_day)
        with patch.object(gate, "choose_orders", cash_chooser):
            cash_control = gate.ledger_case(
                "markowitz", cash_control_tape, cash_settings, changed_design, seed, grid, config, profile
            )
        positive_cash = cash_positive_control(changed["markowitz"], cash_control, protocol)

    return (base, days, quarter), {
        "input_mutations": {**release_inputs, **economic_inputs},
        "same_design_by_signal": expected,
        "methods": compared,
        "challenge_last_session": str(last),
        "positive_controls": {
            "adjusted_price_changed_april_warmup": True,
            "membership_may_before_width": len(old_names),
            "membership_may_after_width": len(new_names),
            "cash_only_branch_markowitz": positive_cash,
        },
    }


def run():
    protocol = load_json(PROTOCOL)
    archive = common.OUT / "holding_edition.json.gz"
    payload = archive.read_bytes()
    assert sha256(payload).hexdigest() == protocol["reference_archive_sha256"]
    frozen = json.loads(gzip.decompress(payload))
    native, raw_chooser = common.development.evaluate, gate.choose_orders
    findings = []

    def verify(tape, settings, make_design, seed, grid, config, profile, end):
        baseline, receipt = experiment(
            tape, settings, make_design, seed, grid, config, profile, end, native, raw_chooser, protocol
        )
        findings.append(receipt)
        return baseline

    with patch.object(common.development, "evaluate", verify):
        baseline = holding.run()
    assert len(findings) == 1
    assert baseline["completed_common_months"] == frozen["completed_common_months"] == 24
    assert baseline["common_marks"] == frozen["common_marks"] == 503
    assert baseline["coverage"] == frozen["coverage"]
    assert baseline["methods"].keys() == frozen["methods"].keys()
    for method, report in frozen["methods"].items():
        for field in ("daily_common", "orders_common", "fills_common"):
            assert baseline["methods"][method][field] == report[field], (method, field)
    return {
        "protocol": protocol,
        "baseline_common_months": baseline["completed_common_months"],
        "baseline_common_marks": baseline["common_marks"],
        "baseline_methods_exact": sorted(frozen["methods"]),
        **findings[0],
        "files": [file_info(path) for path in (
            PROTOCOL, archive, gate.released.MANIFEST, gate.released.ADMISSIONS, gate.released.BARS,
            gate.released.WINDOWS, Path(common.__file__), Path(gate.__file__), Path(holding.__file__), Path(__file__),
        )],
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    result = run()
    with args.output.open("x") as output:
        json.dump(result, output, indent=2, ensure_ascii=False, allow_nan=False)
        output.write("\n")


if __name__ == "__main__":
    main()

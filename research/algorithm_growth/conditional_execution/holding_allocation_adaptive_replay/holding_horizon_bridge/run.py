"""Сопоставить горизонты удержания и разложить денежные книги P22/P23."""

import json
from argparse import ArgumentParser
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from inspect import getfile
from itertools import pairwise
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from .. import run as p19
from ..fresh_growth_validation import run as p26

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "f03ab23b935b1aad2eef359e22e6dd60885e6e4a6af6ebc4bdf9b6d4b40dbd0a"
RTOL = 4e-12
ATOL = 1e-12
MASKS = p26.MASKS
SIDES = p26.SIDES
FIELDS = p19.CASH_FIELDS


def verify_inputs(*, require_implementation):
    manifest = HERE / "implementation.json"
    implementation_bytes = manifest.read_bytes() if manifest.exists() else None
    if implementation_bytes is None:
        assert not require_implementation
    else:
        implementation = json.loads(implementation_bytes)
        assert set(implementation) == {"protocol.json", "run.py"}
        for name, digest in implementation.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    for name, digest in protocol["workspace_sha256"].items():
        p19.settlement.checked_bytes(p19.ROOT / name, digest)
    p19.settlement.checked_bytes(
        Path(getfile(p19.GATE.replay.s06_paths)),
        protocol["workspace_sha256"]["tools/s06_paths.py"],
    )
    assert protocol["secondary_horizons"] == [21, 252]
    p26_protocol, _ = p26.load_protocol()
    assert set(protocol["states"]) == set(p26_protocol["samples"])
    return (
        protocol,
        p26_protocol,
        None
        if implementation_bytes is None
        else sha256(implementation_bytes).hexdigest(),
    )


def load_protocol():
    protocol, p26_protocol, implementation = verify_inputs(require_implementation=True)
    prior = p19.second.checked_json(
        HERE.parent / "fresh_growth_validation/result.json",
        protocol["inputs_sha256"]["fresh_growth_validation/result.json"],
    )
    assert prior["protocol_sha256"] == p26.PROTOCOL_SHA256
    return protocol, p26_protocol, prior, implementation


def signal_source(protocol26, day, sample):
    """Получить P26 и тот же history/law/порядок без изменения исходника P26."""
    captured = {}
    original_inputs = p19.inputs
    original_design = p19.ANNUAL.year.retry_certified_design
    original_bounded = p19.ANNUAL.bounded_orders

    def record_inputs(parent, accepted, pairs):
        result = original_inputs(parent, accepted, pairs)
        captured["pairs"] = pairs
        captured["dates"] = list(result[0][3])
        return result

    def record_design(*args, **kwargs):
        result = original_design(*args, **kwargs)
        captured["context"] = result
        return result

    def record_bounded(*args, **kwargs):
        choose = original_bounded(*args, **kwargs)

        def wrapped(*cargs, **ckwargs):
            result = choose(*cargs, **ckwargs)
            captured["native_orders"] = result[1]
            return result

        return wrapped

    with (
        patch.object(p19, "inputs", record_inputs),
        patch.object(p19.ANNUAL.year, "retry_certified_design", record_design),
        patch.object(p19.ANNUAL, "bounded_orders", record_bounded),
    ):
        source = p26.signal_source(protocol26, day, sample)
    roster, history, law, *_ = captured["context"]
    names = [key for key, _, _ in sorted(captured["native_orders"])]
    columns = [roster.index(key) for key in names]
    assert np.array_equal(source["law"], law[:, columns])
    return source, history[:, columns], captured["pairs"], captured["dates"]


def summary(logs, losses):
    reference, candidate = (logs[side] for side in SIDES)
    paired = candidate - reference
    count = len(paired)
    mean = float(paired.mean())
    margin = float(t.ppf(0.975, count - 1) * paired.std(ddof=1) / np.sqrt(count))
    es_ref, es_cand = (
        float(p26.p10.expected_shortfall(losses[side], 0.99)) for side in SIDES
    )
    return {
        "paired_mean_log_bps": mean * 10000,
        "mc95_bps": [(mean - margin) * 10000, (mean + margin) * 10000],
        "wins": int((paired > 0).sum()),
        "ties": int((paired == 0).sum()),
        "losses": int((paired < 0).sum()),
        "win_fraction": float((paired > 0).mean()),
        "tie_fraction": float((paired == 0).mean()),
        "loss_fraction": float((paired < 0).mean()),
        "reference_es99": es_ref,
        "candidate_es99": es_cand,
        "es99_candidate_minus_reference": es_cand - es_ref,
    }


def calculate(source, history, sample, actual_h, previous):
    count, chunk, blocks = (
        sample["paths"],
        sample["chunk_paths"],
        sample["blocks_per_path"],
    )
    seeds = range(sample["first_seed"], sample["last_seed"] + 1)
    assert (count, chunk, blocks, len(seeds)) == (16384, 256, 12, 64)
    assert 0 < actual_h <= 252
    horizons = sorted({actual_h, 21, 252})
    values = {
        (h, tag, side): {"logs": np.empty(count), "losses": np.empty(count)}
        for h in horizons
        for tag in MASKS
        for side in SIDES
    }
    terminal_values = {
        (tag, side): {"logs": np.empty(count), "losses": np.empty(count)}
        for tag in MASKS
        for side in SIDES
    }
    digest = sha256()
    max_abs = 0.0
    for i, seed in enumerate(seeds):
        trajectory, starts = p19.GATE.replay.s06_paths.path_factors(
            history, source["law"], 21, blocks, chunk, seed
        )
        terminal, expected_starts = p26.p10.core.terminal_paths(
            source["law"], {"seed": seed, "paths": chunk, "blocks": blocks}
        )
        assert np.array_equal(starts, expected_starts)
        digest.update(np.asarray(starts, dtype="<i8").tobytes())
        final = trajectory[:, -1, :] - 1
        np.testing.assert_allclose(final, terminal, rtol=RTOL, atol=ATOL)
        np.testing.assert_allclose(
            trajectory[:, 20, :] - 1, source["law"][starts[:, 0]], rtol=RTOL, atol=ATOL
        )
        max_abs = max(max_abs, float(np.max(np.abs(final - terminal), initial=0)))
        slices = slice(i * chunk, (i + 1) * chunk)
        for tag in MASKS:
            for side in SIDES:
                package = source["packages"][tag][side]
                terminal_log, terminal_loss, _, _ = p26.p10.fixed_path_metrics(
                    terminal[:, package.columns], package.portfolio
                )
                terminal_values[tag, side]["logs"][slices] = terminal_log
                terminal_values[tag, side]["losses"][slices] = terminal_loss
                for h in horizons:
                    paths = trajectory[:, h - 1, :] - 1
                    logs, losses, _, _ = p26.p10.fixed_path_metrics(
                        paths[:, package.columns], package.portfolio
                    )
                    values[h, tag, side]["logs"][slices] = logs
                    values[h, tag, side]["losses"][slices] = losses
                    if h == 252:
                        np.testing.assert_allclose(
                            logs, terminal_log, rtol=RTOL, atol=ATOL
                        )
                        np.testing.assert_allclose(
                            losses, terminal_loss, rtol=RTOL, atol=ATOL
                        )
    token = digest.hexdigest()
    assert token == previous["fresh_evaluation"]["block_starts_le_i64_sha256"]
    result = {}
    terminal_checks = {}
    for tag in MASKS:
        result[tag] = {}
        for h in horizons:
            logs = {side: values[h, tag, side]["logs"] for side in SIDES}
            losses = {side: values[h, tag, side]["losses"] for side in SIDES}
            result[tag][str(h)] = summary(logs, losses)
        native = summary(
            {side: terminal_values[tag, side]["logs"] for side in SIDES},
            {side: terminal_values[tag, side]["losses"] for side in SIDES},
        )
        stored = previous["fresh_evaluation"]["masks"][tag]
        for field in (
            "paired_mean_log_bps",
            "mc95_bps",
            "reference_es99",
            "candidate_es99",
            "es99_candidate_minus_reference",
        ):
            np.testing.assert_allclose(
                native[field], stored[field], rtol=RTOL, atol=ATOL
            )
        for field in ("wins", "ties", "losses"):
            assert native[field] == stored[field]
        terminal_checks[tag] = {
            "p26_terminal_metrics_match": True,
            "daily_versus_terminal_win_difference": result[tag]["252"]["wins"]
            - native["wins"],
            "daily_versus_terminal_tie_difference": result[tag]["252"]["ties"]
            - native["ties"],
        }
    return {
        "actual_sessions": actual_h,
        "horizons": horizons,
        "block_starts_le_i64_sha256": token,
        "max_terminal_asset_abs_error": max_abs,
        "terminal_checks": terminal_checks,
        "masks": result,
        "actual_all_lower_mc95_positive_and_es99_nonincreasing": (
            result["all"][str(actual_h)]["mc95_bps"][0] > 0
            and result["all"][str(actual_h)]["es99_candidate_minus_reference"] <= 0
        ),
        "fixed_costs": {
            tag: {side: source["packages"][tag][side].cash for side in SIDES}
            for tag in MASKS
        },
    }


def money_bridge(source, state):
    books = source["books"]
    dates = [
        state[key] for key in ("first_execution", "second_signal", "second_execution")
    ]
    names = ("after_first_execution", "at_second_signal", "after_second_execution")
    points = {}
    for label, day in zip(names, dates, strict=True):
        left = books["group_first"]["checkpoints"][day]
        right = books["reference"]["checkpoints"][day]
        components = {field: D(left[field]) - D(right[field]) for field in FIELDS}
        nav = D(left["nav_usd"]) - D(right["nav_usd"])
        assert sum(components.values(), D(0)) == nav
        points[label] = {
            "date": day,
            "nav_delta_usd": nav,
            "component_deltas_usd": components,
        }
    phases = {}
    for first, last in pairwise(names):
        components = {
            field: points[last]["component_deltas_usd"][field]
            - points[first]["component_deltas_usd"][field]
            for field in FIELDS
        }
        delta = points[last]["nav_delta_usd"] - points[first]["nav_delta_usd"]
        assert sum(components.values(), D(0)) == delta
        phases[first + "_to_" + last] = {
            "nav_delta_change_usd": delta,
            "component_changes_usd": components,
        }
    assert (
        sum((phase["nav_delta_change_usd"] for phase in phases.values()), D(0))
        == points[names[-1]]["nav_delta_usd"] - points[names[0]]["nav_delta_usd"]
    )
    return {
        "points": points,
        "phases": phases,
        "interpretation": "Последняя фаза включает переоценку, права и исполнение второй заявки, не является причинным эффектом одного решения",
    }


def run():
    protocol, protocol26, prior, implementation = load_protocol()
    result = {}
    for day, state in protocol["states"].items():
        sample = protocol26["samples"][day]
        assert (
            sample["calendar"] == state["calendar"]
            and sample["source_result"] == state["source_result"]
        )
        source, history, pairs, dates = signal_source(protocol26, day, sample)
        first, second = sorted(pairs)
        assert str(first) == day and str(pairs[first]) == state["first_execution"]
        assert (
            str(second) == state["second_signal"]
            and str(pairs[second]) == state["second_execution"]
        )
        actual_h = sum(pairs[first] < stamp <= second for stamp in dates)
        assert actual_h == state["expected_h"]
        previous = prior["dates"][day]
        assert (
            source["scenario"] == previous["scenario"]
            and source["packet_sha256"] == previous["ordered_packet_sha256"]
        )
        assert (
            source["masks"] == previous["mask_definitions"]
            and source["reserves_usd"] == previous["reserves_usd"]
        )
        archived = p19.second.checked_json(
            HERE.parent / state["source_result"],
            protocol["inputs_sha256"][state["source_result"]],
        )
        result[day] = {
            "holding": calculate(source, history, sample, actual_h, previous),
            "accounting": money_bridge(archived, state),
        }
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "dates": result,
        "scope": "Фиксированные пакеты, заданные маски и условная интерполяция внутри блоков, без рыночного подтверждения",
    }


def self_test():
    logs = {"reference": np.zeros(10), "group_first": np.zeros(10)}
    losses = {side: np.zeros(10) for side in SIDES}
    result = summary(logs, losses)
    assert result["ties"] == 10 and result["mc95_bps"] == [0, 0]
    fields = dict(zip(FIELDS, ("1", "2", "3", "4"), strict=True))
    point = {**fields, "nav_usd": "10"}
    book = {"checkpoints": {"a": point, "b": point, "c": point}}
    bridge = money_bridge(
        {"books": {"group_first": book, "reference": book}},
        {"first_execution": "a", "second_signal": "b", "second_execution": "c"},
    )
    assert all(row["nav_delta_change_usd"] == 0 for row in bridge["phases"].values())
    print("synthetic: paired zero and accounting identity OK")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    mode.add_argument("--preflight", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
        return
    if args.preflight:
        protocol, _, implementation = verify_inputs(require_implementation=False)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "states": sorted(protocol["states"]),
                    "implementation_sha256": implementation,
                },
                ensure_ascii=False,
            )
        )
        return
    with localcontext() as money, threadpool_limits(limits=1):
        money.prec = 40
        result = run()
    body = (
        json.dumps(
            p19.settlement.plain(result), ensure_ascii=False, indent=2, allow_nan=False
        )
        + "\n"
    ).encode()
    path = HERE / "result.json"
    if args.check:
        assert path.read_bytes() == body
    else:
        with path.open("xb") as stream:
            stream.write(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()

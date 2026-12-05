"""Разложить разницу роста P7 на состав при равном номинале и масштаб покупки"""

from argparse import ArgumentParser
from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_fill_stress import run as p7
from tools.s08.risk import expected_shortfall
from tools.s09.partial_fill_envelope import terminal_paths


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "915d2b7e97699ecd423e85d799ee36d80cc8d8c1c46da7d4245d1a8b0a066d82"
TOLERANCE = 2e-13


def checked(path, checksum):
    body = path.read_bytes()
    if sha256(body).hexdigest() != checksum:
        raise ValueError(f"Закрепленная контрольная сумма не совпала: {path}")
    return body


@dataclass
class Arm:
    columns: list
    exposure: np.ndarray
    postfill_nav_fraction: float
    cash: dict


def matched_arm(masked, multiplier, nav):
    if not 0 <= multiplier <= 1:
        raise ValueError("Доля исходного объема должна быть в пределах от 0 до 1")
    cash = masked.cash
    original_values = [marked for marked, _ in masked.portfolio.exact_positions]
    values = [marked * multiplier for marked in original_values]
    matched_mark = sum(values, Fraction(0)) * nav
    assert matched_mark == Fraction(cash["marked_usd"]) * multiplier
    total_cost = sum((cost * multiplier * nav for _, cost in masked.portfolio.exact_positions), Fraction(0))
    limit_notional = Fraction(cash["limit_notional_usd"]) * multiplier
    commission = Fraction(cash["fee_usd"]) * multiplier
    paid = limit_notional + commission
    assert paid == Fraction(cash["paid_usd"]) * multiplier == matched_mark + total_cost
    postfill_nav = nav - paid + matched_mark
    assert 0 <= paid <= nav and postfill_nav > 0
    if matched_mark:
        original_sum = sum(original_values)
        scaled_sum = matched_mark / nav
        assert all(before / original_sum == after / scaled_sum for before, after in zip(original_values, values, strict=True))
    receipt = {
        "multiplier": str(multiplier), "filled_names": len(masked.columns),
        "shares": str(Fraction(cash["shares"]) * multiplier), "marked_usd": str(matched_mark),
        "limit_notional_usd": str(limit_notional), "fee_usd": str(commission), "paid_usd": str(paid),
        "settled_cash_usd": str(nav - paid), "postfill_nav_usd": str(postfill_nav),
    }
    return Arm(masked.columns, np.array(values, dtype=float), float(postfill_nav / nav), receipt)


def inputs(plan):
    base = HERE.parent
    sources = {
        "p7_protocol": "holding_allocation_fill_stress/protocol.json",
        "p7_result": "holding_allocation_fill_stress/result.json",
        "p7_code": "holding_allocation_fill_stress/run.py",
        "p3_code": "holding_allocation_growth_precision/run.py",
        "p2_result": "holding_allocation_growth_floor/result.json",
        "input": "holding_allocation_transfer/input.json",
        "law": "holding_allocation_transfer/law.npz",
    }
    frozen = plan["frozen_sha256"]
    assert frozen.keys() == sources.keys()
    bodies = {k: checked(base / path, frozen[k]) for k, path in sources.items()}
    prior_plan, prior = json.loads(bodies["p7_protocol"]), json.loads(bodies["p7_result"])
    snapshot = json.loads(bodies["input"])
    assert prior["protocol_sha256"] == frozen["p7_protocol"]
    assert prior["source_revision"] == prior_plan["source_revision"] == plan["source_revision"]
    assert (prior["signal"], prior["execution"]) == (plan["signal"], plan["execution"])
    assert list(prior_plan["masks"]) == plan["masks"] == list(prior["cash_by_mask"])
    assert prior["fresh_common_paths"]["block_starts_le_i64_sha256"] == plan["sample"]["block_starts_le_i64_sha256"]
    nav = Fraction(snapshot["capital_usd"])
    assert nav == Fraction(snapshot["settled_cash_usd"]) == 100000
    law, packages, *_ = p7.frozen_packages(prior_plan)
    portfolios = {}
    targets = {}
    for mask, sides in packages.items():
        assert {key: pkg.cash for key, pkg in sides.items()} == prior["cash_by_mask"][mask]
        marked = {key: Fraction(pkg.cash["marked_usd"]) for key, pkg in sides.items()}
        target = min(marked.values())
        targets[mask] = str(target)
        portfolios[mask] = {}
        for side, package in sides.items():
            share = target / marked[side] if marked[side] else Fraction(1)
            original = matched_arm(package, Fraction(1), nav)
            equal = matched_arm(package, share, nav)
            assert Fraction(equal.cash["marked_usd"]) == target
            portfolios[mask][side] = (original, equal)
        assert any(Fraction(equal.cash["multiplier"]) == 1 for _, equal in portfolios[mask].values())
    return law, portfolios, targets, prior


def sample_metrics(law, portfolios, plan):
    n = plan["paths"]
    chunk = plan["chunk_paths"]
    seeds = range(plan["first_seed"], plan["last_seed"] + 1)
    assert n == 65536 == chunk * len(seeds) and plan["blocks"] == 12
    arrays = {
        mask: {side: [(np.zeros(n), np.zeros(n)) for _ in arms] for side, arms in book.items()}
        for mask, book in portfolios.items()
    }
    starts_hash = sha256()
    for index, seed in enumerate(seeds):
        paths, starts = terminal_paths(law, {"paths": chunk, "blocks": plan["blocks"], "seed": seed})
        starts_hash.update(starts.astype("<i8", copy=False).tobytes())
        sl = slice(index * chunk, (index + 1) * chunk)
        for mask, sides in portfolios.items():
            for side, arms in sides.items():
                selected = paths[:, arms[0].columns]
                for arm, (logs, loss) in zip(arms, arrays[mask][side], strict=True):
                    terminal_mark_change = selected @ arm.exposure
                    end_nav_ratio = arm.postfill_nav_fraction + terminal_mark_change
                    assert np.isfinite(end_nav_ratio).all() and (end_nav_ratio > 0).all()
                    logs[sl] = np.log(end_nav_ratio)
                    loss[sl] = -terminal_mark_change / arm.postfill_nav_fraction
    assert starts_hash.hexdigest() == plan["block_starts_le_i64_sha256"]
    return arrays


def mean_interval(values, critical):
    mean = float(values.mean())
    half = float(critical * values.std(ddof=1) / np.sqrt(len(values)))
    return {"mean": mean, "mc95": [mean - half, mean + half]}


def summarize_case(mask, arms, arrays, previous, critical):
    original_u, matched_u = arrays[p7.UNIFORM]
    original_g, matched_g = arrays[p7.CANDIDATE]
    initial = original_g[0] - original_u[0]
    matched = matched_g[0] - matched_u[0]
    scale_g = original_g[0] - matched_g[0]
    scale_u = original_u[0] - matched_u[0]
    scale = scale_g - scale_u
    residual = initial - matched - scale
    assert np.abs(residual).max() < TOLERANCE
    if mask in ("none", "all"):
        assert not scale_g.any() and not scale_u.any()
    if mask == "none":
        assert not initial.any() and not matched.any()
    for side, series in ((p7.CANDIDATE, scale_g), (p7.UNIFORM, scale_u)):
        if Fraction(arms[side][1].cash["multiplier"]) == 1:
            assert not series.any()
    effects = {name: mean_interval(series, critical) for name, series in (
        ("original_pair", initial), ("matched_composition", matched),
        ("candidate_scale", scale_g), ("reference_scale", scale_u),
        ("scale_difference", scale), ("scale_minus_composition", scale - matched),
    )}
    np.testing.assert_allclose(effects["original_pair"]["mean"], previous["mean_paired_net_log_delta"],
                               rtol=0, atol=TOLERANCE)
    np.testing.assert_allclose(effects["original_pair"]["mc95"], previous["mc95_paired_net_log_interval"],
                               rtol=0, atol=TOLERANCE)
    risk = {}
    for side in (p7.UNIFORM, p7.CANDIDATE):
        orig, eq = arrays[side]
        orig_es, eq_es = expected_shortfall(orig[1], .99), expected_shortfall(eq[1], .99)
        assert abs(orig_es - previous["packages"][side]["fixed_fill_post_es99"]) <= TOLERANCE
        risk[side] = {"original": orig_es, "matched": eq_es}
    risk["matched_candidate_minus_reference"] = risk[p7.CANDIDATE]["matched"] - risk[p7.UNIFORM]["matched"]
    old_mean, matched_mean, scale_mean = (effects[key]["mean"] for key in
                                         ("original_pair", "matched_composition", "scale_difference"))
    return {
        "cash": {s: {"original": a.cash, "matched": b.cash} for s, (a, b) in arms.items()},
        "growth": effects, "fixed_fill_post_es99": risk,
        "decomposition_residual_mean": float(residual.mean()),
        "decomposition_residual_max_abs": float(np.abs(residual).max()),
        "signed_scale_share_of_mean_original": scale_mean / old_mean if old_mean else None,
        "predominant_negative_scale_component": old_mean < 0 and scale_mean < 0 and abs(scale_mean) > abs(matched_mean),
    }


def run():
    plan = json.loads(checked(HERE / "protocol.json", PROTOCOL_SHA256))
    law, portfolios, targets, previous = inputs(plan)
    metrics = sample_metrics(law, portfolios, plan["sample"])
    critical = float(t.ppf(.975, plan["sample"]["paths"] - 1))
    rows = {mask: summarize_case(mask, arms, metrics[mask], previous["fresh_common_paths"]["masks"][mask], critical)
            for mask, arms in portfolios.items()}
    return {
        "protocol_sha256": PROTOCOL_SHA256, "frozen_sha256": plan["frozen_sha256"],
        "source_revision": plan["source_revision"], "signal": plan["signal"], "execution": plan["execution"],
        "same_p7_sample": plan["sample"], "matched_marked_budget_usd": targets, "masks": rows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, default=HERE / "result.json")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run()
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    if args.check:
        if body != args.output.read_bytes():
            raise ValueError("Результат не совпал при повторе")
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()

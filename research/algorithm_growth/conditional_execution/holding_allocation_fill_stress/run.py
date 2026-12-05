"""Сравнить одни и те же пропуски исполнения для двух фиксированных пакетов P3"""

from argparse import ArgumentParser
from dataclasses import dataclass
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from research.algorithm_growth.conditional_execution.holding_allocation_growth_precision import run as p3
from tools.s08.risk import expected_shortfall
from tools.s09 import partial_fill_envelope as core


HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "20d800f0aed8f17ecc01e6940158e0c137560c308025e960b4c635d299523443"
P1_RESULT_SHA256 = "528513a840e34e9e7b47df0de70d4889d6548d0dd99789c0280a4a94340ddd76"
UNIFORM, CANDIDATE = p3.PACKAGES
THRESHOLD = Fraction(1, 10)


def canonical_hash(value):
    body = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    return sha256(body).hexdigest()


def checked(path, checksum):
    body = path.read_bytes()
    if sha256(body).hexdigest() != checksum:
        raise ValueError(f"Изменился закрепленный вход {path}")
    return body


@dataclass
class MaskedPackage:
    columns: list
    portfolio: p3.Portfolio
    cash: dict


def masked_package(lots, admitted, marks, limits, costs, fee, nav, original_reserve):
    columns = [i for i in range(len(lots)) if admitted[i] and lots[i] > 0]
    q = [lots[i] for i in columns]
    selected_marks = [marks[i] for i in columns]
    selected_costs = [costs[i] for i in columns]
    marked = sum((lots[i] * marks[i] for i in columns), Decimal(0))
    limit_notional = sum((lots[i] * limits[i] for i in columns), Decimal(0))
    commission = limit_notional * fee
    paid = limit_notional + commission
    postfill_nav = nav + marked - paid
    assert 0 <= paid <= original_reserve <= nav and postfill_nav > 0
    cash = {
        "filled_names": len(columns), "shares": sum(q), "marked_usd": str(marked),
        "limit_notional_usd": str(limit_notional), "fee_usd": str(commission),
        "all_orders_initial_reserve_usd": str(original_reserve), "paid_usd": str(paid),
        "settled_cash_after_cancellation_usd": str(nav - paid), "postfill_nav_usd": str(postfill_nav),
    }
    return MaskedPackage(columns, p3.prepare_portfolio(q, selected_marks, selected_costs, nav), cash)


def frozen_packages(setup):
    base = HERE.parent
    hashes = setup["frozen_sha256"]
    p3_dir = base / "holding_allocation_growth_precision"
    p2_dir = base / "holding_allocation_growth_floor"
    p1_dir = base / "holding_allocation_transfer"
    old_plan = json.loads(checked(p3_dir / "protocol.json", hashes["p3_protocol"]))
    old_result = json.loads(checked(p3_dir / "result.json", hashes["p3_result"]))
    p2_result = json.loads(checked(p2_dir / "result.json", hashes["p2_result"]))
    p1_result = json.loads(checked(p1_dir / "result.json", P1_RESULT_SHA256))
    raw = json.loads(checked(p1_dir / "input.json", hashes["input"]))
    with np.load(BytesIO(checked(p1_dir / "law.npz", hashes["law"])), allow_pickle=False) as archive:
        law = archive["block_returns"]

    assert old_result["protocol_sha256"] == hashes["p3_protocol"]
    assert old_plan["p2_result_sha256"] == hashes["p2_result"]
    assert old_plan["input_sha256"] == old_result["input_sha256"] == hashes["input"]
    assert old_plan["law_sha256"] == old_result["law_sha256"] == raw["law_sha256"] == hashes["law"]
    assert old_plan["positive_lots_sha256"] == setup["positive_lots_sha256"]
    case, = [row for row in p2_result["cases"] if row["id"] == "mar2017"]
    assert case["signal"] == old_result["signal"] == setup["signal"] == raw["signal"]
    assert raw["execution"] == setup["execution"]
    assert (UNIFORM, CANDIDATE) == (setup["packages"]["reference"], setup["packages"]["candidate"])
    assert old_result["full_new_sample"]["paths"] == old_plan["sample"]["paths"] == 65536
    assert raw["fee_bps"] == 3
    orders = raw["orders"]
    ids = [row["security_id"] for row in orders]
    assert len(set(ids)) == len(ids) == law.shape[1] == 236 and law.shape[0] == 232
    assert np.isfinite(law).all() and (law > -1).all()
    nav = Decimal(raw["capital_usd"])
    assert nav == Decimal(raw["settled_cash_usd"]) == 100000
    fee = Decimal(raw["fee_bps"]) / 10000
    marks = [Decimal(row["mark_usd"]) for row in orders]
    limits = [Decimal(row["limit_usd"]) for row in orders]
    costs = [price * (1 + fee) - mark for price, mark in zip(limits, marks, strict=True)]
    vectors = {}
    for name in (UNIFORM, CANDIDATE):
        positive = case["packages"][name]["positive_lots"]
        assert canonical_hash(positive) == setup["positive_lots_sha256"][name]
        assert positive.keys() <= set(ids) and all(type(q) is int and q > 0 for q in positive.values())
        vectors[name] = [positive.get(key, 0) for key in ids]
    fewer = [a < b for a, b in zip(vectors[CANDIDATE], vectors[UNIFORM], strict=True)]
    masks = {
        "none": [False] * len(ids), "all": [True] * len(ids),
        "candidate_fewer": fewer, "candidate_at_least": [not bit for bit in fewer],
    }
    assert masks.keys() == setup["masks"].keys()
    packages = {}
    for tag, admitted in masks.items():
        allowed = sorted(key for key, bit in zip(ids, admitted, strict=True) if bit)
        assert len(allowed) == setup["masks"][tag]["allowed_names"]
        assert canonical_hash(allowed) == setup["masks"][tag]["sorted_allowed_ids_sha256"]
        packages[tag] = {
            name: masked_package(lots, admitted, marks, limits, costs, fee, nav,
                                 Decimal(old_result["execution_receipts"][name]["reserved_usd"]))
            for name, lots in vectors.items()
        }
    for name in (UNIFORM, CANDIDATE):
        zero = packages["none"][name]
        assert not zero.columns and not zero.portfolio.exposure.size and zero.portfolio.transition_total == 0
        assert Decimal(zero.cash["paid_usd"]) == 0
        assert Decimal(zero.cash["postfill_nav_usd"]) == Decimal(zero.cash["settled_cash_after_cancellation_usd"]) == nav
        full = packages["all"][name].cash
        assert Decimal(full["marked_usd"]) == Decimal(old_plan["execution_contract"]["marked_budget_usd"])
        assert Decimal(full["paid_usd"]) == Decimal(full["all_orders_initial_reserve_usd"])
        for field in ("filled_names", "shares", "marked_usd", "limit_notional_usd", "fee_usd", "paid_usd"):
            total = sum(Decimal(packages[tag][name].cash[field]) for tag in ("candidate_fewer", "candidate_at_least"))
            assert total == Decimal(full[field])
    return law, packages, raw["scenario"], case, p1_result, old_plan, old_result


def row_keys(starts):
    # Номера 232 блоков представимы одним байтом, порядок 12 индексов существенен
    return {row.tobytes() for row in np.asarray(starts, dtype=np.uint8)}


def earlier_draws(scenario, p1, p2):
    blocks = scenario["horizon_sessions"] // scenario["block_sessions"]
    chunk = scenario["chunk_paths"]
    assert (blocks, chunk) == (12, 256)
    schedule = [(scenario["selection_seed"], 768)]
    for old in (p1, p2):
        assert old["evaluation_paths"] == 4096
        schedule.extend((old["evaluation_seed"] + i, chunk) for i in range(4096 // chunk))
    keys = set()
    for seed, count in schedule:
        starts = np.random.default_rng(seed).integers(0, 232, (count, blocks))
        keys.update(row_keys(starts))
    return keys, {seed for seed, _ in schedule}


@dataclass
class PathMetrics:
    logs: np.ndarray
    fixed_loss: np.ndarray
    envelope: np.ndarray
    strict: int = 0
    borderline: int = 0


def evaluate(law, packages, masks, seeds, chunk, known_paths, fresh):
    rows = len(seeds) * chunk
    records = {
        tag: {side: PathMetrics(np.zeros(rows), np.zeros(rows), np.zeros(rows)) for side in p3.PACKAGES}
        for tag in masks
    }
    start_hash = sha256()
    sampled_keys = set()
    for i, seed in enumerate(seeds):
        paths, starts = core.terminal_paths(law, {"seed": seed, "paths": chunk, "blocks": 12})
        keys = row_keys(starts)
        if fresh and (len(keys) != chunk or keys & known_paths or keys & sampled_keys):
            raise ValueError("Совпали комбинации стартов блоков, новый расчет остановлен")
        sampled_keys.update(keys)
        start_hash.update(np.asarray(starts, dtype="<i8").tobytes())
        sl = slice(i * chunk, (i + 1) * chunk)
        for tag in masks:
            for side, masked in packages[tag].items():
                if not masked.columns:
                    # Нулевой пакет тождественно сохраняет начальный NAV
                    continue
                selected = paths[:, masked.columns]
                portfolio = masked.portfolio
                envelope, logs, strict, borderline = p3.path_outcomes(selected, portfolio, THRESHOLD)
                fixed = -(selected @ portfolio.exposure) / (1 - portfolio.transition_total)
                assert np.all(envelope >= fixed - 2e-13)
                metrics = records[tag][side]
                metrics.logs[sl], metrics.fixed_loss[sl], metrics.envelope[sl] = logs, fixed, envelope
                metrics.strict += int(strict.sum())
                metrics.borderline += borderline

    zero = records["none"]
    for metrics in zero.values():
        assert np.all(metrics.logs == 0) and np.all(metrics.fixed_loss == 0) and np.all(metrics.envelope == 0)
    if fresh:
        for side in p3.PACKAGES:
            partial = sum(np.expm1(records[tag][side].logs) for tag in ("candidate_fewer", "candidate_at_least"))
            np.testing.assert_allclose(partial, np.expm1(records["all"][side].logs), rtol=0, atol=3e-13)

    summaries = {}
    critical = float(t.ppf(.975, rows - 1))
    for tag, sides in records.items():
        results = {}
        for side, metrics in sides.items():
            results[side] = {
                "mean_net_log_return": float(metrics.logs.mean()),
                "fixed_fill_post_es99": expected_shortfall(metrics.fixed_loss, .99),
                "eligible_fractional_envelope_post_es99": expected_shortfall(metrics.envelope, .99),
                "envelope_strict_above_10pct": metrics.strict, "borderline_paths": metrics.borderline,
            }
        paired = sides[CANDIDATE].logs - sides[UNIFORM].logs
        mean = float(paired.mean())
        margin = critical * float(paired.std(ddof=1)) / np.sqrt(rows)
        low, high = float(mean - margin), float(mean + margin)
        if tag == "none":
            assert mean == low == high == 0.0
            sign = "structural_zero"
        elif low > 0:
            sign = "positive"
        elif high < 0:
            sign = "negative"
        else:
            sign = "uncertain"
        summaries[tag] = {
            "packages": results, "mean_paired_net_log_delta": mean,
            "mc95_paired_net_log_interval": [low, high], "conditional_sign": sign,
        }
    receipt = {"paths": rows, "first_seed": seeds[0], "last_seed": seeds[-1],
               "block_starts_le_i64_sha256": start_hash.hexdigest(), "masks": summaries}
    return receipt, sampled_keys


def check_original(receipt, old):
    assert receipt["block_starts_le_i64_sha256"] == old["block_starts_le_i64_sha256"]
    fixed = receipt["masks"]["all"]
    previous = old["full_new_sample"]
    for side in p3.PACKAGES:
        current, original = fixed["packages"][side], previous["packages"][side]
        assert current["envelope_strict_above_10pct"] == original["strict_exceedance_paths_certified"]
        np.testing.assert_allclose(
            [current["mean_net_log_return"], current["eligible_fractional_envelope_post_es99"]],
            [original["mean_net_log_full_execution"], original["envelope_post"]["es"]], rtol=0, atol=2e-13,
        )
    for field in ("mean_paired_net_log_delta", "mc95_paired_net_log_interval"):
        np.testing.assert_allclose(fixed[field], previous["comparison"][field], rtol=0, atol=2e-13)


def run():
    setup = json.loads(checked(HERE / "protocol.json", PROTOCOL_SHA256))
    law, packages, scenario, p2, p1, old_plan, old_result = frozen_packages(setup)
    prior_keys, prior_seeds = earlier_draws(scenario, p1, p2)
    historical = old_plan["sample"]
    old_seeds = list(range(historical["first_seed"], historical["last_seed"] + 1))
    old_receipt, old_keys = evaluate(law, packages, ("none", "all"), old_seeds, historical["chunk_paths"],
                                     prior_keys, fresh=False)
    check_original(old_receipt, old_result)
    new = setup["fresh_sample"]
    seeds = list(range(new["first_seed"], new["last_seed"] + 1))
    assert set(seeds).isdisjoint(prior_seeds | set(old_seeds))
    assert canonical_hash(seeds) == new["seed_schedule_sha256"]
    assert len(seeds) * new["chunk_paths"] == new["paths"] == 65536
    assert new["block_count"] == 12 and new["chunk_paths"] == historical["chunk_paths"] == 256
    excluded = prior_keys | old_keys
    fresh, new_keys = evaluate(law, packages, tuple(setup["masks"]), seeds, new["chunk_paths"], excluded, fresh=True)
    assert len(new_keys) == new["paths"] and new_keys.isdisjoint(excluded)
    signed = {tag: result["conditional_sign"] for tag, result in fresh["masks"].items()}
    return {
        "protocol_sha256": PROTOCOL_SHA256, "signal": setup["signal"], "execution": setup["execution"],
        "source_revision": setup["source_revision"], "frozen_sha256": setup["frozen_sha256"],
        "cash_by_mask": {tag: {side: value.cash for side, value in group.items()} for tag, group in packages.items()},
        "p3_full_and_cash_replay": old_receipt,
        "draw_overlap": {"excluded_distinct_paths": len(excluded), "fresh_distinct_paths": len(new_keys),
                         "shared_paths": 0},
        "fresh_common_paths": fresh,
        "both_partial_and_full_lower_mc95_positive": all(signed[tag] == "positive" for tag in
                                                         ("candidate_fewer", "candidate_at_least", "all")),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--output", type=Path, default=HERE / "result.json")
    args = parser.parse_args()
    with threadpool_limits(limits=1):
        result = run()
    body = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode()
    if args.check:
        if args.output.read_bytes() != body:
            raise ValueError("Квитанция не совпала с воспроизведением")
    else:
        args.output.write_bytes(body)
    print(sha256(body).hexdigest())


if __name__ == "__main__":
    main()

"""Новые Монте-Карло пути для двух заранее выбранных пар первых заявок."""

import json
from argparse import ArgumentParser
from datetime import date
from decimal import Decimal as D
from decimal import localcontext
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

import numpy as np
from scipy.stats import t
from threadpoolctl import threadpool_limits

from ...holding_allocation_fill_stress import run as p7
from ...holding_allocation_group_budget import run as p10
from .. import run as p19
from ..exact_transfer import run as p23

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "e215ff0e286ed5ed865d42bbb3d9bc2a6b79b164c5e67188354c16e6390585d8"
MASKS = (*p10.GROUPS, "all")
SIDES = ("reference", "group_first")


def checked_json(path, digest):
    return p19.second.checked_json(path, digest)


def load_protocol():
    implementation_bytes = (HERE / "implementation.json").read_bytes()
    implementation = json.loads(implementation_bytes)
    assert set(implementation) == {"protocol.json", "run.py"}
    for name, digest in implementation.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    assert protocol["inputs_sha256"]["protocol.json"] == p19.PROTOCOL_SHA256
    assert set(protocol["samples"]) == {"2021-02-26", "2021-04-30"}
    return protocol, sha256(implementation_bytes).hexdigest()


def row_keys(starts):
    """Сохранить полные индексы, не сужая их до одного байта."""
    return {row.tobytes() for row in np.asarray(starts, dtype="<i8")}


def previous_draws(law_rows, design_seed, evaluation_seed, config):
    block = config["block_sessions"]
    blocks = config["sessions_per_year"] // block
    assert (
        blocks == 12
        and config["selection_paths"] == 768
        and config["evaluation_paths"] == 4096
    )
    schedule = [(design_seed, 768)] + [(evaluation_seed + i, 256) for i in range(16)]
    parts = [
        np.random.default_rng(seed).integers(0, law_rows, (count, blocks))
        for seed, count in schedule
    ]
    all_keys = set()
    for rows in parts:
        keys = row_keys(rows)
        assert len(keys) == len(rows) and not keys & all_keys
        all_keys.update(keys)
    return all_keys, {seed for seed, _ in schedule}


def first_orders(book, day):
    rows = book["execution"][str(day)]["orders"]
    orders = [(row["security_id"], D(row["lots"]), D(row["limit_usd"])) for row in rows]
    assert len({key for key, _, _ in orders}) == len(orders)
    assert all(q > 0 and q == int(q) and limit > 0 for _, q, limit in orders)
    return orders


def signal_source(protocol, day_string, sample):
    """Восстановить сигнальные входы и native пакет, не используя исполнения."""
    if sample["calendar"] == "p19":
        parent, accepted, pairs = p19.load_protocol()
    elif sample["calendar"] == "p23":
        _, parent, accepted, pairs, *_ = p23.prepare()
    else:
        raise ValueError("Неизвестный календарь")
    day = date.fromisoformat(day_string)
    assert day == min(pairs) and parent["market"]["positions_at_start"] == {}
    (
        tape,
        settings,
        models,
        _,
        config,
        rule,
        profile,
        grid,
        design_seed,
        evaluation_seed,
    ) = p19.inputs(parent, accepted, pairs)
    assert D(settings["initial_capital_usd"]) == D(100000)
    nav = cash = D(100000)
    fee = D(parent["market"]["fee_bps"]) / 10000
    band = D(settings["limit_band"])
    retries = []
    context = p19.ANNUAL.year.retry_certified_design(
        models[day], rule, config, design_seed[day], retries
    )
    scenario = p19.verify_draws(design_seed[day], evaluation_seed[day], context, config)
    source = checked_json(
        HERE.parent / sample["source_result"],
        protocol["inputs_sha256"][sample["source_result"]],
    )
    assert source["scenarios"][day_string] == scenario
    prices = {
        key: D(str(value))
        for key, value in tape[2][day]
        .set_index("security_id")
        .close_nominal_candidate_usd.items()
    }
    chooser = p19.ANNUAL.bounded_orders(
        profile,
        config,
        {evaluation_seed[day]: day},
        D(parent["policy_settings"]["target_equity_cap"]),
        grid,
    )
    with patch.object(
        p19.GATE,
        "independent_assess",
        p19.cash_prefix.DEVELOPMENT.active_independent_assess,
    ):
        _, native_orders, native_audit = chooser(
            context,
            profile,
            config,
            "equal",
            {},
            prices,
            nav,
            cash,
            fee,
            band,
            grid,
            evaluation_seed[day],
        )
    assert native_audit["status"] == p19.cash_prefix.PASS
    assert native_orders and all(q > 0 and q == int(q) for _, q, _ in native_orders)
    names = [key for key, _, _ in sorted(native_orders)]
    assert len(names) == len(set(names))
    native = {key: (int(q), limit) for key, q, limit in native_orders}
    native_summary = p19.settlement.plain(p19.order_summary(native_orders, prices, fee))
    books = source["books"]
    orders = {side: first_orders(books[side], day) for side in SIDES}
    for side in SIDES:
        decision = books[side]["decisions"][day_string]
        assert decision["native_order_summary"] == native_summary
        assert (
            decision["signal_positions"] == {} and D(decision["signal_nav_usd"]) == nav
        )
        assert D(decision["settled_cash_on_signal_usd"]) == cash
        assert (
            p19.settlement.plain(p19.order_summary(orders[side], prices, fee))
            == decision["order_summary"]
        )
        assert all(
            key in native and limit == native[key][1] and int(q) <= native[key][0]
            for key, q, limit in orders[side]
        )
    assert orders["reference"] != orders["group_first"]
    roster, _, law, _, _, _, _ = context
    columns = [roster.index(key) for key in names]
    marks = [prices[key] for key in names]
    limits = [native[key][1] for key in names]
    original = [native[key][0] for key in names]
    costs = [
        limit * (1 + fee) - mark for limit, mark in zip(limits, marks, strict=True)
    ]
    assert all(mark > 0 and cost >= 0 for mark, cost in zip(marks, costs, strict=True))
    order_sizes = {side: {key: q for key, q, _ in orders[side]} for side in SIDES}
    vectors = {
        side: [int(order_sizes[side].get(key, 0)) for key in names] for side in SIDES
    }
    maximum = max(q * mark for q, mark in zip(vectors["reference"], marks, strict=True))
    caps = [
        min(q, int(maximum // mark)) for q, mark in zip(original, marks, strict=True)
    ]
    assert all(
        q <= cap for side in SIDES for q, cap in zip(vectors[side], caps, strict=True)
    )
    ordering = sorted(
        range(len(names)), key=lambda i: (marks[i] * original[i], names[i])
    )
    midpoint = len(ordering) // 2
    groups = {
        p10.GROUPS[0]: ordering[:midpoint],
        p10.GROUPS[1]: ordering[midpoint:],
        "all": list(range(len(names))),
    }
    budgets = {
        tag: {
            side: sum((D(vectors[side][i]) * marks[i] for i in indices), D(0))
            for side in SIDES
        }
        for tag, indices in groups.items()
    }
    assert all(row["reference"] == row["group_first"] for row in budgets.values())
    reserves = {
        side: sum(
            (
                D(q) * limit * (1 + fee)
                for q, limit in zip(vectors[side], limits, strict=True)
            ),
            D(0),
        )
        for side in SIDES
    }
    assert all(0 <= reserve <= cash for reserve in reserves.values())
    packages = {}
    mask_receipts = {}
    for tag, indices in groups.items():
        allowed = set(indices)
        mask = [i in allowed for i in range(len(names))]
        packages[tag] = {
            side: p7.masked_package(
                vectors[side], mask, marks, limits, costs, fee, nav, reserves[side]
            )
            for side in SIDES
        }
        assert all(
            D(packages[tag][side].cash["marked_usd"]) == budgets[tag][side]
            for side in SIDES
        )
        mask_receipts[tag] = {
            "allowed_names": len(indices),
            "ordered_ids_sha256": p7.canonical_hash([names[i] for i in indices]),
            "marked_budget_usd": str(budgets[tag]["reference"]),
        }
    old_keys, old_seeds = previous_draws(
        len(law), design_seed[day], evaluation_seed[day], config
    )
    return {
        "day": day_string,
        "law": law[:, columns],
        "law_rows": len(law),
        "packages": packages,
        "scenario": scenario,
        "retries": retries,
        "old_keys": old_keys,
        "old_seeds": old_seeds,
        "masks": mask_receipts,
        "packet_sha256": {
            side: p7.canonical_hash(
                [[key, str(q), str(limit)] for key, q, limit in orders[side]]
            )
            for side in SIDES
        },
        "native_order_count": len(native_orders),
        "native_summary": native_summary,
        "maximum_reference_buy_marked_usd": str(maximum),
        "caps_checked": len(caps),
        "reserves_usd": {side: str(value) for side, value in reserves.items()},
    }


def simulate(source, sample, prohibited_keys, prohibited_seeds, seen):
    count, chunk, blocks = (
        sample["paths"],
        sample["chunk_paths"],
        sample["blocks_per_path"],
    )
    seeds = list(range(sample["first_seed"], sample["last_seed"] + 1))
    assert (count, chunk, blocks, len(seeds)) == (16384, 256, 12, 64)
    assert not set(seeds) & prohibited_seeds
    risk = {
        (tag, side): {"logs": np.empty(count), "losses": np.empty(count)}
        for tag in MASKS
        for side in SIDES
    }
    digest = sha256()
    for i, seed in enumerate(seeds):
        paths, starts = p10.core.terminal_paths(
            source["law"], {"seed": seed, "paths": chunk, "blocks": blocks}
        )
        keys = row_keys(starts)
        if len(keys) != chunk or keys & (prohibited_keys | seen):
            raise ValueError("Пересечение полных последовательностей блоков")
        seen.update(keys)
        digest.update(np.asarray(starts, dtype="<i8").tobytes())
        rows = slice(i * chunk, (i + 1) * chunk)
        for (tag, side), record in risk.items():
            package = source["packages"][tag][side]
            logs, losses, _, _ = p10.fixed_path_metrics(
                paths[:, package.columns], package.portfolio
            )
            record["logs"][rows], record["losses"][rows] = logs, losses
    results = {}
    for tag in MASKS:
        ref, cand = (risk[tag, side] for side in SIDES)
        paired = cand["logs"] - ref["logs"]
        mean = float(paired.mean())
        margin = float(t.ppf(0.975, count - 1) * paired.std(ddof=1) / np.sqrt(count))
        es_ref, es_cand = (
            float(p10.expected_shortfall(row["losses"], 0.99)) for row in (ref, cand)
        )
        results[tag] = {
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
            "reference_cash": source["packages"][tag]["reference"].cash,
            "candidate_cash": source["packages"][tag]["group_first"].cash,
        }
    all_mask = results["all"]
    return {
        "paths": count,
        "first_seed": seeds[0],
        "last_seed": seeds[-1],
        "block_starts_le_i64_sha256": digest.hexdigest(),
        "masks": results,
        "all_lower_mc95_positive_and_es99_nonincreasing": all_mask["mc95_bps"][0] > 0
        and all_mask["es99_candidate_minus_reference"] <= 0,
    }


def run():
    protocol, implementation = load_protocol()
    sources = {
        day: signal_source(protocol, day, sample)
        for day, sample in protocol["samples"].items()
    }
    old_keys = set().union(*(source["old_keys"] for source in sources.values()))
    old_seeds = set().union(*(source["old_seeds"] for source in sources.values()))
    fresh_seeds = [
        seed
        for sample in protocol["samples"].values()
        for seed in range(sample["first_seed"], sample["last_seed"] + 1)
    ]
    assert (
        len(fresh_seeds) == len(set(fresh_seeds)) and not set(fresh_seeds) & old_seeds
    )
    seen = set()
    output = {}
    for day, sample in protocol["samples"].items():
        source = sources[day]
        output[day] = {
            "scenario": source["scenario"],
            "solver_retries": source["retries"],
            "mask_definitions": source["masks"],
            "ordered_packet_sha256": source["packet_sha256"],
            "native_order_count": source["native_order_count"],
            "native_summary": source["native_summary"],
            "maximum_reference_buy_marked_usd": source[
                "maximum_reference_buy_marked_usd"
            ],
            "caps_checked": source["caps_checked"],
            "reserves_usd": source["reserves_usd"],
            "previous_768_4096_sequences": len(source["old_keys"]),
            "fresh_evaluation": simulate(source, sample, old_keys, old_seeds, seen),
        }
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "dates": output,
        "primary_both_dates": all(
            row["fresh_evaluation"]["all_lower_mc95_positive_and_es99_nonincreasing"]
            for row in output.values()
        ),
        "scope": "Monte Carlo погрешность на принятом условном законе, без оценки рыночного переноса",
    }


def self_test():
    marks = [D(10), D(10)]
    limits = [D(10), D(10)]
    costs = [D(0), D(0)]
    fee = D(0)
    nav = D(100)
    pkg = p7.masked_package([1, 1], [True, True], marks, limits, costs, fee, nav, D(20))
    paths = np.array([[0.1, -0.1], [0.0, 0.0]])
    log, loss, _, _ = p10.fixed_path_metrics(paths, pkg.portfolio)
    assert np.allclose(log, 0) and np.allclose(loss, 0)
    assert len(row_keys(np.array([[1, 300], [1, 44]], dtype=np.int64))) == 2
    print("synthetic: fixed portfolio and full index keys OK")


def main():
    parser = ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--check", action="store_true")
    mode.add_argument("--self-test", action="store_true")
    args = parser.parse_args()
    if args.self_test:
        self_test()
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

"""Повторить выбор лотов и условные риски отдельной реализацией."""

import json
from argparse import ArgumentParser
from datetime import date
from fractions import Fraction
from hashlib import sha256
from math import ceil, fsum
from pathlib import Path

import numpy as np
import replay as annual
from scipy.stats import binom
from threadpoolctl import threadpool_limits


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def verify_lots(rows, result):
    names = [row["security_id"] for row in rows]
    native = np.array([row["native_lots"] for row in rows])
    cents = np.array([int(Fraction(row["signal_mark_usd"]) * 100) for row in rows])
    limits = [Fraction(row["limit_usd"]) for row in rows]
    assert len(rows) == len(set(names)) == 63 and sum(native == 1) == 45
    budget = int(native @ cents) * 3 // 4
    floor = 3 * native // 4
    room = budget - int(floor @ cents)
    assert (budget, room) == (182504, 138945)

    remainders = 3 * native % 4
    priority = sorted(
        np.flatnonzero(remainders), key=lambda i: (-remainders[i], names[i])
    )
    # Достижимые суммы для каждого суффикса дают точный максимум и выбор при равенстве.
    reachable = np.zeros((len(priority) + 1, room + 1), dtype=bool)
    reachable[-1, 0] = True
    for rank in range(len(priority) - 1, -1, -1):
        cost = cents[priority[rank]]
        reachable[rank] = reachable[rank + 1]
        reachable[rank, cost:] |= reachable[rank + 1, :-cost]

    best = np.flatnonzero(reachable[0])[-1]
    left = best
    lots = floor.copy()
    for rank, index in enumerate(priority):
        cost = cents[index]
        if left >= cost and reachable[rank + 1, left - cost]:
            lots[index] += 1
            left -= cost
    assert left == 0 and best == room and np.all(lots <= native)
    assert np.all((lots - floor >= 0) & (lots - floor <= 1))

    rounding = result["rounding"]
    assert sum(reachable[0]) == rounding["independent_reachable_increment_amounts"]
    for i, row in enumerate(rounding["orders"]):
        assert row["security_id"] == names[i]
        assert row["native_lots"] == native[i]
        assert Fraction(row["ideal_lots"]) == Fraction(int(3 * native[i]), 4)
        assert row["floor_lots"] == floor[i] and row["budget_lots"] == lots[i]
        assert Fraction(row["signal_mark_usd"]) * 100 == cents[i]
        assert Fraction(row["limit_usd"]) == limits[i]
    binding_names = {names[i] for i in np.flatnonzero(lots == native)}
    assert binding_names == set(rounding["native_cap_binding_names"])
    assert len(binding_names) == 38
    assert (np.count_nonzero(floor), np.count_nonzero(lots), sum(lots - floor)) == (18, 55, 39)
    assert lots @ cents == budget

    fee = Fraction(3, 10000)
    nav = Fraction(100000)
    limit_value = sum(Fraction(int(q)) * price for q, price in zip(lots, limits, strict=True))
    reserve = limit_value * (1 + fee)
    notional = Fraction(budget, 100)
    postnav = nav - reserve + notional
    assert reserve == Fraction(result["money"]["reserved_usd"]) and reserve <= nav
    assert nav - reserve == Fraction(result["money"]["projected_settled_cash_usd"])
    print(
        "native/floor/target/selected marks USD",
        Fraction(int(native @ cents), 100), float(Fraction(int(floor @ cents), 100)),
        float(notional), float(notional), "fees/reserve", float(limit_value * fee),
        float(reserve), "eligible subset sums", int(reachable[0].sum()),
        "changed caps", sum(lots - floor), len(binding_names),
    )
    bought = np.flatnonzero(lots)
    weights = np.array([float(Fraction(int(lots[i] * cents[i]), 100) / postnav) for i in bought])
    return [names[i] for i in bought], weights


def path_changes(history, law, weights, starts):
    accumulated = np.ones((len(starts), len(weights)))
    changes = np.empty((len(starts), 252))
    sessions = np.arange(1, 22)
    for block, indices in enumerate(starts.T):
        observed = history[indices[:, None] + sessions] / history[indices, None]
        drift = (1 + law[indices]) / observed[:, -1]
        adjusted = observed * drift[:, None] ** (sessions.reshape(1, 21, 1) / 21)
        changes[:, block * 21:(block + 1) * 21] = (accumulated[:, None] * adjusted - 1) @ weights
        accumulated *= 1 + law[indices]
    return changes


def expected_shortfall(values, tail):
    mass = Fraction(len(values)) * tail
    whole = int(mass)
    ordered = sorted(values, reverse=True)
    return float((fsum(ordered[:whole]) + float(mass - whole) * ordered[whole]) / float(mass))


def risk(changes, volatility, weights):
    losses = -changes[:, -1]
    ordered = np.sort(losses)
    peak = np.maximum.accumulate(np.maximum(changes, 0), axis=1)
    drawdown = (peak - changes) / (1 + peak)
    count = len(changes)
    upper = int(np.flatnonzero(binom.cdf(np.arange(count), count, .99) >= .95)[0])
    assert binom.cdf(upper - 1, count, .99) < .95 <= binom.cdf(upper, count, .99)
    return {
        "var": ordered[ceil(.99 * count) - 1],
        "var_upper_95": ordered[upper],
        "expected_shortfall": expected_shortfall(losses, Fraction(1, 100)),
        "tail_drawdown_constraint_value": expected_shortfall(
            (.85 * peak - changes).max(axis=1), Fraction(1, 20)
        ),
        "drawdown_breach_frequency": (drawdown.max(axis=1) > .15).mean(),
        "annualized_volatility": volatility,
        "risky_weight": weights.sum(),
        "largest_weight": weights.max(),
    }, upper + 1


def verify_risk(protocol, p4, result, names, weights):
    rule = read(Path("research/stages/s06/scenarios/protocol.json"))
    first = date.fromisoformat(protocol["signal"])
    _, windows, _, _ = annual.native_inputs(first, date(2021, 12, 31), rule)
    roster, history = windows[first]
    scenario = result["scenario"]
    assert len(roster) == 334 and scenario == p4["scenarios"][protocol["signal"]]
    law = annual.GATE.replay.blocks(history, rule, recent=False)
    assert sha256(law.astype("<f8", copy=False).tobytes()).hexdigest() == scenario["law_sha256"]
    indices = [roster.index(name) for name in names]
    history, law = history[:, indices], law[:, indices]
    deviations = (law - law.mean(axis=0)) @ weights
    volatility = float(np.sqrt(12 * (deviations @ deviations) / len(law)))

    def draw(seed, size):
        return np.random.Generator(np.random.PCG64(seed)).integers(0, len(law), (size, 12))

    design = draw(scenario["selection_seed"], 768)
    design_bytes = json.dumps(design.tolist(), separators=(",", ":")).encode()
    assert sha256(design_bytes).hexdigest() == scenario["selection_sha256"]
    evaluation = [draw(scenario["evaluation_seed"] + i, 256) for i in range(16)]
    assert p4["source"]["risk_profile"]["var_confidence"] == .99
    for label, groups in (("design", [design]), ("independent", evaluation)):
        changes = np.concatenate([path_changes(history, law, weights, starts) for starts in groups])
        values, rank = risk(changes, volatility, weights)
        observed = result["risk"][label]
        for mask, record in observed["mask_results"].items():
            expected = values if mask in ("all_fills", "no_sales") else dict.fromkeys(values, 0)
            np.testing.assert_allclose(
                [record[key] for key in expected], list(expected.values()), atol=5e-13, rtol=0
            )
        assert observed["passed"] and not observed["failed_masks"]
        assert all(values[key] <= limit for key, limit in observed["limits"].items())
        if label == "independent":
            assert observed["limits"]["var_upper_95"] == .10
        print(
            label, "paths/one-sided 95%-confidence upper VaR99 order statistic",
            len(changes), rank, "estimate/upper/limit", values["var"], values["var_upper_95"],
            .10, "ES99", values["expected_shortfall"], "four masks matched",
        )


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("stage", type=Path)
    stage = parser.parse_args().stage
    protocol = read(stage / "protocol.json")
    p4_path = stage.parent / "holding_allocation_cash_prefix/result.json"
    p4 = read(p4_path)
    result = read(stage / "result.json")
    result_digest = digest(stage / "result.json")
    assert digest(p4_path) == protocol["source_result_sha256"] == result["source_result_sha256"]
    assert digest(stage / "protocol.json") == result["protocol_sha256"]
    assert result_digest == "1abba5a159da7dfeb6a1392b5c2c131e9571c531b6f6cb35d4debd10faace616"
    names, weights = verify_lots(p4["first_admission"]["names"], result)
    with threadpool_limits(1):
        verify_risk(protocol, p4, result, names, weights)
    assert result["status"] == "admitted"
    print("result", result_digest)


if __name__ == "__main__":
    main()

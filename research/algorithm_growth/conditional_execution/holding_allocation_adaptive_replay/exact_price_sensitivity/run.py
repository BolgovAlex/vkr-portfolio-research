"""Точные границы совместной цены исполнения и конечной отметки P22."""

import json
from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

from ...holding_allocation_group_budget_cash_price_sensitivity import run as p18
from .. import run as p19

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "a0de9d0002dbdb9ae6268641076f3b4b3645a1e2bb9f7ba0a28025bc8fd13bb0"
PAIRS = {
    "repeat_minus_first_only": ("group_repeat", "group_first"),
    "first_only_minus_reference": ("group_first", "reference"),
    "repeat_minus_reference": ("group_repeat", "reference"),
}


def load_protocol():
    lock = (HERE / "implementation.json").read_bytes()
    sources = json.loads(lock)
    assert set(sources) == {"protocol.json", "run.py"}
    for name, digest in sources.items():
        p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p18.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    return protocol, sha256(lock).hexdigest()


def arm_coefficients(book, fill_map, terminal, marks, prices, initial, fee):
    end = book["checkpoints"][terminal]
    fixed = (
        initial
        + F(book["accounting"]["gross_distributions_usd"])
        + F(end["dividend_receivables_usd"])
    )
    coefficients = defaultdict(F)
    for key, (quantity, price) in fill_map.items():
        assert prices[key] == price
        coefficients[key] += p18.unit_cash(quantity, fee)
    expected_marked = F(0)
    for name, count in end["positions"].items():
        key = terminal, name
        close = F(str(marks.at[key, "nominal_close_candidate_usd"]))
        assert close > 0 and prices.setdefault(key, close) == close
        coefficients[key] += F(count)
        expected_marked += F(count) * close
    assert expected_marked == F(end["marked_positions_usd"])
    restored = fixed + sum(value * prices[key] for key, value in coefficients.items())
    assert restored == F(end["nav_usd"])
    return fixed, coefficients, restored


def comparison(left, right, prices, fit, cash, bps, recorded):
    left_fixed, left_coeffs, left_nav = left
    right_fixed, right_coeffs, right_nav = right
    base = left_nav - right_nav
    assert base == F(recorded["nav_delta_usd"])
    coefficients = {}
    for key in sorted(left_coeffs.keys() | right_coeffs.keys()):
        value = prices[key] * (left_coeffs.get(key, F(0)) - right_coeffs.get(key, F(0)))
        if value:
            coefficients[key] = value
    assert base == left_fixed - right_fixed + sum(coefficients.values())
    slope = sum(map(abs, coefficients.values()), F(0))
    fit_radius, fit_closed = fit
    sign_radius = abs(base) / slope if slope else None
    bounds = [("positive_price", F(1), False), ("price_status", fit_radius, fit_closed)]
    if cash is not None:
        bounds.append(("cash_reserve", cash, True))
    if sign_radius is not None:
        bounds.append(("sign", sign_radius, False))
    joint = min(value for _, value, _ in bounds)
    binding = [(tag, closed) for tag, value, closed in bounds if value == joint]
    symmetric = []
    for points in bps:
        t = F(points, 10000)
        worst = base - t * slope
        best = base + t * slope
        legal = (t < fit_radius or (t == fit_radius and fit_closed)) and (
            cash is None or t <= cash
        )
        preserved = (
            (base < 0 and best < 0)
            or (base > 0 and worst > 0)
            or (base == 0 and worst == best == 0)
        )
        symmetric.append(
            {
                "radius_bps": points,
                "min_delta_usd": p18.money(worst),
                "max_delta_usd": p18.money(best),
                "applicable_to_frozen_orders": legal,
                "sign_preserved_in_applicable_region": legal and preserved,
            }
        )
    return {
        "base_delta_usd": p18.money(base),
        "absolute_slope_usd": p18.money(slope),
        "nonzero_price_coordinates": [
            {"date": stamp, "security_id": name, "coefficient_usd": p18.money(value)}
            for (stamp, name), value in coefficients.items()
        ],
        "sign_radius": p18.radius(sign_radius, False)
        if sign_radius is not None
        else None,
        "structural_equality": base == 0 and slope == 0,
        "joint_radius": p18.radius(joint, all(closed for _, closed in binding)),
        "binding_conditions": [tag for tag, _ in binding],
        "symmetric_shocks": symmetric,
    }


def run():
    protocol, implementation = load_protocol()
    name = "exact_replay/result.json"
    source = p18.checked_json(HERE.parent / name, protocol["inputs_sha256"][name])
    assert source["status"] == "complete"
    parent, accepted, pairs = p19.load_protocol()
    market = parent["market"]
    terminal = market["last_mark"]
    initial = F(market["starting_settled_cash_usd"])
    fee = F(market["fee_bps"], 10000)
    tape, *_ = p19.inputs(parent, accepted, pairs)
    marks = tape[0]
    books = source["books"]
    prices, fit, fit_closed, binding_orders = p18.status_bounds(books)
    fills, arms = {}, {}
    for arm, book in books.items():
        fills[arm] = {
            (stamp, security): (F(q), F(p))
            for stamp, security, q, p, _ in book["fills"]
        }
        assert len(fills[arm]) == len(book["fills"])
        assert all(
            F(paid) == abs(F(q)) * F(price) * fee
            for _, _, q, price, paid in book["fills"]
        )
        assert F(book["daily"][0]["settled_cash_usd"]) == initial
        arms[arm] = arm_coefficients(
            book, fills[arm], terminal, marks, prices, initial, fee
        )
    cash, cash_limits = p18.cash_bounds(books, fills, fee, initial)
    contrasts = {
        name: comparison(
            arms[left],
            arms[right],
            prices,
            (fit, fit_closed),
            cash,
            protocol["diagnostic_bps"],
            source["comparisons"][name],
        )
        for name, (left, right) in PAIRS.items()
    }
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "source_result_sha256": protocol["inputs_sha256"][name],
        "price_coordinates": len(prices),
        "orders_checked": sum(
            len(batch["orders"])
            for book in books.values()
            for batch in book["execution"].values()
        ),
        "price_status_radius": p18.radius(fit, fit_closed),
        "binding_orders": binding_orders,
        "cash_radius": p18.radius(cash, True) if cash is not None else None,
        "cash_headroom_at_status_boundary": p18.cash_headroom(cash_limits, fit),
        "comparisons": contrasts,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    body = (
        json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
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

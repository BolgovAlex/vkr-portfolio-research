"""P24 independent rational end-point calculations on frozen P22 transactions."""

import argparse
import json
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay import (
    run as p19,
)

HERE = Path(__file__).resolve().parent
PROTOCOL = "a0de9d0002dbdb9ae6268641076f3b4b3645a1e2bb9f7ba0a28025bc8fd13bb0"
RUN = "12b3fc2139bf6cac6719b03ffed3aa550ef5307bcd45982fbb67ffd9bdc09db3"
RESULT = "8a24bdaa490a6b4400ded73863e9dc4b633f5588f096421c7d1e4c282921b3b6"
PAIR = {
    "repeat_minus_first_only": ("group_repeat", "group_first"),
    "first_only_minus_reference": ("group_first", "reference"),
    "repeat_minus_reference": ("group_repeat", "reference"),
}


def read(path, digest):
    raw = path.read_bytes()
    assert sha256(raw).hexdigest() == digest
    return json.loads(raw)


def check():
    assert sha256((HERE / "run.py").read_bytes()).hexdigest() == RUN
    protocol = read(HERE / "protocol.json", PROTOCOL)
    observed = read(HERE / "result.json", RESULT)
    assert observed["protocol_sha256"] == PROTOCOL
    for path, digest in protocol["inputs_sha256"].items():
        assert sha256((HERE.parent / path).read_bytes()).hexdigest() == digest
    source = read(
        HERE.parent / "exact_replay/result.json",
        protocol["inputs_sha256"]["exact_replay/result.json"],
    )
    parent, accepted, pairs = p19.load_protocol()
    tape, *_ = p19.inputs(parent, accepted, pairs)
    marks = tape[0]
    fee = F(3, 10000)
    prices = {}
    books = source["books"]
    bounds = []
    count = 0
    cash_cases = []
    ledgers = {}
    for arm, book in books.items():
        prior_buys = F(0)
        fills = {
            (day, key): (F(q), F(px), F(ch)) for day, key, q, px, ch in book["fills"]
        }
        assert len(fills) == len(book["fills"])
        for signal, batch in sorted(book["execution"].items()):
            day = batch["scheduled_close"]
            reserve = F(0)
            for row in batch["orders"]:
                key = (day, row["security_id"])
                price = F(str(marks.at[key, "nominal_close_candidate_usd"]))
                assert price == F(row["modeled_close_usd"]) and price > 0
                if key in prices:
                    assert prices[key] == price
                prices[key] = price
                qty = F(row["lots"])
                limit = F(row["limit_usd"])
                status = row["status"]
                assert row["native_trade_access"] and not row["source_halt"]
                if qty > 0:
                    reserve += qty * limit * (1 + fee)
                ok = price <= limit if qty > 0 else price >= limit
                assert status == ("filled" if ok else "outside_presubmitted_limit")
                assert (key in fills) == ok
                distance = abs(limit / price - 1)
                bounds.append((distance, ok, arm, signal, key, qty, limit, price))
                count += 1
            assert F(book["decisions"][signal]["policy_limit_reserve_usd"]) == reserve
            cash_cases.append((arm, signal, prior_buys, reserve))
            for row in batch["orders"]:
                key = (day, row["security_id"])
                if key in fills:
                    qty, px, ch = fills[key]
                    assert ch == abs(qty) * px * fee
                    if qty > 0:
                        prior_buys += qty * px * (1 + fee)
        terminal = "2021-04-01"
        end = book["checkpoints"][terminal]
        # Explicit dated cash flow terms; a same-day holding mark and fill share one key
        coeff = defaultdict(F)
        for key, (q, px, ch) in fills.items():
            coeff[key] += -q - abs(q) * fee
        for key, qty in end["positions"].items():
            coordinate = (terminal, key)
            price = F(str(marks.at[coordinate, "nominal_close_candidate_usd"]))
            if coordinate in prices:
                assert prices[coordinate] == price
            prices[coordinate] = price
            coeff[coordinate] += F(qty)
        fixed = (
            F(100000)
            + F(book["accounting"]["gross_distributions_usd"])
            + F(end["dividend_receivables_usd"])
        )
        nav = fixed + sum((coeff[k] * prices[k] for k in coeff), F(0))
        assert nav == F(end["nav_usd"])
        ledgers[arm] = (fixed, coeff, nav)
    assert (
        count == observed["orders_checked"] == 192
        and len(prices) == observed["price_coordinates"] == 100
    )
    status_radius = min(item[0] for item in bounds)
    binding = [r for r in bounds if r[0] == status_radius]
    closed = all(r[1] for r in binding)
    assert (
        status_radius == F(observed["price_status_radius"]["relative"]["exact"])
        and closed == observed["price_status_radius"]["boundary_included"]
    )
    assert {(x[2], x[3], x[4][1]) for x in binding} == {
        (x["arm"], x["signal"], x["security_id"]) for x in observed["binding_orders"]
    }
    cash_radii = [
        (F(100000) - reserve - prior) / prior
        for arm, signal, prior, reserve in cash_cases
        if prior
    ]
    cash_radius = min(cash_radii)
    assert cash_radius == F(observed["cash_radius"]["relative"]["exact"])
    for (arm, signal, prior, reserve), row in zip(
        cash_cases, observed["cash_headroom_at_status_boundary"], strict=True
    ):
        assert (arm, signal) == (row["arm"], row["signal"])
        assert prior == F(
            row["previous_actual_buys_with_fee_usd"]["exact"]
        ) and reserve == F(row["all_submitted_limit_reserve_usd"]["exact"])
        assert (
            F(100000) - reserve - prior * (1 + status_radius)
            == F(row["conservative_remaining_after_reserve_usd"]["exact"])
            >= 0
        )
    output = {
        "result_sha256": RESULT,
        "source_sha256": protocol["inputs_sha256"]["exact_replay/result.json"],
        "status_radius_bps": str(status_radius * 10000),
        "status_boundary_included": closed,
        "cash_radius_bps": str(cash_radius * 10000),
        "orders_checked": count,
        "price_coordinates": len(prices),
        "comparisons": {},
        "scope": "fixed orders, quantities, rights and proportional fees on conditional tape; no decisions or risk recalculated",
    }
    for name, (la, rb) in PAIR.items():
        lf, lc, ln = ledgers[la]
        rf, rc, rn = ledgers[rb]
        record = observed["comparisons"][name]
        delta = ln - rn
        assert (
            delta
            == F(record["base_delta_usd"]["exact"])
            == F(source["comparisons"][name]["nav_delta_usd"])
        )
        weights = {
            k: prices[k] * (lc.get(k, F(0)) - rc.get(k, F(0)))
            for k in lc.keys() | rc.keys()
        }
        weights = {k: v for k, v in weights.items() if v}
        assert lf - rf + sum(weights.values(), F(0)) == delta
        slope = sum(map(abs, weights.values()), F(0))
        assert slope == F(record["absolute_slope_usd"]["exact"])
        recorded = {
            (r["date"], r["security_id"]): F(r["coefficient_usd"]["exact"])
            for r in record["nonzero_price_coordinates"]
        }
        assert weights == recorded
        sign = abs(delta) / slope if slope else None
        if sign is None:
            assert (
                record["sign_radius"] is None
                and delta == 0
                and record["structural_equality"]
            )
        else:
            assert (
                sign == F(record["sign_radius"]["relative"]["exact"])
                and not record["sign_radius"]["boundary_included"]
            )
        joint = min(
            [F(1), status_radius, cash_radius] + ([sign] if sign is not None else [])
        )
        assert joint == F(record["joint_radius"]["relative"]["exact"])
        expected_closed = (
            joint != sign and joint != 1 and (joint != status_radius or closed)
        )
        assert expected_closed == record["joint_radius"]["boundary_included"]

        def nav_at(fixed, coef, signum, shifts):
            return fixed + sum(
                (
                    coef[k] * prices[k] * (1 + signum * shifts.get(k, F(0)))
                    for k in coef
                ),
                F(0),
            )

        for shock in record["symmetric_shocks"]:
            radius = F(shock["radius_bps"], 10000)
            # Evaluate each portfolio at the actual opposite corners, not just reported slope
            high_shock = {k: (radius if v > 0 else -radius) for k, v in weights.items()}

            high = nav_at(lf, lc, 1, high_shock) - nav_at(rf, rc, 1, high_shock)
            low = nav_at(lf, lc, -1, high_shock) - nav_at(rf, rc, -1, high_shock)
            assert low == F(shock["min_delta_usd"]["exact"]) and high == F(
                shock["max_delta_usd"]["exact"]
            )
            legal = (
                (radius < status_radius or (radius == status_radius and closed))
                and radius <= cash_radius
                and radius < F(1)
            )
            preserved = (
                (delta < 0 and high < 0)
                or (delta > 0 and low > 0)
                or (delta == 0 and low == high == 0)
            )
            assert shock["applicable_to_frozen_orders"] == legal and shock[
                "sign_preserved_in_applicable_region"
            ] == (legal and preserved)
        # Directly recalculate both portfolios at the feasible joint corners
        high_shock = {k: (joint if v > 0 else -joint) for k, v in weights.items()}
        assert (
            nav_at(lf, lc, 1, high_shock) - nav_at(rf, rc, 1, high_shock)
            == delta + joint * slope
        )
        assert (
            nav_at(lf, lc, -1, high_shock) - nav_at(rf, rc, -1, high_shock)
            == delta - joint * slope
        )
        # The sign boundary is formal if it lies beyond order-status feasibility
        output["comparisons"][name] = {
            "base_usd": str(delta),
            "slope_usd": str(slope),
            "sign_radius_bps": str(sign * 10000) if sign is not None else None,
            "sign_boundary_included": False if sign is not None else None,
            "joint_radius_bps": str(joint * 10000),
            "joint_boundary_included": expected_closed,
            "min_at_joint_usd": str(delta - joint * slope),
            "max_at_joint_usd": str(delta + joint * slope),
        }
    return output


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = check()
    path = HERE / "independent_result.json"
    payload = (json.dumps(result, indent=2) + "\n").encode()
    if args.check:
        assert path.read_bytes() == payload
        print("independent P24 receipt matches")
    else:
        path.write_bytes(payload)
        print(payload.decode(), end="")


if __name__ == "__main__":
    main()

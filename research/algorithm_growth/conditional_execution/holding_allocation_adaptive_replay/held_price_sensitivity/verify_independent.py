"""Independent rational verification of fixed-execution held-price sensitivity."""

import argparse
import json
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from pathlib import Path

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.hold_matched_positions import (
    run as tape_source,
)

HERE = Path(__file__).resolve().parent
PARENT = HERE.parent
EXPECTED = {
    "protocol.json": "fc6f84d939d150afc45dbf151b22a193e947eff68824384bf13384fa7bbd2306",
    "run.py": "99ced0169cfcf96e213abbaefa2908259dfe9483dcfaa6bdf4daa9f221647c8e",
    "result.json": "6da0a2b4cb4482b14201fb37c5844a976824a0679e3fc9ff16649d28b6d3d13f",
}
FIELDS = ("settled_cash_usd", "unsettled_sales_usd", "dividend_receivables_usd", "marked_positions_usd")
ARMS = ("candidate", "matched_control", "original_second")
PAIRS = ((ARMS[0], ARMS[1]), (ARMS[1], ARMS[2]), (ARMS[0], ARMS[2]))
FEE = F(3, 10000)


def read(path):
    return json.loads(path.read_bytes())


def exact(obj):
    return F(obj["exact"])


def check():
    for name, digest in EXPECTED.items():
        assert sha256((HERE / name).read_bytes()).hexdigest() == digest
    protocol = read(HERE / "protocol.json")
    for name, digest in protocol["inputs_sha256"].items():
        assert sha256((PARENT / name).read_bytes()).hexdigest() == digest
    p29 = read(PARENT / "matched_budget_replay/result.json")
    p22 = read(PARENT / "exact_replay/result.json")
    held = read(PARENT / "supported_cash_hold/result.json")
    recorded = read(HERE / "result.json")
    tape_protocol = read(PARENT / "hold_matched_positions/protocol.json")
    marks, _, _ = tape_source.input_tape(tape_protocol)
    cash_mapping = {ARMS[0]: (p29["replay"], "group_repeat"), ARMS[1]: (p29["replay"], "group_first"), ARMS[2]: (p22, "group_first")}
    prices = {}
    vectors = {}
    bases = {}
    boundaries = []
    cash_result = {}
    for arm in ARMS:
        source, side = cash_mapping[arm]
        decision = source["books"][side]["decisions"]["2021-03-31"]
        cash = F(decision["settled_cash_on_signal_usd"])
        assert cash == F(source["books"][side]["checkpoints"]["2021-03-31"]["settled_cash_usd"])
        rows = p29["second_execution"][arm]["orders"]
        reserve = F(0)
        cost = F(0)
        vector = defaultdict(F)
        for row in rows:
            q, price, limit = (F(row[k]) for k in ("lots", "modeled_close_usd", "limit_usd"))
            assert q and price > 0 and limit > 0
            key = ("2021-04-01", row["security_id"])
            assert key not in prices or prices[key] == price
            prices[key] = price
            if q > 0:
                reserve += q * limit * (1 + FEE)
            filled = row["status"] == "filled"
            assert filled or row["status"] == "outside_presubmitted_limit"
            # A buy fills at or below its limit, a sale at or above it
            margin = (limit - price) / price if q > 0 else (price - limit) / price
            assert (margin >= 0) == filled
            boundaries.append((margin if filled else -margin, filled, arm, row["security_id"]))
            if filled:
                assert F(row["fee_usd"]) == abs(q) * price * FEE
                vector[key] += -q - FEE * abs(q)
                if q > 0:
                    cost += q * price * (1 + FEE)
        assert 0 <= cost <= reserve <= cash
        for key, value in (("settled_cash_usd", cash), ("buy_limit_reserve_usd", reserve), ("filled_buy_cost_usd", cost), ("headroom_usd", cash - reserve)):
            assert exact(recorded["cash_reserve"][arm][key]) == value
        cash_result[arm] = {"cash": str(cash), "reserve": str(reserve), "headroom": str(cash - reserve), "filled_buy_cost": str(cost)}
        end = held["daily"][arm][-1]
        assert end["date"] == "2021-04-30"
        marked = F(0)
        for symbol, qty in end["positions"].items():
            price = F(str(marks.at[("2021-04-30", symbol), "nominal_close_candidate_usd"]))
            assert price > 0 and F(qty) > 0
            key = ("2021-04-30", symbol)
            assert key not in prices or prices[key] == price
            prices[key] = price
            vector[key] += F(qty)
            marked += F(qty) * price
        assert marked == F(end["marked_positions_usd"])
        base = sum((F(end[field]) for field in FIELDS), F(0))
        assert base == F(end["nav_usd"])
        vectors[arm] = vector
        bases[arm] = base
    radius = min(x[0] for x in boundaries)
    binding = [x for x in boundaries if x[0] == radius]
    closed = all(x[1] for x in binding)
    assert radius == F(3, 923) and closed
    assert exact(recorded["execution_status_radius"]["relative"]) == radius
    assert recorded["execution_status_radius"]["boundary_included"] == closed
    contrasts = {}
    for left, right in PAIRS:
        name = left + "_minus_" + right
        reported = recorded["contrasts"][name]
        base = bases[left] - bases[right]
        components = held["contrasts"][name]["component_deltas_usd"]
        for field in FIELDS:
            assert F(held["daily"][left][-1][field]) - F(held["daily"][right][-1][field]) == F(components[field])
        assert base == F(held["contrasts"][name]["last_common_nav_delta_usd"])
        weighted = {key: prices[key] * (vectors[left][key] - vectors[right][key]) for key in vectors[left].keys() | vectors[right].keys()}
        weighted = {k: v for k, v in weighted.items() if v}
        observed = {(c["date"], c["security_id"]): exact(c["sensitivity_usd"]) for c in reported["coordinates"]}
        assert weighted == observed
        slope = sum(map(abs, weighted.values()), F(0))
        assert exact(reported["base_delta_usd"]) == base
        assert exact(reported["slope_usd"]) == slope
        assert exact(reported["strict_sign_radius"]["relative"]) == abs(base) / slope
        assert not reported["strict_sign_radius"]["boundary_included"]
        assert exact(reported["joint_radius"]["relative"]) == radius
        assert reported["joint_radius"]["boundary_included"]
        for d in reported["diagnostics"]:
            t = F(d["bps"], 10000)
            assert exact(d["minimum_usd"]) == base - t * slope
            assert exact(d["maximum_usd"]) == base + t * slope
            assert d["price_status_preserved"] == (t <= radius)
        lo, hi = base - radius * slope, base + radius * slope
        assert lo > 0 if base > 0 else hi < 0
        contrasts[name] = {"base": str(base), "slope": str(slope), "formal_sign_radius": str(abs(base) / slope), "joint_min": str(lo), "joint_max": str(hi)}
    assert exact(recorded["both_candidate_signs_joint_radius"]["relative"]) == radius
    assert recorded["both_candidate_signs_joint_radius"]["boundary_included"]
    return {"status": "complete", "source_sha256": EXPECTED, "status_radius": str(radius), "status_boundary_included": closed, "binding_orders": [list(x[2:]) for x in binding], "cash": cash_result, "contrasts": contrasts, "scope": "Fixed quantities, rights and execution statuses; shared independent price coordinates by date and security; no adaptive decisions or annual risk"}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    payload = (json.dumps(check(), ensure_ascii=False, indent=2) + "\n").encode()
    path = HERE / "independent_result.json"
    if args.check:
        assert path.read_bytes() == payload
    else:
        path.write_bytes(payload)
    print(sha256(payload).hexdigest())


if __name__ == "__main__":
    main()

"""Границы совместной ценовой ошибки для замороженного удержания P31a."""

import json
from argparse import ArgumentParser
from collections import defaultdict
from fractions import Fraction as F
from hashlib import sha256
from inspect import getfile
from pathlib import Path

from ...holding_allocation_group_budget_cash_price_sensitivity import run as p18
from .. import run as p19
from ..hold_matched_positions import run as p31
from ..supported_cash_hold import run as p31a

HERE = Path(__file__).resolve().parent
PROTOCOL_SHA256 = "fc6f84d939d150afc45dbf151b22a193e947eff68824384bf13384fa7bbd2306"
BRANCHES = p31.BRANCHES
PAIRS = {
    "candidate_minus_matched_control": ("candidate", "matched_control"),
    "matched_control_minus_original_second": ("matched_control", "original_second"),
    "candidate_minus_original_second": ("candidate", "original_second"),
}
BPS = (1, 5, 10, 25, 50, 100)


def verify_inputs(*, require_implementation):
    lock_path = HERE / "implementation.json"
    lock = lock_path.read_bytes() if lock_path.exists() else None
    if lock is None:
        assert not require_implementation
    else:
        entries = json.loads(lock)
        assert set(entries) == {"protocol.json", "run.py"}
        for name, digest in entries.items():
            p19.settlement.checked_bytes(HERE / name, digest)
    protocol = p19.second.checked_json(HERE / "protocol.json", PROTOCOL_SHA256)
    for name, digest in protocol["inputs_sha256"].items():
        p19.settlement.checked_bytes(HERE.parent / name, digest)
    receipt_name = "supported_cash_hold/independent_result.json"
    independent = p19.second.checked_json(
        HERE.parent / receipt_name, protocol["inputs_sha256"][receipt_name]
    )
    assert independent["status"] == "complete"
    assert (
        independent["result_sha256"]
        == protocol["inputs_sha256"]["supported_cash_hold/result.json"]
    )
    p19.settlement.checked_bytes(
        Path(getfile(p18)),
        protocol["inputs_sha256"][
            "../holding_allocation_group_budget_cash_price_sensitivity/run.py"
        ],
    )
    p19.settlement.checked_bytes(
        Path(getfile(p31)), protocol["inputs_sha256"]["hold_matched_positions/run.py"]
    )
    for name, digest in protocol.get("workspace_sha256", {}).items():
        p19.settlement.checked_bytes(p19.ROOT / name, digest)
    assert protocol["diagnostic_bps"] == list(BPS)
    assert protocol["state"]["first_signal"] == "2021-03-31"
    assert protocol["state"]["execution"] == "2021-04-01"
    assert protocol["state"]["terminal"] == "2021-04-30"
    return protocol, None if lock is None else sha256(lock).hexdigest()


def build_orders(p29, signal, execution, fee):
    books = {}
    for arm in BRANCHES:
        records = p29["second_execution"][arm]["orders"]
        for row in records:
            assert row["status"] in ("filled", "outside_presubmitted_limit")
            qty, px = F(row["lots"]), F(row["modeled_close_usd"])
            if row["status"] == "filled":
                assert F(row["fee_usd"]) == abs(qty) * px * fee
        books[arm] = {
            "execution": {signal: {"scheduled_close": execution, "orders": records}}
        }
    return books


def reserve_checks(p29, p22, books, signal, fee):
    mappings = {
        "candidate": (p29["replay"], "group_repeat"),
        "matched_control": (p29["replay"], "group_first"),
        "original_second": (p22, "group_first"),
    }
    output = {}
    for arm, (source, side) in mappings.items():
        cash = F(
            source["books"][side]["decisions"][signal]["settled_cash_on_signal_usd"]
        )
        point_cash = F(source["books"][side]["checkpoints"][signal]["settled_cash_usd"])
        assert cash == point_cash
        rows = books[arm]["execution"][signal]["orders"]
        reserve = sum(
            (
                F(row["lots"]) * F(row["limit_usd"]) * (1 + fee)
                for row in rows
                if F(row["lots"]) > 0
            ),
            F(0),
        )
        actual = sum(
            (
                F(row["lots"]) * F(row["modeled_close_usd"]) * (1 + fee)
                for row in rows
                if F(row["lots"]) > 0 and row["status"] == "filled"
            ),
            F(0),
        )
        assert 0 <= actual <= reserve <= cash
        output[arm] = {
            "settled_cash_usd": p18.money(cash),
            "buy_limit_reserve_usd": p18.money(reserve),
            "headroom_usd": p18.money(cash - reserve),
            "filled_buy_cost_usd": p18.money(actual),
            "consequence": "При неизменном статусе каждое исполнение покупки не превышает исходный лимитный резерв",
        }
    return output


def branch_coefficients(book, terminal_point, prices, marks, execution, terminal, fee):
    coefficients = defaultdict(F)
    for row in book["orders"]:
        if row["status"] == "filled":
            key = execution, row["security_id"]
            assert prices[key] == F(row["modeled_close_usd"])
            coefficients[key] += p18.unit_cash(F(row["lots"]), fee)
    marked = F(0)
    for name, value in terminal_point["positions"].items():
        quantity = F(value)
        assert quantity > 0
        raw = p31.price(marks, terminal, name)
        if raw is None:
            raise ValueError(f"Нет конечной цены {terminal} {name}")
        mark = F(raw)
        key = terminal, name
        assert prices.setdefault(key, mark) == mark
        coefficients[key] += quantity
        marked += quantity * mark
    assert marked == F(terminal_point["marked_positions_usd"])
    monetary = sum(
        (
            F(terminal_point[field])
            for field in p19.CASH_FIELDS
            if field != "marked_positions_usd"
        ),
        F(0),
    )
    assert monetary + marked == F(terminal_point["nav_usd"])
    execution_cash = sum(
        (
            value * prices[key]
            for key, value in coefficients.items()
            if key[0] == execution
        ),
        F(0),
    )
    # Все фиксированные денежные остатки и права отдельно от цен заявок
    fixed = monetary - execution_cash
    restored = fixed + sum(
        (value * prices[key] for key, value in coefficients.items()), F(0)
    )
    assert restored == F(terminal_point["nav_usd"])
    return {"fixed": fixed, "coefficients": coefficients, "nav": restored}


def comparison(left, right, prices, fit_radius, fit_closed, recorded):
    base = left["nav"] - right["nav"]
    assert base == F(recorded["last_common_nav_delta_usd"])
    coefficients = {
        key: prices[key]
        * (left["coefficients"].get(key, F(0)) - right["coefficients"].get(key, F(0)))
        for key in sorted(left["coefficients"].keys() | right["coefficients"].keys())
    }
    coefficients = {key: value for key, value in coefficients.items() if value}
    assert base == left["fixed"] - right["fixed"] + sum(coefficients.values(), F(0))
    slope = sum(map(abs, coefficients.values()), F(0))
    sign_limit = F(0) if not base else abs(base) / slope if slope else None
    constraints = [
        ("positive_prices", F(1), False),
        ("execution_status", fit_radius, fit_closed),
    ]
    if sign_limit is not None:
        constraints.append(("strict_sign", sign_limit, False))
    joint = min(value for _, value, _ in constraints)
    reasons = [(name, closed) for name, value, closed in constraints if value == joint]
    status = []
    for bp in BPS:
        t = F(bp, 10000)
        lower, upper = base - t * slope, base + t * slope
        fit = t < fit_radius or (t == fit_radius and fit_closed)
        positive = t < 1
        same = (base > 0 and lower > 0) or (base < 0 and upper < 0)
        status.append(
            {
                "bps": bp,
                "minimum_usd": p18.money(lower),
                "maximum_usd": p18.money(upper),
                "price_status_preserved": fit,
                "positive_prices": positive,
                "strict_sign_guaranteed": positive and fit and same,
            }
        )
    return {
        "base_delta_usd": p18.money(base),
        "slope_usd": p18.money(slope),
        "coordinates": [
            {"date": day, "security_id": key, "sensitivity_usd": p18.money(value)}
            for (day, key), value in coefficients.items()
        ],
        "largest_absolute_coordinates": [
            {"date": day, "security_id": key, "sensitivity_usd": p18.money(value)}
            for (day, key), value in sorted(
                coefficients.items(), key=lambda item: (-abs(item[1]), item[0])
            )[:5]
        ],
        "strict_sign_radius": None
        if sign_limit is None
        else p18.radius(sign_limit, False),
        "joint_radius": p18.radius(joint, all(closed for _, closed in reasons)),
        "joint_binding_conditions": [name for name, _ in reasons],
        "diagnostics": status,
    }


def run():
    protocol, implementation = verify_inputs(require_implementation=True)
    state = protocol["state"]
    signal, execution, terminal = (
        state[key] for key in ("first_signal", "execution", "terminal")
    )
    fee = F(state["fee_bps"], 10000)
    p29 = p19.second.checked_json(
        HERE.parent / "matched_budget_replay/result.json",
        protocol["inputs_sha256"]["matched_budget_replay/result.json"],
    )
    held = p19.second.checked_json(
        HERE.parent / "supported_cash_hold/result.json",
        protocol["inputs_sha256"]["supported_cash_hold/result.json"],
    )
    assert (
        p29["status"] == held["status"] == "complete"
        and held["common_prefix_end"] == terminal
    )
    _, parent31, inputs31, _, _ = p31a.checked_inputs(True)
    p22 = inputs31["exact_replay/result.json"]
    assert p19.settlement.plain(inputs31["matched_budget_replay/result.json"]) == p29
    books = build_orders(p29, signal, execution, fee)
    prices, fit, fit_closed, binding = p18.status_bounds(books)
    cash = reserve_checks(p29, p22, books, signal, fee)
    # Исходная лента цен P31 читается только после начала расчета, не на preflight
    marks, _, dates = p31.input_tape(parent31)
    assert str(dates[-1]) == terminal
    ends = {arm: held["daily"][arm][-1] for arm in BRANCHES}
    assert all(point["date"] == terminal for point in ends.values())
    arms = {
        arm: branch_coefficients(
            books[arm]["execution"][signal],
            ends[arm],
            prices,
            marks,
            execution,
            terminal,
            fee,
        )
        for arm in BRANCHES
    }
    for name, (left, right) in PAIRS.items():
        components = held["contrasts"][name]["component_deltas_usd"]
        for field in p19.CASH_FIELDS:
            assert F(ends[left][field]) - F(ends[right][field]) == F(components[field])
    contrasts = {
        name: comparison(
            arms[left], arms[right], prices, fit, fit_closed, held["contrasts"][name]
        )
        for name, (left, right) in PAIRS.items()
    }
    primary = ("candidate_minus_matched_control", "candidate_minus_original_second")
    assert F(held["contrasts"][primary[0]]["last_common_nav_delta_usd"]) > 0
    assert F(held["contrasts"][primary[1]]["last_common_nav_delta_usd"]) < 0
    joint = min(
        F(contrasts[name]["joint_radius"]["relative"]["exact"]) for name in primary
    )
    jointly_binding = [
        name
        for name in primary
        if F(contrasts[name]["joint_radius"]["relative"]["exact"]) == joint
    ]
    joint_closed = all(
        contrasts[name]["joint_radius"]["boundary_included"] for name in jointly_binding
    )
    return {
        "protocol_sha256": PROTOCOL_SHA256,
        "implementation_sha256": implementation,
        "execution_status_radius": p18.radius(fit, fit_closed),
        "binding_status_orders": binding,
        "cash_reserve": cash,
        "contrasts": contrasts,
        "both_candidate_signs_joint_radius": p18.radius(joint, joint_closed),
        "both_candidate_signs_binding_contrasts": jointly_binding,
        "scope": "Одна координата на дату и бумагу общая для книг, права фиксированы, издержки с ценой меняются. За пределами сохранения лимитов/статусов расчет условен",
    }


def self_test():
    fee = F(3, 10000)
    price = F(100)
    left = {"fixed": F(0), "nav": F(10), "coefficients": {("d", "a"): F(2)}}
    right = {"fixed": F(190), "nav": F(0), "coefficients": {("d", "a"): F(0)}}
    # 2*100 - 190 = 10, знак теряется при 500 bps
    c = comparison(
        left,
        right,
        {("d", "a"): price},
        F(1, 2),
        True,
        {"last_common_nav_delta_usd": "10"},
    )
    assert (
        F(c["slope_usd"]["exact"]) == 200
        and F(c["joint_radius"]["bps"]["exact"]) == 500
    )
    assert not c["joint_radius"]["boundary_included"]
    assert p18.unit_cash(F(2), fee) == -F(2) * (1 + fee)
    print("synthetic: exact contrast, common coordinate and strict boundary OK")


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
        protocol, implementation = verify_inputs(require_implementation=False)
        print(
            json.dumps(
                {
                    "protocol_sha256": PROTOCOL_SHA256,
                    "state": protocol["state"],
                    "implementation_sha256": implementation,
                }
            )
        )
        return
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

"""Изолированные проверки формул и штатного пакета на вымышленных входах"""

import importlib.util
import sys
from fractions import Fraction as F
from hashlib import sha256
from math import ceil, floor
from types import ModuleType
from typing import Any

from adapter import CENT_MICRO, FEES, GAMMA, NAME_CAP, TOTAL_CAP, cap_bounds, process, two_moments


SOL_R58 = "r58/results/sol_1/adapter.py"
CERT_DIR = "r59/results/sol_1/solver"
CAPITAL = 100_000 * 1_000_000
BASE_CASH = 1_050_500_000
RIGHT = 550_000
UP, DOWN, MARK, DESIRED = 606, -594, 10_000, 10
SID = "SYNTHETIC_A"
SIGNAL, NEXT = "2020-01-31", "2020-02-03"


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason):
    if not condition:
        raise Issue("STOP", key, reason)


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise Issue("STOP", "import", "невозможно загрузить закрепленный модуль")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


def load_dependencies(dest):
    tag = "_r73_sol1_" + sha256(str(dest.resolve()).encode()).hexdigest()[:20]
    r58 = load_module(tag + "_packet", dest / SOL_R58)
    directory = dest / CERT_DIR
    namespace = ModuleType(tag)
    namespace.__path__ = [str(directory)]
    sys.modules[tag] = namespace
    certificate = load_module(f"{tag}.certificate", directory / "certificate.py")
    account = load_module(f"{tag}.account", directory / "account.py")
    require(account.SIGNS is certificate.SIGNS, "R59/import", "смешаны исходные модули разных сборок")
    return r58, certificate, account


def target_request(bp, up=UP, down=DOWN):
    return dict(op="target", bp=bp, up_bp=up, down_bp=down, capital_micro=CAPITAL, price_cents=MARK,
                scope="SYNTHETIC_ONLY")


def packet_request(bp, cash, desired=DESIRED, mark=MARK):
    return dict(op="packet", bp=bp, cash_micro=cash, desired=desired, mark_cents=mark, scope="SYNTHETIC_ONLY")


def source_packet(r58, marks_cents, held, targets, active, cash, unsettled=0, rights=0):
    marks = {sid: r58.Mark(price, NEXT, "SYNTHETIC_ONLY") for sid, price in marks_cents.items()}
    market = r58.Signal(tuple(active), frozenset(marks), marks)
    nav = cash + unsettled + rights + CENT_MICRO * sum(q * marks_cents[sid] for sid, q in held.items())
    account = r58.Account(cash, unsettled, rights, held, marks_cents, nav)
    quantities = {sid: dict(rule="CELL", shares=q) for sid, q in targets.items()}
    return r58.packet(quantities, market, account, marks, "SYNTHETIC")


def one_packet(r58, rate, cash, desired=DESIRED, mark=MARK, rights=0):
    expected = process(packet_request(rate, cash, desired, mark))
    native = source_packet(r58, {SID: mark}, {}, {SID: desired}, (SID,), cash, rights=rights)
    lots = sum(row["change"] for row in native["orders"])
    require(expected["status"] == "OK" and native["reserve_micro"] == expected["reserve_micro"] and lots == expected["sent"]
            and r58.limit_cents(mark, 1) == expected["limit_cents"]
            and all(row["limit_cents"] == expected["limit_cents"] for row in native["orders"]),
            "R58/packet", "штатный пакет расходится с расчетом одной покупки")
    return expected


def target_checks(rate, certificate, account_module) -> dict[str, Any]:
    fee = F(rate, 10_000)
    require((certificate.FEE, certificate.GAMMA, certificate.RISKY, certificate.NAME) == (fee, GAMMA, TOTAL_CAP, NAME_CAP),
            "R59/constants", "ставка, гамма или пределы расходятся")
    rows = [(F(UP, 10_000),), (F(DOWN, 10_000),)] * 30
    _, mean, cov = certificate.moments(rows, [SID])
    require((mean[0], cov[0][0]) == two_moments(UP, DOWN), "R59/moments", "моменты исходов расходятся")
    trial = [
        ("buy", False, F(0), mean[0]-fee, None),
        ("sell", False, F(1, 20), mean[0]+fee, None),
        ("buy", True, F(0), mean[0]-fee, TOTAL_CAP),
        ("top_buy", False, F(0), mean[0]-fee, NAME_CAP),
    ]
    for label, total_active, held, gradient, cap in trial:
        face = certificate.Face({SID: label}, total_active)
        matrix, rhs, _, _, _ = certificate.face_system([SID], {SID: held}, face, mean, cov)
        require(matrix[0][0] == GAMMA * cov[0][0] and rhs[0] == gradient, "R59/gradient", "знак комиссии или кривизна расходятся")
        if cap is not None:
            require(matrix[0][1] == matrix[1][0] == 1 + cap * fee and rhs[1] == cap,
                    "R59/cap", "граница после комиссии расходится")

    answer = process(target_request(rate))
    x, q = F(answer["x"]), answer["shares"]
    account = account_module.Account(SIGNAL, F(CAPITAL, 1_000_000), (SID,), {SID: 0}, {SID: F(MARK, 100)})

    def details(weight):
        return {case: dict(weight=weight, classification="synthetic") for case in account_module.CASES}

    check, confirmed, _ = account_module.certified_target(details(x), account, SID)
    require(check == "CELL" and confirmed == q, "R59/lot", "целые цели расходятся")
    boundary = F(28, 1_000)
    lower = account_module.certified_target(details(boundary - F(1, 10**12)), account, SID)[1]
    edge = account_module.certified_target(details(boundary), account, SID)[1]
    conflicting = details(boundary)
    conflicting[account_module.CASES[0]]["weight"] = boundary - F(1, 10**12)
    cell_status, none, cells = account_module.certified_target(conflicting, account, SID)
    require((lower, edge, cell_status, none, set(cells.values())) == (27, 28, "UNKNOWN", None, {27, 28}),
            "R59/lot", "граница или конфликт целых ячеек расходятся")
    total_cap, name_cap = cap_bounds(fee)
    return dict(
        scope="SYNTHETIC_ONLY", bp=rate, mean_bp=mean[0]*10_000, variance=cov[0][0],
        gamma=certificate.GAMMA, buy_rhs=mean[0]-fee, sell_rhs=mean[0]+fee,
        total_cap=total_cap, name_cap=name_cap, derivative_at_cap=mean[0]-fee-GAMMA*cov[0][0]*name_cap,
        fraction=x, real_shares=x * CAPITAL / (MARK * CENT_MICRO), shares=q, boundary=answer["boundary"],
        r59_cell=check, r59_shares=confirmed, r59_below_integer_boundary=lower, r59_on_integer_boundary=edge,
        r59_conflicting_cells=cell_status,
    )


def direct_score(rate, qty):
    """Моменты двух денежных исходов у заранее определенного лота"""
    weight = F(qty * MARK * CENT_MICRO, CAPITAL)
    fee = F(rate, 10_000)
    outcomes = [1 + weight*(F(bp, 10_000)-fee) for bp in (UP, DOWN)]
    mean = sum(outcomes, F(0)) / 2
    variance = sum(((outcome-mean)**2 for outcome in outcomes), F(0)) / 2
    return mean, variance, mean - 1 - F(GAMMA, 2)*variance


def neighbor_rows(target):
    rate = target["bp"]
    floor_q = target["shares"]
    cap_lot = floor(target["name_cap"] * CAPITAL / (MARK * CENT_MICRO))
    quantities = [qty for qty in (floor_q - 1, floor_q, floor_q + 1) if 0 <= qty <= cap_lot]
    result = []
    for qty in quantities:
        mean, var, utility = direct_score(rate, qty)
        result.append(dict(
            scope="SYNTHETIC_ONLY", bp=rate, shares=qty, prescribed_lot=qty == floor_q,
            mean_net_return=mean-1, variance=var, utility=utility, utility_bp=utility*10_000,
        ))
    return result


def joint_cash_intervals() -> list[dict[str, Any]]:
    units = [10500 * (CENT_MICRO + bp) for bp in FEES]
    starts = sorted({0, *(n * unit for n in range(1, DESIRED+1) for unit in units)})
    return [dict(
        scope="SYNTHETIC_ONLY", cash_min_micro=left, cash_max_micro=None if right is None else right-1,
        sent_3=min(DESIRED, left//units[0]), sent_10=min(DESIRED, left//units[1]),
    ) for left, right in zip(starts, [*starts[1:], None], strict=True)]


def cash_rows(r58, rate):
    cases = [
        ("base", BASE_CASH, 0), ("right_open", BASE_CASH, RIGHT), ("right_paid_locked", BASE_CASH, RIGHT),
        ("right_available", BASE_CASH+RIGHT, 0),
    ]
    for b in FEES:
        threshold = DESIRED * 10500 * (CENT_MICRO+b)
        for label, delta in (("minus_micro", -1), ("equal", 0), ("plus_micro", 1)):
            cases.append((f"threshold_{b}_{label}", threshold+delta, 0))
    output = []
    for case, cash, not_free in cases:
        result = one_packet(r58, rate, cash, rights=not_free if case == "right_open" else 0)
        reserve = result["reserve_micro"]
        output.append(dict(
            scope="SYNTHETIC_ONLY", case=case, bp=rate, cash_micro=cash, right_not_in_cash_micro=not_free, desired=DESIRED,
            limit_cents=result["limit_cents"], sent=result["sent"], clipped_shares=DESIRED-result["sent"],
            full_reserve_micro=DESIRED * result["limit_cents"] * (CENT_MICRO + rate),
            reserve_micro=reserve, remaining_cash_micro=cash-reserve, reserve_over_initial=F(reserve, CAPITAL),
            remaining_cash_over_initial=F(cash-reserve, CAPITAL),
        ))
    return output


def proportional_cell(raw, sent, desired):
    lower = max(ceil(F(q*raw, d)) for q, d in zip(sent, desired, strict=True))
    upper = [ceil(F((q+1)*raw, d))-1 for q, d in zip(sent, desired, strict=True) if q < d]
    return lower, min(upper) if upper else None


def multi_packet(r58, bp):
    b, x = "SYNTHETIC_B", "SYNTHETIC_EXIT"
    marks = {SID: 10001, b: 8001, x: 10001}
    held, targets = {SID: 1, b: 2, x: 5}, {SID: 8, b: 8, x: 0}
    active, cash = (SID, b), 708_500_000
    result = source_packet(r58, marks, held, targets, active, cash, unsettled=123_000_000, rights=20_000_000)
    unchanged = source_packet(r58, marks, held, targets, active, cash)
    require(result == unchanged, "R58/multi", "несвободные деньги повлияли на сумму покупки")
    desired = (7, 6)
    limits = tuple(floor(F(21, 20)*marks[sid]) for sid in active)
    units = tuple(F(limit) * (CENT_MICRO+bp) for limit in limits)
    raw = int(sum(q*price for q, price in zip(desired, units, strict=True)))
    factor = min(F(1), F(cash, raw))
    sent = tuple(floor(q * factor) for q in desired)
    reserve = sum(q*price for q, price in zip(sent, units, strict=True))
    expected = {sid: (q, limit, False) for sid, q, limit in zip(active, sent, limits, strict=True)}
    sell_limit = ceil(F(19, 20)*marks[x])
    expected[x] = (-5, sell_limit, True)
    actual = {r["security_id"]: (r["change"], r["limit_cents"], r["required_exit"]) for r in result["orders"]}
    require(actual == expected and result["reserve_micro"] == reserve, "R58/multi", "штатный многопозиционный пакет расходится")
    low, high = proportional_cell(raw, sent, desired)
    require(low <= cash and (high is None or cash <= high), "R58/multi", "касса не попала в аналитический интервал")
    bounds = [(low, True), (low-1, False), (high, True), (None if high is None else high+1, False)]
    for boundary, inside in bounds:
        if boundary is not None and boundary >= 0:
            at_boundary = source_packet(r58, marks, held, targets, active, boundary)
            require((at_boundary == result) == inside, "R58/multi", "соседняя кассовая граница расходится")
    summary = dict(
        scope="SYNTHETIC_ONLY", bp=bp, cash_micro=cash, unsettled_micro=123_000_000, rights_micro=20_000_000,
        uncut_reserve_micro=raw, factor=factor, reserve_micro=int(reserve), remaining_cash_micro=cash-int(reserve),
        reserve_over_initial=reserve/CAPITAL, remaining_cash_over_initial=(cash-reserve)/CAPITAL,
        cash_min_micro=low, cash_max_micro=high, boundary_controls="MATCH", unsettled_and_rights_removed_same_packet=True,
    )
    details = [
        dict(
            scope="SYNTHETIC_ONLY", bp=bp, security_id=sid, held=held[sid], target=targets[sid],
            desired_change=targets[sid]-held[sid], before_floor_shares=(targets[sid]-held[sid])*factor if sid != x else None,
            sent=q, limit_cents=limit, required_exit=mandatory,
            reserve_micro=q * limit * (CENT_MICRO+bp) if q > 0 else 0,
        ) for sid, (q, limit, mandatory) in expected.items()
    ]
    return summary, details

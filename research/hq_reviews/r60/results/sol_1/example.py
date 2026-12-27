"""Искусственное состояние и аналитический эталон Марковица"""

from datetime import date, timedelta
from fractions import Fraction as F
from math import floor
from typing import Any

from research.hq_reviews.r58.results.sol_1 import adapter as portfolio
from research.hq_reviews.r59.results.sol_1.adapter import packet_targets
from research.hq_reviews.r59.results.sol_1.solver.account import CASES, matrix_hash, parse_account, require
from research.hq_reviews.r59.results.sol_1.solver.certificate import FEE, GAMMA, MIN_GROSS, NAME, RISKY, Face, check
from research.hq_reviews.r59.results.sol_1.solver.proof import form_problem, target_rows
from research.hq_reviews.r59.results.sol_1.solver.scenarios import build


MODEL, SIGNAL, NEXT = "M", "2019-12-31", "2020-01-02"
CAP, HOLD, EXIT = "SYN_CAP", "SYN_HOLD", "SYN_EXIT"
ZEROS = tuple(f"SYN_ZERO_{i:02}" for i in range(1, 15))
ACTIVE = (CAP, HOLD, *ZEROS)
KEY = ("SYNTHETIC", MODEL, SIGNAL)
NAV_MICRO = 16_000_000_000
CENT_MICRO = 10_000
BASE_PRICE = 2_500
RETURN_SHOCK = F(1, 8)
VARIANCE = RETURN_SHOCK**2 / 30
CURVATURE = GAMMA * VARIANCE
CURRENT = dict.fromkeys(ACTIVE, F(0)) | {HOLD: F(1, 16), EXIT: F(1, 32)}
FREE_STATIONARY = {CAP: F(5, 8), HOLD: F(5, 64), **dict.fromkeys(ZEROS, F(-5, 8))}
MEANS = {sid: CURVATURE * target for sid, target in FREE_STATIONARY.items()}


def usd(micro):
    whole, remainder = divmod(micro, 1_000_000)
    return f"{whole}.{remainder:06d}".rstrip("0").rstrip(".")


def known_optimum():
    capital = (1 - FEE * CURRENT[EXIT]) / (1 + FEE * NAME)
    weights = dict.fromkeys(CURRENT, F(0)) | {CAP: NAME * capital, HOLD: CURRENT[HOLD]}
    cap_multiplier = (MEANS[CAP] - CURVATURE * weights[CAP] - FEE) / (1 + FEE * NAME)
    multipliers = dict.fromkeys(ACTIVE, F(0)) | {CAP: cap_multiplier}
    return weights, capital, multipliers


def share_cell(price_cents, weight):
    return F(NAV_MICRO, CENT_MICRO * price_cents) * weight


def buy_limit(price_cents):
    return 105 * price_cents // 100


def lot_reserve(price_cents):
    return buy_limit(price_cents) * (CENT_MICRO + int(FEE * CENT_MICRO))


def full_buy_reserve():
    weights, _, _ = known_optimum()
    return floor(share_cell(BASE_PRICE, weights[CAP])) * lot_reserve(BASE_PRICE)


def own_request(price_cents, cash_micro, targets=None) -> dict[str, Any]:
    # У SYN_CAP нет входящего остатка, поэтому изменение его цены сохраняет NAV
    prices = {**dict.fromkeys(ACTIVE, BASE_PRICE), CAP: price_cents, EXIT: 5_000}
    positions = {HOLD: 40, EXIT: 10}
    equity = sum(q * prices[sid] * CENT_MICRO for sid, q in positions.items())
    pending = NAV_MICRO - cash_micro - equity
    require(pending >= 0 and cash_micro >= 0, (*KEY, "cash_micro"), "касса вне искусственного состояния")
    account = dict(model=MODEL, date=SIGNAL, cash_micro=cash_micro, nav_micro=NAV_MICRO,
                   stock=positions, marks_cents={sid: prices[sid] for sid in positions}, rights=[],
                   unsettled=[dict(security_id="SYN_PENDING", origin="2019-12-27", release=NEXT, amount_micro=pending)])
    universe = [dict(signal=SIGNAL, security_id=sid, active="1", ordinal=str(i)) for i, sid in enumerate(ACTIVE, 1)]
    universe.append(dict(signal=SIGNAL, security_id=EXIT, active="0", ordinal=""))
    marks = [dict(**row, signal_at_utc=SIGNAL + "T23:00:00+00:00", next_session=NEXT, source_next_session=NEXT,
                  admission="CONDITIONAL", nominal_mark_admitted="1", mark_status="conditional_nominal_close",
                  mark_usd=usd(prices[row["security_id"]] * CENT_MICRO)) for row in universe]
    request = dict(op="prepare", model=MODEL, date=SIGNAL, account=account, universe=universe, marks=marks)
    if targets is not None:
        request.update(op="packet", targets=targets)
    return request


def forecast_fixture():
    starts = [date(2019, 1, 1) + timedelta(days=3 * i) for i in range(60)]
    intervals = [[(day + timedelta(days=i)).isoformat() for i in range(3)] for day in starts]
    ranks = [[0.5] * len(ACTIVE) for _ in starts]
    for i in range(len(ACTIVE)):
        ranks[2 * i][i] = 0.05
        ranks[2 * i + 1][i] = 0.95
    knots = [[float(MEANS[sid] + offset) for offset in (-RETURN_SHOCK, F(0), RETURN_SHOCK)] for sid in ACTIVE]
    return dict(signal=SIGNAL, ids=list(ACTIVE), training_dates=[day.isoformat() for day in starts],
                last_train_exit=intervals[-1][-1], intervals=intervals, weight="1/60", ranks=ranks,
                forecasts={"history": knots})


def stage_request(price_cents=BASE_PRICE, cash_micro=None) -> dict[str, Any]:
    cash = full_buy_reserve() - 1 if cash_micro is None else cash_micro
    prepared = portfolio.process(own_request(price_cents, cash))
    require(prepared["status"] == "OK", KEY, str(prepared.get("issues")), prepared["status"])
    forecast = forecast_fixture()
    _, matrices = build(forecast, SIGNAL, ACTIVE)
    hashes = {mode: matrix_hash(rows) for mode, rows in matrices.items()}
    return dict(op="stage", model=MODEL, date=SIGNAL, state=prepared["state"], holdings=prepared["holdings"],
                quotes=prepared["quotes"], forecast=forecast, matrix_sha256=hashes)


def check_moment_construction(case):
    scenarios, means, covariance = case.law
    for row_index, row in enumerate(scenarios):
        wanted = MEANS.copy()
        if row_index < 2 * len(ACTIVE):
            column, upper = divmod(row_index, 2)
            wanted[ACTIVE[column]] += RETURN_SHOCK if upper else -RETURN_SHOCK
        require(tuple(row) == tuple(wanted[sid] for sid in ACTIVE), (*case.key, row_index + 1),
                "сценарий отличается от парной конструкции")
    require(means == [MEANS[sid] for sid in ACTIVE], case.key, "иное точное среднее")
    require(covariance == [[VARIANCE if i == j else F(0) for j in range(len(ACTIVE))]
                          for i in range(len(ACTIVE))] and case.pivots == [VARIANCE] * len(ACTIVE),
            case.key, "ковариация отличается от положительной диагональной")
    require(case.current == CURRENT, case.key, "подменены текущие доли искусственного счета")


def analytical_result(account, cases, matrix_hashes) -> dict[str, Any]:
    """Проверить заданные формулой веса и множители подстановкой в исходные условия"""
    weights, capital, multipliers = known_optimum()
    labels = dict.fromkeys(ZEROS, "zero") | {CAP: "top_buy", HOLD: "hold"}
    face = Face(labels, False)
    checks, summaries = {}, {}
    for name in CASES:
        case = cases[name]
        check_moment_construction(case)
        require(case.matrix_sha256 == matrix_hashes[name.split("/")[0]], case.key, "иная версия матрицы")
        proof = check(case.names, case.current, face, case.law, weights, F(0), multipliers)
        require(proof["status"] == "CERTIFIED" and proof["capital"] == capital,
                case.key, "аналитический вектор не удовлетворяет условиям")
        checks[name] = proof
        summaries[name] = dict(matrix_sha256=case.matrix_sha256, positive_pivots=len(case.pivots),
                               minimum_pivot=VARIANCE, min_gross=proof["gross_min"],
                               cap_weight=proof["positions"][CAP]["weight"], hold_weight=proof["positions"][HOLD]["weight"],
                               hold_slack=proof["positions"][HOLD]["hold_slack"], cap_multiplier=multipliers[CAP])
    rows, issues = target_rows(account, checks)
    require(not issues, KEY, "нет согласованных целых во всех четырех представлениях", "UNKNOWN")
    targets = packet_targets(account, rows)

    proof = checks[CASES[0]]
    width = proof["half_width"]
    hold_gradient = MEANS[HOLD] - CURVATURE * weights[HOLD]
    gross = capital + MEANS[CAP] * weights[CAP] + MEANS[HOLD] * weights[HOLD] - RETURN_SHOCK * weights[CAP]
    require(multipliers[CAP] > 0 and 0 < hold_gradient < width and proof["gross_min"] == gross >= MIN_GROSS
            and proof["total_slack"] == RISKY * capital - sum(weights.values()) > 0
            and all(proof["positions"][sid]["lower_multiplier"] > 0 for sid in ZEROS), KEY,
            "не выполнены строгие условия искусственного примера")
    no_fee = dict.fromkeys(CURRENT, F(0)) | {CAP: NAME, HOLD: FREE_STATIONARY[HOLD]}
    require(no_fee[HOLD] > CURRENT[HOLD] and no_fee[HOLD] < NAME and sum(no_fee.values()) < RISKY
            and MEANS[CAP] - CURVATURE * no_fee[CAP] > 0 and MEANS[HOLD] - CURVATURE * no_fee[HOLD] == 0
            and all(MEANS[sid] < 0 for sid in ZEROS), KEY, "не доказана чувствительность удержания к комиссии")
    return dict(
        kind="ANALYTICAL_SYNTHETIC", targets=targets,
        mathematical_check=dict(status="PROVED", criterion="STRICTLY_CONCAVE_MARKOWITZ", means=MEANS,
                                covariance_diagonal=VARIANCE, covariance_off_diagonal=0, objective_hessian=-CURVATURE,
                                exact_current=CURRENT, coefficients_from_stationary_weights=FREE_STATIONARY,
                                weights=weights, capital=capital, turnover=proof["turnover"], exit_turnover=CURRENT[EXIT],
                                cap_multiplier=multipliers[CAP], risky_multiplier=0, total_slack=proof["total_slack"],
                                subgradient_half_width=width, hold_gradient=hold_gradient, hold_slack=width - hold_gradient,
                                zero_lower_multiplier=width - MEANS[ZEROS[0]], min_gross=gross,
                                continuous_cap_shares=weights[CAP] * account.nav / account.marks[CAP],
                                hold_without_fee=dict(weight=no_fee[HOLD], shares=floor(no_fee[HOLD] * account.nav /
                                                                                      account.marks[HOLD])),
                                representations=summaries),
    )


def proof_for(request) -> dict[str, Any]:
    account = parse_account([request["state"]], request["holdings"], request["quotes"])
    cases = form_problem(account, request["forecast"])
    return analytical_result(account, cases, request["matrix_sha256"])


def analytical_targets(price_cents):
    weights, _, _ = known_optimum()
    quantities = dict.fromkeys(weights, 0)
    quantities[CAP] = floor(share_cell(price_cents, weights[CAP]))
    quantities[HOLD] = floor(share_cell(BASE_PRICE, weights[HOLD]))
    return {sid: {"shares": quantities[sid], "rule": "HOLD" if sid == HOLD else "CELL"} for sid in sorted(weights)}


def packet_at(price_cents, cash_micro, targets):
    request = own_request(price_cents, cash_micro, targets)
    result = portfolio.process(request)
    require(result["status"] == "OK", KEY, str(result.get("issues")), result["status"])
    return request, result


def threshold_study():
    weights, _, _ = known_optimum()
    cost = full_buy_reserve()
    stable_cell = floor(share_cell(BASE_PRICE, weights[CAP]))
    quantity_64_price = floor(F(NAV_MICRO, CENT_MICRO) * weights[CAP] / (stable_cell + 1))
    budget_limit_max = cost // (stable_cell * (CENT_MICRO + int(FEE * CENT_MICRO)))
    price_for_full_at_cash = (100 * (budget_limit_max + 1) - 1) // 105
    rows = []
    for case, price, cash in (
        ("CASH_ONE_MICRO_BELOW", BASE_PRICE, cost - 1), ("CASH_AT_LIMIT", BASE_PRICE, cost),
        ("PRICE_ONE_CENT_ABOVE", price_for_full_at_cash + 1, cost),
        ("PRICE_BELOW_CELL_EDGE", quantity_64_price, cost - 1),
    ):
        targets = analytical_targets(price)
        _, packet = packet_at(price, cash, targets)
        lot = lot_reserve(price)
        cell = targets[CAP]["shares"]
        allowed = min(cell, cash // lot)
        buys = [row for row in packet["orders"] if row["change"] > 0]
        exits = [row for row in packet["orders"] if row["required_exit"]]
        require(len(exits) == 1 and exits[0]["security_id"] == EXIT and exits[0]["change"] == -10, (*KEY, case),
                "кассовая отсечка изменила обязательный выход")
        require(buys == [dict(security_id=CAP, held=0, change=allowed, limit_cents=buy_limit(price), required_exit=False)]
                and packet["reserve_micro"] == allowed * lot, (*KEY, case), "подача расходится с точным условием")
        rows.append(dict(case=case, price_cents=price, cash_micro=cash, cap_target=cell, cap_sent=allowed,
                         buy_limit_cents=buy_limit(price), lot_reserve_micro=lot, reserve_micro=packet["reserve_micro"],
                         cash_after_reserve_micro=cash - packet["reserve_micro"], exit_sent=-10))
    condition = dict(cap_target_at_base=stable_cell, cash_threshold_for_target_micro=cost,
                     last_mark_cents_for_full_target_at_threshold=price_for_full_at_cash,
                     last_mark_cents_for_next_integer=quantity_64_price, base_mark_cents=BASE_PRICE,
                     cap_value_micro=weights[CAP] * NAV_MICRO)
    return rows, condition

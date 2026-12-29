"""Доказанное решение M на датированных учебных входах R92, математика грани из R84"""

from fractions import Fraction as F
from hashlib import sha256
import struct
from typing import Any, NamedTuple


from r92_sol1_inputs import REVIEW_DIR, ROUND, load_pinned


R59_SOLVER = REVIEW_DIR / "r59/results/sol_1/solver"
YEARS = ("2019", "2021")
CODES = frozenset(f"CUSIP.ZZ{i:07d}" for i in range(1, 18))
START_NAV = 100_000_000_000
REQUEST_FIELDS = {"op", "synthetic", "year", "model", "signal", "date", "active", "marks_cents",
                  "next_session", "forecast", "matrix_sha256", "account"}
ACCOUNT_FIELDS = {"model", "date", "nav_micro", "cash_micro", "stock", "marks_cents", "rights", "unsettled"}
MODES = ("separate", "once")
REPRESENTATIONS = ("exact", "binary64")
CASES = tuple(f"{mode}/{representation}" for mode in MODES for representation in REPRESENTATIONS)
PROOF_FIELDS = {"capital", "turnover", "exit_turnover", "gross_min", "risky_slack", "fee_width",
                "covariance_pivots", "positions"}
POSITION_FIELDS = {"current", "weight", "subgradient", "cap_multiplier", "zero_multiplier", "lot", "floor"}


kit = load_pinned(ROUND / "kit.py",
                  "5b396533be601496a423868be7f1dcc958c6554e25ac774a0b52bcdc2c2e9010")
r58 = load_pinned(REVIEW_DIR / "r58/results/sol_1/adapter.py",
                  "f5e79a119366fc8383748b0c728d75179f0b3a5fa400e2128ed00df03c14559a")
scenarios = load_pinned(R59_SOLVER / "scenarios.py",
                        "4c476af778f9deb8f299cb6181b6716d640b4853306aad98de05f0b4e925081b")
certificate = load_pinned(R59_SOLVER / "certificate.py",
                          "1445ff242300739cc6a8580f94a8e58592ff171951973aae295fc526d4460a31")


FEE, CAP, RISKY = certificate.FEE, certificate.NAME, certificate.RISKY
GAMMA, MIN_GROSS = certificate.GAMMA, certificate.MIN_GROSS
ZERO = F(0)
CAP_POSITIONS = (0, 1, 2, 15)


class Prepared(NamedTuple):
    key: str
    active: tuple[str, ...]
    capped: frozenset[str]
    nav: int
    current: dict[str, F]
    marks: dict[str, int]


def fields(value, expected, key):
    r58.require(value is not None, key, "нет необходимых полей", "UNKNOWN")
    value = r58.object_value(value, key)
    r58.require(not (value.keys() - expected), key, "лишние поля")
    missing = sorted(expected - value.keys())
    r58.require(not missing, key, "отсутствуют поля " + ", ".join(missing), "UNKNOWN")
    return value


def integer(value, key, minimum=0):
    r58.require(value is not None, key, "нет целого значения", "UNKNOWN")
    return r58.amount(value, key, minimum)


def fraction(value, key):
    r58.require(value is not None, key, "нет точного числа", "UNKNOWN")
    r58.require(isinstance(value, str), key, "нужна строка точной дроби")
    try:
        exact = F(value)
    except (ValueError, ZeroDivisionError):
        raise r58.Refusal("STOP", key, "неверная точная дробь") from None
    r58.require(str(exact) == value, key, "неверная запись точной дроби")
    return exact


def open_total(rows, start, signal, end, due_field, key):
    r58.require(rows is not None, key, "нет списка денежных требований", "UNKNOWN")
    r58.require(isinstance(rows, list), key, "нужен список денежных требований")
    seen, total = set(), 0
    for row in rows:
        fields(row, {"security_id", "origin", due_field, "amount_micro"}, key)
        sid = row["security_id"]
        r58.require(isinstance(sid, str) and sid in CODES, key, "код вне вымышленного примера")
        origin = r58.iso_day(row["origin"], key + "/origin")
        item = f"{key}/{sid}/{origin}"
        r58.require(start <= origin <= signal and (sid, origin) not in seen,
                    item, "повтор, будущая дата или дата другого старта")
        seen.add((sid, origin))
        due = row[due_field]
        r58.require(due is not None, item, "нет срока требования", "UNKNOWN")
        if due != "OUTSIDE":
            due = r58.iso_day(due, item)
            r58.require(origin <= due <= end and (due_field == "planned" or origin < due),
                        item, "срок вне допустимых границ")
        total += integer(row["amount_micro"], item)
    return total


def account_fractions(raw, year, signal, marks, key):
    fields(raw, ACCOUNT_FIELDS, key)
    r58.require((raw["model"], raw["date"]) == ("M", signal), key, "счет другой книги или даты")
    nav = integer(raw["nav_micro"], key + "/nav_micro", 1)
    cash = integer(raw["cash_micro"], key + "/cash_micro")
    r58.require(raw["stock"] is not None and raw["marks_cents"] is not None,
                key, "нет состава позиций или отметок счета", "UNKNOWN")
    stock = r58.object_value(raw["stock"], key + "/stock")
    account_marks = r58.object_value(raw["marks_cents"], key + "/marks_cents")
    r58.require(stock.keys() == account_marks.keys(), key, "составы остатка и его отметок различаются")
    start, end = f"{int(year) - 1}-12-31", f"{year}-12-31"
    if signal == start:
        r58.require(nav == cash == START_NAV and not stock and raw["rights"] == raw["unsettled"] == [],
                    key, "первое решение требует 100000 USD и пустого счета")
    equity = {}
    for sid, held in stock.items():
        item = f"{key}/{sid}"
        r58.require(sid in CODES, item, "код вне вымышленного примера")
        mark = integer(account_marks[sid], item + "/marks_cents", 1)
        r58.require(sid in marks, item + "/marks_cents", "нет сигнальной отметки остатка", "UNKNOWN")
        r58.require(mark == marks[sid], item + "/marks_cents", "сигнальная отметка расходится с отметкой счета")
        equity[sid] = integer(held, item + "/stock", 1) * mark * r58.CENT_MICRO
    rights = open_total(raw["rights"], start, signal, end, "planned", key + "/rights")
    unsettled = open_total(raw["unsettled"], start, signal, end, "release", key + "/unsettled")
    r58.require(nav == cash + rights + unsettled + sum(equity.values()), key + "/nav_micro",
                "NAV расходится с компонентами счета")
    return nav, {sid: F(value, nav) for sid, value in equity.items()}


def build_context(request):
    request = fields(request, REQUEST_FIELDS, "request")
    r58.require(request["synthetic"] is True and request["op"] == "decide" and request["model"] == "M",
                "request", "разрешено учебное решение M")
    year, signal = request["year"], r58.iso_day(request["signal"], "signal")
    r58.require(year in YEARS and request["date"] == signal, "request", "дата вне сигнала или старта")
    key = f"M/{year}/{signal}"
    active = request["active"]
    r58.require(active is not None, key + "/active", "нет активного состава", "UNKNOWN")
    r58.require(isinstance(active, list) and len(active) == 16
                and all(isinstance(sid, str) and sid in CODES for sid in active)
                and len(set(active)) == len(active), key + "/active", "ожидаются 16 разных учебных выпусков")
    r58.require(request["forecast"] is not None, key + "/forecast", "нет прогноза", "UNKNOWN")
    hashes = fields(request["matrix_sha256"], set(MODES), key + "/matrix_sha256")
    r58.require(all(value is not None for value in hashes.values()), key + "/matrix_sha256",
                "нет хеша матрицы", "UNKNOWN")
    r58.require(request["marks_cents"] is not None, key + "/marks_cents", "нет отметок сигнала", "UNKNOWN")
    raw_marks = r58.object_value(request["marks_cents"], key + "/marks_cents")
    for sid in raw_marks:
        r58.require(sid in CODES, key + "/marks_cents", "код вне вымышленного примера")
    for sid in active:
        r58.require(sid in raw_marks, f"{key}/marks_cents/{sid}", "нет отметки активного выпуска", "UNKNOWN")
    marks = {sid: integer(value, f"{key}/marks_cents/{sid}", 1) for sid, value in raw_marks.items()}
    nav, fractions = account_fractions(request["account"], year, signal, marks, key + "/account")

    try:
        kit.check_snapshot(request)
    except (KeyError, ValueError, TypeError) as error:
        raise r58.Refusal("STOP", key + "/snapshot", f"не совпал закрепленный учебный срез R92 - {error}") from None
    except OSError:
        raise r58.Refusal("STOP", key + "/snapshot", "закрепленная опись срезов R92 недоступна") from None

    names, matrices = scenarios.build(request["forecast"], signal, active)
    caps = frozenset(names[i] for i in CAP_POSITIONS)
    current = {sid: fractions.get(sid, ZERO) for sid in (*names, *sorted(fractions.keys() - set(names)))}
    context = Prepared(key, names, caps, nav, current, {sid: marks[sid] for sid in current})

    laws = {}
    for mode in MODES:
        matrix = matrices[mode]
        raw = b"".join(struct.pack("<16d", *row) for row in matrix)
        r58.require(sha256(raw).hexdigest() == hashes[mode], f"{key}/{mode}",
                    "вычисленный SHA-256 матрицы отличается")
        law = certificate.moments(matrix, names)
        pivots = certificate.covariance_pivots(law[2])
        r58.require(len(pivots) == len(names) and all(pivot > 0 for pivot in pivots),
                    f"{key}/{mode}/covariance", "нет подтвержденной строгой ковариации", "UNKNOWN")
        laws[mode] = law, pivots
    return context, laws


def current_in(context, representation):
    if representation == "exact":
        return context.current
    return {sid: F(float(weight)) for sid, weight in context.current.items()}


def sign(value):
    return int(value > 0) - int(value < 0)


def cap_solution(current, capped):
    """Решить уравнение капитала на четырех потолках по знаку в точках излома"""
    at_cap = [weight for sid, weight in current.items() if sid in capped]
    fixed = sum((weight for sid, weight in current.items() if sid not in capped), ZERO)

    def equation_at(value):
        return value / CAP + FEE * (fixed + sum(abs(value - weight) for weight in at_cap)) - 1

    # Строго возрастающая левая часть определяет сторону каждого излома
    directions = {sid: -sign(equation_at(current[sid])) for sid in current if sid in capped}
    denominator = 1 + FEE * CAP * sum(directions.values())
    shift = sum((direction * current[sid] for sid, direction in directions.items()), ZERO)
    capital = (1 - FEE * (fixed - shift)) / denominator
    return capital, directions


def portfolio_gradients(context, law, weights):
    _, mean, covariance = law
    active_weights = [weights[sid] for sid in context.active]
    return {sid: mu - GAMMA * certificate.dot(row, active_weights)
            for sid, mu, row in zip(context.active, mean, covariance, strict=True)}


def position_lot(context, sid, weight):
    return weight * context.nav / (context.marks[sid] * r58.CENT_MICRO)


def issue_proof(context, law, pivots, current):
    capital, directions = cap_solution(current, context.capped)
    weights = {sid: CAP * capital if sid in context.capped else ZERO for sid in current}
    gradients = portfolio_gradients(context, law, weights)
    fee_width = FEE * (1 + CAP * sum(gradients[sid] for sid in directions))
    fee_width /= 1 + FEE * CAP * sum(directions.values())
    positions = {}
    for sid, weight in weights.items():
        cap_multiplier = zero_multiplier = ZERO
        sub = directions.get(sid, -1 if current[sid] else 1)
        if sid in context.capped:
            cap_multiplier = gradients[sid] - fee_width * sub
        elif sid in gradients:
            zero_multiplier = fee_width * sub - gradients[sid]
        lot = position_lot(context, sid, weight)
        positions[sid] = dict(current=str(current[sid]), weight=str(weight), subgradient=str(sub),
                              cap_multiplier=str(cap_multiplier), zero_multiplier=str(zero_multiplier),
                              lot=str(lot), floor=lot.numerator // lot.denominator)

    turnover = sum((abs(weights[sid] - entry) for sid, entry in current.items()), ZERO)
    exit_turnover = sum((entry for sid, entry in current.items() if sid not in context.active), ZERO)
    active_weights = [weights[sid] for sid in context.active]
    minimum = min(capital + certificate.dot(row, active_weights) for row in law[0])
    return dict(capital=str(capital), turnover=str(turnover), exit_turnover=str(exit_turnover),
                gross_min=str(minimum), risky_slack=str(RISKY * capital - sum(active_weights)),
                fee_width=str(fee_width), covariance_pivots=[str(value) for value in pivots], positions=positions)


def check_proof(context, law, pivots, current, raw, key, *, insufficient="STOP"):
    fields(raw, PROOF_FIELDS, key)
    scalars = {name: fraction(raw[name], key + "/" + name) for name in
               ("capital", "turnover", "exit_turnover", "gross_min", "risky_slack", "fee_width")}
    capital, fee_width = scalars["capital"], scalars["fee_width"]
    supplied_pivots = raw["covariance_pivots"]
    r58.require(supplied_pivots is not None, key + "/covariance", "нет пивотов ковариации", "UNKNOWN")
    r58.require(supplied_pivots == [str(value) for value in pivots], key + "/covariance",
                "не совпали точные положительные пивоты")
    r58.require(all(weight >= 0 for weight in current.values()) and sum(current.values()) <= 1,
                key + "/current", "входящие доли вне условий R59", "UNKNOWN")
    positions = fields(raw["positions"], set(current), key + "/positions")
    rows = {}
    for sid, row in positions.items():
        item = f"{key}/positions/{sid}"
        fields(row, POSITION_FIELDS, item)
        rows[sid] = {name: fraction(row[name], item + "/" + name) for name in POSITION_FIELDS - {"floor"}}
    weights = {sid: row["weight"] for sid, row in rows.items()}
    active_weights = [weights[sid] for sid in context.active]
    turnover = sum(abs(weights[sid] - current[sid]) for sid in current)
    exit_turnover = sum(current[sid] for sid in current if sid not in context.active)
    r58.require(capital > 0 and capital == 1 - FEE * turnover
                and scalars["turnover"] == turnover and scalars["exit_turnover"] == exit_turnover,
                key + "/capital", "нарушена связь капитала, комиссии и оборота")
    risky_slack = RISKY * capital - sum(active_weights)
    gross_min = min(capital + certificate.dot(row, active_weights) for row in law[0])
    r58.require(scalars["risky_slack"] == risky_slack, key + "/risky_slack", "не совпал запас общего лимита")
    r58.require(risky_slack > 0, key + "/risky_slack", "нет строгого запаса общего лимита", insufficient)
    r58.require(scalars["gross_min"] == gross_min, key + "/gross_min", "не совпал минимум сценарного множителя")
    r58.require(gross_min >= MIN_GROSS, key + "/gross_min", "не доказана допустимость во всех сценариях", insufficient)
    actual_width = FEE * (1 + CAP * sum(rows[sid]["cap_multiplier"] for sid in context.active))
    r58.require(fee_width == actual_width, key + "/fee_width", "не совпал множитель комиссии")
    r58.require(fee_width > 0, key + "/fee_width", "нет положительного множителя комиссии", insufficient)

    gradients = portfolio_gradients(context, law, weights)
    quantities = {}
    for sid in current:
        item, row = f"{key}/positions/{sid}", rows[sid]
        weight, sub = weights[sid], row["subgradient"]
        delta = weight - current[sid]
        r58.require(row["current"] == current[sid] and
                    (sub == sign(delta) if delta else -1 <= sub <= 1),
                    item, "не совпали входящая доля или субградиент оборота")
        beta, lower = row["cap_multiplier"], row["zero_multiplier"]
        expected_weight = CAP * capital if sid in context.capped else ZERO
        r58.require(weight == expected_weight and 0 <= weight <= CAP * capital, item,
                    "вес вне заданной грани")
        if sid in context.active:
            r58.require(beta * (CAP * capital - weight) == lower * weight == 0,
                        item, "нарушена дополняющая нежесткость")
            r58.require(gradients[sid] - fee_width * sub - beta + lower == 0, item, "не выполнена стационарность")
            r58.require(beta >= 0 and lower >= 0 and (beta > 0 if sid in context.capped else lower > 0),
                        item, "нет строгого запаса на заданной грани", insufficient)
        else:
            r58.require(beta == lower == 0, item, "для фиксированного выхода передан лишний множитель")
        lot = position_lot(context, sid, weight)
        count = integer(positions[sid]["floor"], item + "/floor")
        r58.require(row["lot"] == lot and count <= lot < count + 1,
                    item, "точное количество вне заявленной целой ячейки")
        quantities[sid] = count
    return quantities


def one_target(context, quantities):
    targets = {}
    for sid in context.current:
        values = [quantities[case][sid] for case in CASES]
        r58.require(len(set(values)) == 1, f"{context.key}/targets/{sid}",
                    "четыре представления дают разные целые " + ", ".join(map(str, values)), "UNKNOWN")
        targets[sid] = dict(shares=values[0], rule="CELL")
    return targets


def process(request) -> dict[str, Any]:
    """Доказать одну грань из собственного состояния на сигнале"""
    try:
        context, laws = build_context(request)
        proof, quantities = {}, {}
        for case in CASES:
            mode, representation = case.split("/")
            law, pivots = laws[mode]
            current = current_in(context, representation)
            proof[case] = issue_proof(context, law, pivots, current)
            quantities[case] = check_proof(context, law, pivots, current, proof[case], f"{context.key}/{case}",
                                           insufficient="UNKNOWN")
        return dict(status="OK", request_sha256=kit.digest(request), targets=one_target(context, quantities), proof=proof)
    except r58.Refusal as error:
        return dict(status=error.status, issues=[error.issue])
    except (ValueError, TypeError, KeyError) as error:
        return dict(status="STOP", issues=[dict(key="request", reason=str(error) or type(error).__name__)])


def verify(request, answer) -> dict[str, Any]:
    """Проверить предъявленные веса, множители и ячейки по исходной постановке"""
    try:
        context, laws = build_context(request)
        r58.require(answer is not None, context.key, "нет ответа решения", "UNKNOWN")
        answer = r58.object_value(answer, context.key + "/answer")
        r58.require(answer.get("status") == "OK", context.key + "/answer", "нет успешного свидетельства", "UNKNOWN")
        fields(answer, {"status", "request_sha256", "targets", "proof"}, context.key + "/answer")
        r58.require(answer["request_sha256"] == kit.digest(request), context.key + "/request_sha256",
                    "свидетельство другого запроса")
        proof = fields(answer["proof"], set(CASES), context.key + "/proof")
        quantities = {}
        for case in CASES:
            mode, representation = case.split("/")
            law, pivots = laws[mode]
            quantities[case] = check_proof(context, law, pivots, current_in(context, representation),
                                           proof[case], f"{context.key}/{case}")
        expected = one_target(context, quantities)
        targets = fields(answer["targets"], set(expected), context.key + "/targets")
        for sid, target in targets.items():
            item = context.key + "/targets/" + sid
            fields(target, {"shares", "rule"}, item)
            integer(target["shares"], item + "/shares")
            r58.require(target == expected[sid], item, "цель расходится с четырьмя проверенными ячейками")
        return dict(status="OK")
    except r58.Refusal as error:
        return dict(status=error.status, issues=[error.issue])
    except (ValueError, TypeError, KeyError) as error:
        return dict(status="STOP", issues=[dict(key="answer", reason=str(error) or type(error).__name__)])

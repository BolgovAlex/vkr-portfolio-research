"""Марковиц на начальной внутренней грани R93 и последующей грани R92"""

from dataclasses import dataclass
from fractions import Fraction
from hashlib import sha256
import struct
import sys

from r93_sol1_inputs import REVIEW, ROOT, ROUND, load_pinned, pinned_bytes


R92 = REVIEW / "r92/results/sol_1"
R92_SUPPORT = R92 / "r92_sol1_inputs.py"
pinned_bytes(ROOT, R92_SUPPORT, "fef6059e3e600323306139f8cef1b013d25bb618cc893384a34af0b46e8ad060")
support = sys.modules.get(R92_SUPPORT.stem)
if support is not None and getattr(support, "__file__", None) != str(ROOT / R92_SUPPORT):
    raise ImportError("вспомогательный модуль R92 уже загружен из другого каталога")
previous = load_pinned(R92 / "decision.py", "ea7bac67505c3946dd5d9e9edb5b10888a7141dbcc61659fb5b07180cf801ec4")
kit = load_pinned(ROUND / "kit.py", "bf141d73464a3b416e556e23a1e6ec8184f9573c9f7a7abefc091ff023e04b68")

r58, certificate = previous.r58, previous.certificate
fields, integer, fraction = previous.fields, previous.integer, previous.fraction
FEE, CAP, RISKY = previous.FEE, previous.CAP, previous.RISKY
GAMMA, MIN_GROSS = previous.GAMMA, previous.MIN_GROSS
CASES, MODES, YEARS = previous.CASES, previous.MODES, previous.YEARS
ZERO = Fraction(0)
AXIS = 15
FIRST = "FIRST_INTERIOR"
ANSWER_FIELDS = {"status", "request_sha256", "targets", "proof"}
FIRST_FIELDS = {"phase", "selected", "gamma", "capital", "mean", "covariance", "covariance_pivots",
                "risky_slack", "gross_min", "positions"}
POSITION_FIELDS = {"weight", "residual", "zero_multiplier", "cap_slack", "lot", "floor"}


@dataclass(frozen=True)
class Signal:
    key: str
    date: str
    first: bool
    nav: int
    marks: dict
    active: tuple


@dataclass(frozen=True)
class Law:
    rows: list
    mean: list
    covariance: list
    pivots: list


def check_request(request) -> Signal:
    request = fields(request, previous.REQUEST_FIELDS, "request")
    r58.require(request["op"] == "decide" and request["synthetic"] is True and request["model"] == "M",
                "request", "разрешен учебный сигнал M")
    year = request["year"]
    signal = r58.iso_day(request["signal"], "signal")
    r58.require(year in YEARS and request["date"] == signal, "request", "дата вне сигнала или старта")
    key = f"M/{year}/{signal}"
    active = request["active"]
    r58.require(active is not None, key + "/active", "нет активного состава", "UNKNOWN")
    r58.require(isinstance(active, list) and len(active) == 16
                and all(isinstance(sid, str) and sid in previous.CODES for sid in active)
                and len(set(active)) == len(active), key + "/active", "ожидаются 16 разных учебных выпусков")
    r58.require(request["forecast"] is not None, key + "/forecast", "нет прогноза", "UNKNOWN")
    hashes = fields(request["matrix_sha256"], set(MODES), key + "/matrix_sha256")
    r58.require(all(value is not None for value in hashes.values()), key + "/matrix_sha256",
                "нет хеша матрицы", "UNKNOWN")
    r58.require(request["marks_cents"] is not None, key + "/marks_cents", "нет сигнальных отметок", "UNKNOWN")
    raw_marks = r58.object_value(request["marks_cents"], key + "/marks_cents")
    r58.require(raw_marks.keys() <= previous.CODES, key + "/marks_cents", "код вне вымышленного примера")
    for sid in active:
        r58.require(sid in raw_marks, f"{key}/marks_cents/{sid}", "нет отметки активного выпуска", "UNKNOWN")
    marks = {sid: integer(value, f"{key}/marks_cents/{sid}", 1) for sid, value in raw_marks.items()}
    nav, _ = previous.account_fractions(request["account"], year, signal, marks, key + "/account")
    try:
        kit.check_snapshot(request)
    except OSError:
        raise r58.Refusal("STOP", key + "/snapshot", "закрепленная опись R93 недоступна") from None
    except (ValueError, KeyError, TypeError) as error:
        raise r58.Refusal("STOP", key + "/snapshot", f"не совпал закрепленный учебный срез R93 - {error}") from None
    return Signal(key, signal, signal == f"{int(year) - 1}-12-31", nav, marks, tuple(active))


def first_laws(signal: Signal, request: dict) -> dict[str, Law]:
    names, matrices = previous.scenarios.build(request["forecast"], signal.date, signal.active)
    laws = {}
    for mode in MODES:
        matrix = matrices[mode]
        raw = b"".join(struct.pack("<16d", *row) for row in matrix)
        key = f"{signal.key}/{mode}"
        r58.require(sha256(raw).hexdigest() == request["matrix_sha256"][mode], key,
                    "не совпал вычисленный SHA-256 матрицы")
        rows, mean, covariance = certificate.moments(matrix, names)
        pivots = certificate.covariance_pivots(covariance)
        r58.require(len(pivots) == len(names) and all(value > 0 for value in pivots),
                    key + "/covariance", "строгая вогнутость не доказана", "UNKNOWN")
        laws[mode] = Law(rows, mean, covariance, pivots)
    return laws


def lot_at(signal: Signal, sid: str, weight: Fraction) -> Fraction:
    return weight * signal.nav / (signal.marks[sid] * r58.CENT_MICRO)


def moment_fields(law: Law) -> dict:
    return dict(mean=list(map(str, law.mean)), covariance=[list(map(str, row)) for row in law.covariance],
                covariance_pivots=list(map(str, law.pivots)))


def issue_first(signal: Signal, law: Law) -> dict:
    x = (law.mean[AXIS] - FEE) / (GAMMA * law.covariance[AXIS][AXIS])
    capital = 1 - FEE * x
    positions = {}
    for i, sid in enumerate(signal.active):
        weight = x if i == AXIS else ZERO
        residual = law.mean[i] - FEE - GAMMA * law.covariance[i][AXIS] * x
        lot = lot_at(signal, sid, weight)
        positions[sid] = dict(weight=str(weight), residual=str(residual), zero_multiplier=str(-residual),
                              cap_slack=str(CAP * capital - weight), lot=str(lot),
                              floor=lot.numerator // lot.denominator)
    return dict(phase=FIRST, selected=signal.active[AXIS], gamma=str(GAMMA), capital=str(capital),
                risky_slack=str(RISKY * capital - x), gross_min=str(min(capital + x * row[AXIS] for row in law.rows)),
                positions=positions, **moment_fields(law))


def check_first(signal: Signal, law: Law, raw: dict, key: str, *, insufficient="STOP") -> dict[str, int]:
    fields(raw, FIRST_FIELDS, key)
    r58.require(raw["phase"] == FIRST and raw["selected"] == signal.active[AXIS]
                and fraction(raw["gamma"], key + "/gamma") == GAMMA, key, "не совпали грань, выпуск или гамма")
    for name, value in moment_fields(law).items():
        r58.require(raw[name] is not None, f"{key}/{name}", "нет исходного момента или пивота", "UNKNOWN")
        r58.require(raw[name] == value, f"{key}/{name}", "не совпало точное значение")
    positions = fields(raw["positions"], set(signal.active), key + "/positions")
    rows = {}
    for sid in signal.active:
        item = key + "/positions/" + sid
        row = fields(positions[sid], POSITION_FIELDS, item)
        rows[sid] = {name: fraction(row[name], item + "/" + name) for name in POSITION_FIELDS - {"floor"}}
    weights = [rows[sid]["weight"] for sid in signal.active]
    r58.require(weights[AXIS] > 0, key + "/axis", "нет положительной внутренней цели", insufficient)
    r58.require(all(weight == 0 for i, weight in enumerate(weights) if i != AXIS), key + "/axis",
                "лишняя ненулевая координата")
    total = sum(weights)
    capital = fraction(raw["capital"], key + "/capital")
    r58.require(capital == 1 - FEE * total, key + "/capital", "не совпал капитал после комиссии")
    r58.require(capital > 0, key + "/capital", "нет положительного капитала", insufficient)
    risky_slack = RISKY * capital - total
    gross_min = min(capital + certificate.dot(row, weights) for row in law.rows)
    r58.require(fraction(raw["risky_slack"], key + "/risky_slack") == risky_slack,
                key + "/risky_slack", "не совпал запас общего лимита")
    r58.require(fraction(raw["gross_min"], key + "/gross_min") == gross_min,
                key + "/gross_min", "не совпал сценарный минимум")
    r58.require(risky_slack > 0 and gross_min >= MIN_GROSS, key + "/feasibility",
                "нет запаса общего лимита или нарушен сценарный пол", insufficient)
    quantities = {}
    for i, sid in enumerate(signal.active):
        item, row = key + "/positions/" + sid, rows[sid]
        weight = weights[i]
        cap_slack = CAP * capital - weight
        residual = law.mean[i] - FEE - GAMMA * certificate.dot(law.covariance[i], weights)
        multiplier = row["zero_multiplier"]
        r58.require(row["cap_slack"] == cap_slack and row["residual"] == residual and multiplier == -residual,
                    item, "не совпали запас, производная или множитель")
        r58.require(cap_slack > 0 and multiplier >= 0 and weight * multiplier == 0,
                    item, "не выполнены внутренняя грань, знаки или стационарность", insufficient)
        lot = lot_at(signal, sid, weight)
        count = integer(positions[sid]["floor"], item + "/floor")
        r58.require(row["lot"] == lot and count <= lot < count + 1,
                    item, "точное количество расходится с целой ячейкой")
        quantities[sid] = count
    return quantities


def first_targets(signal: Signal, cells: dict) -> dict:
    targets = {}
    for sid in signal.active:
        values = {cells[case][sid] for case in CASES}
        r58.require(len(values) == 1, signal.key + "/targets/" + sid,
                    "четыре представления дают разные целые", "UNKNOWN")
        targets[sid] = dict(shares=values.pop(), rule="CELL")
    return targets


def process(request) -> dict:
    try:
        signal = check_request(request)
        if not signal.first:
            return previous.process(request)
        laws = first_laws(signal, request)
        proof, cells = {}, {}
        for case in CASES:
            law = laws[case.split("/")[0]]
            proof[case] = issue_first(signal, law)
            cells[case] = check_first(signal, law, proof[case], f"{signal.key}/{case}", insufficient="UNKNOWN")
        return dict(status="OK", request_sha256=kit.digest(request), targets=first_targets(signal, cells), proof=proof)
    except r58.Refusal as error:
        return dict(status=error.status, issues=[error.issue])
    except (ValueError, TypeError, KeyError, ArithmeticError, struct.error) as error:
        return dict(status="STOP", issues=[dict(key="request", reason=str(error) or type(error).__name__)])


def verify(request, answer) -> dict:
    try:
        signal = check_request(request)
        if not signal.first:
            return previous.verify(request, answer)
        r58.require(answer is not None, signal.key, "нет свидетельства решения", "UNKNOWN")
        answer = r58.object_value(answer, signal.key + "/answer")
        r58.require(answer.get("status") == "OK", signal.key, "нет успешного свидетельства", "UNKNOWN")
        fields(answer, ANSWER_FIELDS, signal.key + "/answer")
        r58.require(answer["request_sha256"] == kit.digest(request), signal.key + "/request_sha256",
                    "свидетельство другого запроса")
        proof = fields(answer["proof"], set(CASES), signal.key + "/proof")
        laws = first_laws(signal, request)
        cells = {case: check_first(signal, laws[case.split("/")[0]], proof[case], f"{signal.key}/{case}") for case in CASES}
        expected = first_targets(signal, cells)
        targets = fields(answer["targets"], set(expected), signal.key + "/targets")
        for sid, target in targets.items():
            item = signal.key + "/targets/" + sid
            fields(target, {"shares", "rule"}, item)
            integer(target["shares"], item + "/shares")
            r58.require(target == expected[sid], item, "цель расходится с проверенными ячейками")
        return {"status": "OK"}
    except r58.Refusal as error:
        return dict(status=error.status, issues=[error.issue])
    except (ValueError, TypeError, KeyError, ArithmeticError, struct.error) as error:
        return dict(status="STOP", issues=[dict(key="answer", reason=str(error) or type(error).__name__)])

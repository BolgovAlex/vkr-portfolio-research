"""Проверка точного свидетельства и итоговой таблицы R22"""

import csv
from fractions import Fraction
from io import StringIO

from . import account as r21
from .certificate import check, dot, face_system
from .proof import TARGETS, Refusal, given_face, require


def compare_proof(actual, exact, key):
    if isinstance(exact, Fraction):
        exact = str(exact)
    require(type(actual) is type(exact), key, "тип поля свидетельства не совпадает с точным расчетом")
    if isinstance(exact, dict):
        for field, value in exact.items():
            require(field in actual, (*key, field), "нет поля свидетельства", "UNKNOWN")
            compare_proof(actual[field], value, (*key, field))
        require(actual.keys() == exact.keys(), key, "лишнее поле свидетельства")
    else:
        require(actual == exact, key, "значение свидетельства не совпадает с точным расчетом")


def proof_fraction(row, field, key):
    require(field in row, (*key, field), "нет поля свидетельства", "UNKNOWN")
    require(isinstance(row[field], str), (*key, field), "ожидается точная дробь строкой")
    return r21.number(row[field], key, field)


def check_case(case, record):
    require(isinstance(record, dict), case.key, "неверный формат свидетельства")
    require("matrix_sha256" in record, case.key, "нет хеша матрицы", "UNKNOWN")
    require(record["matrix_sha256"] == case.matrix_sha256, case.key, "изменилась матрица сценариев")
    saved = record.get("proof")
    require(saved is not None, case.key, "нет точного свидетельства", "UNKNOWN")
    require(isinstance(saved, dict), case.key, "неверный формат точного свидетельства")
    status = saved.get("status")
    require(status == "CERTIFIED", case.key, "нет принятого точного свидетельства",
            "UNKNOWN" if status in (None, "UNKNOWN") else "STOP")
    face = given_face(case, record.get("labels"), record.get("risky_active"))
    positions = saved.get("positions")
    require(positions is not None, case.key, "нет весов и множителей по выпускам", "UNKNOWN")
    if not isinstance(positions, dict):
        raise Refusal("STOP", case.key, "неверный формат весов и множителей")
    weights, beta = {}, {}
    active = set(case.names)
    for sid in case.current:
        key = (*case.key, sid)
        require(sid in positions, key, "нет свидетельства по выпуску", "UNKNOWN")
        require(isinstance(positions[sid], dict), key, "неверный формат свидетельства по выпуску")
        weights[sid] = proof_fraction(positions[sid], "weight", key)
        if sid in active:
            beta[sid] = proof_fraction(positions[sid], "name_multiplier", key)
    require(positions.keys() == case.current.keys(), case.key, "лишний выпуск в свидетельстве")
    lam = proof_fraction(saved, "risk_multiplier", case.key)
    require(len(case.pivots) == 16 and min(case.pivots) > 0, case.key,
            "нет положительной ковариации", "UNKNOWN")
    exact = check(case.names, case.current, face, case.law, weights, lam, beta)
    if exact["status"] != "CERTIFIED":
        issue = exact["errors"][0]
        key = (*case.key, issue["security_id"]) if issue.get("security_id") else case.key
        raise Refusal("STOP", key, f"заявленная грань не прошла {issue['check']}")
    matrix, rhs, moving, capped, _ = face_system(case.names, case.current, face, case.law[1], case.law[2])
    coords = [weights[case.names[i]] for i in moving]
    if face.risky_active:
        coords.append(lam)
    coords.extend(beta[case.names[i]] for i in capped)
    require(all(dot(row, coords) == value for row, value in zip(matrix, rhs, strict=True)), case.key,
            "ненулевая невязка исходной системы грани")
    exact.update(system_dimension=len(matrix), positive_covariance_pivots=len(case.pivots),
                 minimum_covariance_pivot=min(case.pivots))
    compare_proof(saved, exact, case.key)
    return exact


def check_targets(raw, account, rows):
    expected = {tuple(row[:3]): tuple(row[3:]) for row in rows}
    seen = set()
    try:
        reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
        require(tuple(reader.fieldnames or []) == TARGETS, account.key, "неверный заголовок targets.csv")
        for row in reader:
            require(None not in row and None not in row.values(), account.key, "неполная строка цели")
            key = tuple(row[name] for name in TARGETS[:3])
            require(key in expected, key, "лишний ключ цели")
            require(key not in seen, key, "повтор ключа цели")
            seen.add(key)
            status = row["rule_status"]
            require(status != "UNKNOWN", key, "нет доказанного целого", "UNKNOWN")
            quantity = r21.number(row["target_shares"], key, "target_shares")
            require(quantity.denominator == 1 and (status, quantity) == expected[key],
                    key, "статус или целое количество не совпадает с доказательством")
    except (UnicodeError, csv.Error):
        raise Refusal("STOP", account.key, "неверный CSV целей") from None
    for key in expected:
        require(key in seen, key, "нет строки цели", "UNKNOWN")

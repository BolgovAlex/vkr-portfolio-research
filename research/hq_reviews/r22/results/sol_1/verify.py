"""Сверить точные свидетельства и цели без нового поиска"""

import argparse
from fractions import Fraction
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from proof import CASES, TARGETS, Refusal, exact_face, load_problem, r21, require, target_rows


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
    exact = exact_face(case, record.get("labels"), record.get("risky_active"))
    if exact["status"] != "CERTIFIED":
        issue = exact["errors"][0]
        key = (*case.key, issue["security_id"]) if issue.get("security_id") else case.key
        raise Refusal("STOP", key, f"заявленная грань не прошла {issue['check']}")
    compare_proof(saved, exact, case.key)
    return exact


def check_targets(path, account, rows):
    require(path.is_file(), account.key, "нет принятого targets.csv", "UNKNOWN")
    expected = {tuple(row[:3]): tuple(row[3:]) for row in rows}
    seen = set()
    for row in r21.table(path, TARGETS):
        key = tuple(row[name] for name in TARGETS[:3])
        require(key in expected, key, "лишний ключ цели")
        require(key not in seen, key, "повтор ключа цели")
        seen.add(key)
        status = row["rule_status"]
        require(status != "UNKNOWN", key, "нет доказанного целого", "UNKNOWN")
        quantity = r21.number(row["target_shares"], key, "target_shares")
        require(quantity.denominator == 1 and (status, quantity) == expected[key],
                key, "статус или целое количество не совпадает с доказательством")
    for key in expected:
        require(key in seen, key, "нет строки цели", "UNKNOWN")


def verify(source, result):
    account, cases = load_problem(source)
    report = r21.json_document(result / "certificates.json", account.key, "UNKNOWN")
    require(isinstance(report, dict), account.key, "неверный формат certificates.json")
    require((report.get("model"), report.get("signal")) == account.key,
            account.key, "свидетельство другой книги или даты")
    status = report.get("status")
    require(status == "PASS", account.key, "пакет свидетельств не принят",
            "UNKNOWN" if status in (None, "UNKNOWN") else "STOP")
    require("issues" in report, account.key, "нет списка диагностик пакета", "UNKNOWN")
    require(report["issues"] == [], account.key, "статус PASS противоречит диагностике пакета")
    records = report.get("cases")
    require(records is not None, account.key, "нет свидетельств по представлениям", "UNKNOWN")
    require(isinstance(records, dict), account.key, "неверный формат представлений")
    exact = {}
    for name in CASES:
        case = cases[name]
        require(name in records, case.key, "нет свидетельства представления", "UNKNOWN")
        exact[name] = check_case(case, records[name])
    require(records.keys() == cases.keys(), account.key, "лишнее представление")
    rows, issues = target_rows(account, exact)
    if issues:
        issue = issues[0]
        raise Refusal("UNKNOWN", issue["key"], issue["reason"])
    check_targets(result / "targets.csv", account, rows)
    return account, len(rows)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("result", type=Path)
    args = parser.parse_args()
    try:
        account, count = verify(args.input, args.result)
    except Refusal as err:
        print(err, file=sys.stderr)
        return 1
    print(f"PASS M {account.signal} {count} keys {len(CASES)} exact certificates, searches 0")
    return 0


if __name__ == "__main__":
    sys.exit(main())

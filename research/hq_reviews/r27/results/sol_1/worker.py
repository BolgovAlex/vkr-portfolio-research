"""Граница точной проверки и будущего поиска в изолированном каталоге"""

import csv
from hashlib import sha256
import json
import os
from pathlib import Path
import sys


WORK = Path(__file__).resolve().parent
R22 = WORK / "research/hq_reviews/r22/results/sol_1"
ASTRA = WORK / "research/hq_reviews/r26/results/astra"
INPUT = WORK / "input"
SHORT = ("2019-12-31", "2020-01-31")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
LEGACY_MARKS = tuple(field for field in MARKS if field != "next_session")


def check(condition, reason):
    if not condition:
        raise ValueError(reason)


def sha(raw):
    return sha256(raw).hexdigest()


def seal_for(expected):
    raw = (WORK / "seal.json").read_bytes()
    check(sha(raw) == expected, "опись изолированного пакета изменена")
    seal = json.loads(raw)
    for path, digest in seal["files"].items():
        file = WORK / path
        check(file.is_file() and not file.is_symlink() and sha(file.read_bytes()) == digest,
              f"изменен файл изолированного пакета {path}")
    return seal


def check_marks(lock):
    with (INPUT / "marks.csv").open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file, strict=True)
        header = tuple(reader.fieldnames or ())
        legacy = lock["signal"] in SHORT and header == LEGACY_MARKS
        check(legacy or header == MARKS, "формат сигнальных отметок")
        for row in reader:
            check(None not in row and None not in row.values(), "неполная строка отметки")
            check(row["signal"] == lock["signal"], f"{row['security_id']}: дата отметки")
            if not legacy:
                check(row["next_session"] == lock["execution"], f"{row['security_id']}: следующая сессия")


def admit(lock):
    sys.path[:0] = [str(R22), str(ASTRA)]
    from consumer import validate
    from proof import CASES, load_problem

    check(lock["model"] == "M", "пакет другой книги")
    validate(lock)
    check_marks(lock)
    account, cases = load_problem(INPUT)
    check(account.key == ("M", lock["signal"]) and list(account.active) == lock["ids"], "дата или порядок выпуска")
    check(account.signal != SHORT[0] or account.nav == 100000 and not any(account.held.values()), "начальный счет M")
    check(tuple(cases) == CASES and len(cases) == 4, "четыре представления R22")
    matrices = {mode: record["matrix_sha256"] for mode, record in lock["matrices"].items()}
    for name, case in cases.items():
        mode = name.split("/")[0]
        check(case.matrix_sha256 == matrices[mode], f"{name}: хеш построенной матрицы")
    reply = dict(status="PASS", model="M", signal=account.signal, execution=lock["execution"],
                 positions=len(account.held), cases=list(cases), matrices=matrices)
    return account, cases, reply


def verify_faces(account, cases):
    from proof import Refusal, require, target_rows
    from verify import check_case

    document = json.loads((WORK / "certificates.json").read_bytes())
    key = account.key
    require(isinstance(document, dict) and (document.get("model"), document.get("signal")) == key,
            key, "свидетельство другой книги или даты")
    status = document.get("status")
    require(status == "PASS", key, "пакет свидетельств не принят",
            "UNKNOWN" if status in (None, "UNKNOWN") else "STOP")
    require("issues" in document, key, "нет списка диагностик пакета", "UNKNOWN")
    require(document["issues"] == [], key, "статус PASS противоречит диагностике пакета")
    records = document.get("cases")
    require(records is not None, key, "нет свидетельств по представлениям", "UNKNOWN")
    require(isinstance(records, dict) and records.keys() <= cases.keys(),
            key, "неверный формат или лишнее представление")
    exact = {}
    for name, case in cases.items():
        require(name in records, case.key, "нет свидетельства представления", "UNKNOWN")
        exact[name] = check_case(case, records[name])
    rows, issues = target_rows(account, exact)
    if issues:
        first = issues[0]
        raise Refusal("UNKNOWN", first["key"], first["reason"])
    return rows


def launch():
    cmd = (sys.executable, "-I", "-B", str(R22 / "run.py"), str(INPUT), str(WORK / "result"))
    os.execv(sys.executable, cmd)


def main():
    os.chdir(WORK)
    key = ()
    try:
        operation, expected = sys.argv[1:]
        check(operation in ("check", "verify", "search"), "неизвестный режим")
        seal = seal_for(expected)
        lock = seal["packet"]
        key = lock["model"], lock["signal"]
        account, cases, receipt = admit(lock)
        if operation == "verify":
            receipt["targets"] = verify_faces(account, cases)
            receipt["certificates"] = len(cases)
        if operation == "search":
            check(seal["search"] is True, "каталог не содержит вход поиска")
            launch()
        print(json.dumps(receipt, ensure_ascii=False))
        return 0
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error, OSError) as err:
        issue = getattr(err, "issue", None)
        if issue is None:
            reason = err.strerror if isinstance(err, OSError) else str(err)
            issue = dict(status="STOP", key=key, reason=reason)
        print(json.dumps(issue, ensure_ascii=False))
        return 3 if issue["status"] == "UNKNOWN" else 2


if __name__ == "__main__":
    sys.exit(main())

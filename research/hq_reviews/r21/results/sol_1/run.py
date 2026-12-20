"""Проверка одной заданной грани Марковица на состоянии одного сигнала"""

import argparse
import csv
from dataclasses import dataclass
from datetime import datetime, timezone
from fractions import Fraction as F
from hashlib import sha256
import json
from math import floor
from pathlib import Path
import struct
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[3] / "mop_dynamic_policy" / "markowitz_kkt_n3"))
from certificate import Face, SIGNS, certify, covariance_pivots, moments
from scenarios import build


STATE = ("model", "signal", "nav_usd", "settled_usd", "unsettled_usd", "rights_usd")
HOLDINGS = ("model", "signal", "security_id", "held_shares", "mark_usd")
MARKS = ("signal", "security_id", "active", "signal_at_utc", "mark_usd")
TARGETS = ("model", "signal", "security_id", "rule_status", "target_shares")
INTERPOLATIONS = ("separate", "once")
REPRESENTATIONS = ("exact", "binary64")
CASES = tuple(f"{a}/{b}" for a in INTERPOLATIONS for b in REPRESENTATIONS)
EXIT = "fixed_zero_outside_universe"
LABELS = {*SIGNS, "hold", "zero"}


class Refusal(ValueError):
    def __init__(self, status, key, reason):
        self.issue = {"status": status, "key": key, "reason": reason}
        super().__init__(f"{status} {key}: {reason}")


@dataclass(frozen=True)
class Account:
    signal: str
    nav: F
    active: tuple
    held: dict
    marks: dict

    @property
    def key(self):
        return "M", self.signal


def require(ok, key, reason, status="STOP"):
    if not ok:
        raise Refusal(status, key, reason)


def table(path, fields, optional=()):
    rows = []
    try:
        with path.open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            header = reader.fieldnames or []
            require(len(header) == len(set(header)) and set(fields) <= set(header) <= set(fields + optional),
                    (path.name,), "неверный заголовок")
            for row in reader:
                context = tuple(row.get(k, "") for k in ("model", "signal", "security_id") if k in header)
                require(None not in row and None not in row.values(), context or (path.name,),
                        f"{path.name}, строка {reader.line_num}: число полей")
                rows.append(row)
    except (OSError, UnicodeError, csv.Error) as err:
        raise Refusal("STOP", (path.name,), str(err)) from None
    return rows


def json_document(path, key, missing_status="STOP"):
    def unique_fields(pairs):
        result = dict(pairs)
        require(len(result) == len(pairs), key, f"{path.name}: повтор поля JSON")
        return result

    try:
        return json.loads(path.read_bytes(), object_pairs_hook=unique_fields)
    except FileNotFoundError:
        raise Refusal(missing_status, key, f"отсутствует {path.name}") from None
    except (OSError, UnicodeError, json.JSONDecodeError) as err:
        raise Refusal("STOP", key, f"{path.name}: {err}") from None


def number(value, key, field):
    try:
        return F(value)
    except (ValueError, ZeroDivisionError, TypeError):
        raise Refusal("STOP", key, f"{field} требует точное число") from None


def issue_id(row, seen, key, name):
    sid = row["security_id"]
    require(sid and sid == sid.strip(), (*key, sid), f"{name}: неверный выпуск")
    require(sid not in seen, (*key, sid), f"{name}: повтор ключа")
    return sid


def load_account(source):
    states = table(source / "state.csv", STATE)
    require(len(states) == 1, ("state.csv",), "нужно одно состояние")
    state = states[0]
    signal = state["signal"]
    key = "M", signal
    require(state["model"] == "M", (state["model"], signal), "ожидается книга M")
    try:
        timestamp = datetime.fromisoformat(signal + "T23:00:00+00:00")
    except ValueError:
        raise Refusal("STOP", key, "нужна дата сигнала ISO") from None
    require(timestamp.date().isoformat() == signal, key, "нужна дата сигнала ISO")
    nav = number(state["nav_usd"], key, "nav_usd")
    amounts = [number(state[field], key, field) for field in STATE[3:]]
    require(nav > 0 and min(amounts) >= 0, key, "нужны положительный NAV и неотрицательные остатки")

    all_marks, active = {}, []
    for row in table(source / "marks.csv", MARKS, ("next_session",)):
        sid = issue_id(row, all_marks, key, "marks.csv")
        k = *key, sid
        try:
            stamp = datetime.fromisoformat(row["signal_at_utc"].replace("Z", "+00:00"))
        except ValueError:
            raise Refusal("STOP", k, "неверное время сигнальной отметки") from None
        require(row["signal"] == signal and stamp == timestamp and stamp.utcoffset() == timezone.utc.utcoffset(None),
                k, "отметка должна принадлежать времени этого сигнала UTC")
        mark = number(row["mark_usd"], k, "mark_usd")
        require(mark > 0 and row["active"] in ("0", "1"), k, "неверная отметка или active")
        all_marks[sid] = mark
        if row["active"] == "1":
            active.append(sid)
    active_ids = set(active)
    require(len(active_ids) == 16, key, "ожидаются 16 активных выпусков")

    held, marks = {}, {}
    for row in table(source / "holdings.csv", HOLDINGS):
        sid = issue_id(row, held, key, "holdings.csv")
        k = *key, sid
        require((row["model"], row["signal"]) == key, k, "позиция другой книги или даты")
        quantity = number(row["held_shares"], k, "held_shares")
        mark = number(row["mark_usd"], k, "mark_usd")
        require(quantity.denominator == 1 and quantity >= 0, k, "позиция должна быть целой неотрицательной")
        require(sid in all_marks and mark == all_marks[sid], k, "нет согласованной сигнальной отметки")
        require(sid in active_ids or quantity > 0, k, "неактивный выпуск должен быть положительным выходом")
        held[sid] = quantity.numerator
        marks[sid] = mark
    for sid in active:
        require(sid in held, (*key, sid), "пропущена активная позиция")
    calculated = sum(amounts) + sum(held[sid] * marks[sid] for sid in held)
    require(nav == calculated, key, f"NAV {nav} не совпадает с учетом {calculated}")
    return Account(signal, nav, tuple(active), held, marks)


def load_face(path, account):
    key = account.key
    document = json_document(path, key, "UNKNOWN")
    require(isinstance(document, dict) and set(document) == {"model", "signal", "risky_active", "positions"},
            key, "faces.json должен содержать только метки грани и ключ")
    require((document["model"], document["signal"]) == key, key, "грань другой книги или даты")
    require(type(document["risky_active"]) is bool and isinstance(document["positions"], dict), key, "неверная грань")
    positions = document["positions"]
    missing = sorted(set(CASES) - positions.keys())
    require(not missing, key, f"нет меток представления {missing}", "UNKNOWN")
    require(positions.keys() == set(CASES), key, "лишнее представление")
    active = set(account.active)
    for case in CASES:
        labels = positions[case]
        require(isinstance(labels, dict), key, f"неверные метки {case}")
        extra = sorted(labels.keys() - account.held.keys())
        require(not extra, (*key, extra[0]) if extra else key, f"метка без позиции {case}")
        absent = sorted(account.held.keys() - labels.keys())
        require(not absent, (*key, absent[0]) if absent else key, f"нет метки {case}", "UNKNOWN")
        for sid, label in labels.items():
            require(isinstance(label, str) and (label in LABELS if sid in active else label == EXIT),
                    (*key, sid), f"неверное ограничение или направление {case}")
            require(label == positions[CASES[0]][sid], (*key, sid), f"разные метки грани {case}")
    # Поле капитала в Face относится к выделению архивного кандидата; certify вычисляет капитал сам
    labels = {sid: positions[CASES[0]][sid] for sid in account.active}
    return Face(labels, document["risky_active"], None, {})


def exact_current(account):
    return {sid: shares * account.marks[sid] / account.nav for sid, shares in account.held.items()}


def matrix_hash(matrix):
    binary = b"".join(struct.pack(f"<{len(row)}d", *row) for row in matrix)
    return sha256(binary).hexdigest()


def solve_faces(names, matrices, account, face):
    current = exact_current(account)
    weights = {"exact": current, "binary64": {sid: F(float(u)) for sid, u in current.items()}}
    proofs, checks = {}, {}
    for interpolation in INTERPOLATIONS:
        matrix = matrices[interpolation]
        cases = [f"{interpolation}/{rep}" for rep in REPRESENTATIONS]
        matrix_sha = matrix_hash(matrix)
        try:
            law = moments(matrix, names)
            pivots = covariance_pivots(law[2])
        except (ValueError, ArithmeticError) as err:
            for case in cases:
                checks[case] = {"status": "UNKNOWN", "matrix_sha256": matrix_sha,
                                "errors": [{"check": "scenario_moments", "reason": str(err)}]}
            continue
        for case, representation in zip(cases, REPRESENTATIONS, strict=True):
            proof = certify(names, weights[representation], face, law, pivots)
            proofs[case] = proof
            checks[case] = {"matrix_sha256": matrix_sha, **{k: v for k, v in proof.items() if k != "positions"}}
    return proofs, checks


def certified_target(details, account, sid):
    held, mark, nav = account.held[sid], account.marks[sid], account.nav
    quantities = {case: floor(proof["weight"] * nav / mark) for case, proof in details.items()}
    u = held * mark / nav
    strict = all(proof["classification"] == "hold_interior" and proof["hold_slack"] > 0
                 for proof in details.values())
    if held > 0 and strict and all(details[case]["weight"] == u for case in ("separate/exact", "once/exact")):
        return "HOLD", held, quantities
    if len(set(quantities.values())) == 1:
        return "CELL", quantities[CASES[0]], quantities
    return "UNKNOWN", None, quantities


def evaluate(source):
    account = load_account(source)
    face = load_face(source / "faces.json", account)
    doc = json_document(source / "forecast.json", account.key)
    try:
        names, matrices = build(doc, account.signal, account.active)
    except (TypeError, ValueError, KeyError) as err:
        raise Refusal("STOP", account.key, f"forecast.json: {err}") from None
    proofs, cases = solve_faces(names, matrices, account, face)
    diagnostic = {
        "status": "PASS", "model": "M", "signal": account.signal, "nav_usd": account.nav,
        "risky_active": face.risky_active, "holdings": len(account.held), "covariance_size": len(names), "cases": cases,
    }
    bad_cases = [case for case in CASES if cases[case]["status"] != "CERTIFIED"]
    if bad_cases:
        diagnostic.update(status="UNKNOWN", issues=[
            {"key": (*account.key, err.get("security_id")) if err.get("security_id") else account.key,
             "case": case, **err} for case in bad_cases for err in cases[case]["errors"]
        ])
        return None, diagnostic

    rows, coordinates, issues = [], {}, []
    for sid in sorted(account.held):
        details = {case: proofs[case]["positions"][sid] for case in CASES}
        status, quantity, quantities = certified_target(details, account, sid)
        rows.append((*account.key, sid, status, quantity))
        coordinates[sid] = {
            "held_shares": account.held[sid], "mechanical_lots": quantities,
            "face_label": details[CASES[0]]["face_label"],
            "rule_status": status, "target_shares": quantity,
            "hold_slack": {case: detail["hold_slack"] for case, detail in details.items() if "hold_slack" in detail
                           and detail["hold_slack"] is not None},
        }
        if status == "UNKNOWN":
            issues.append({"key": (*account.key, sid), "reason": "нет общего целого и строгого удержания"})
    diagnostic.update(coordinates=coordinates, issues=issues, status="UNKNOWN" if issues else "PASS")
    return rows, diagnostic


def write_result(directory, rows, diagnostic):
    directory.mkdir()
    (directory / "diagnostics.json").write_text(
        json.dumps(diagnostic, indent=2, sort_keys=True, default=str, ensure_ascii=False) + "\n", encoding="utf-8",
    )
    if rows is not None:
        temporary = directory / "targets.csv.tmp"
        with temporary.open("x", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream, lineterminator="\n")
            writer.writerow(TARGETS)
            writer.writerows(rows)
        temporary.rename(directory / "targets.csv")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("input", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    try:
        rows, diagnostic = evaluate(args.input)
    except Refusal as err:
        rows, diagnostic = None, {"status": err.issue["status"], "issues": [err.issue]}
    try:
        write_result(args.output, rows, diagnostic)
    except OSError as err:
        print(f"STOP {args.output}: {err}", file=sys.stderr)
        return 1
    status = diagnostic["status"]
    if status != "PASS":
        first = diagnostic["issues"][0]
        print(f"{status} {first['key']}: {first.get('reason') or first.get('check')}", file=sys.stderr)
        return 1
    print(f"PASS M {diagnostic['signal']} {len(rows)} keys {len(diagnostic['cases'])} certificates")
    return 0


if __name__ == "__main__":
    sys.exit(main())

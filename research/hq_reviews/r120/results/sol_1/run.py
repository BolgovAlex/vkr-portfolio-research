"""Локальное применение конверсий R120 к одной исходной акции"""

import argparse
import csv
import json
import sys
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


BASE = Path("research/hq_reviews/r120")
REVISION = "9a3d163790ccc64867dcaa8fc1494f3c75e6b302"
MANIFEST_SHA = "207f767e6f8ec504ab837f04e9cad40c17fab03b8742332cdf275063a7cdc3c4"
CONVERSIONS = ("event_id", "issue", "effective", "gap", "cash", "successor", "ratio", "special", "record")
BOUNDS = ("event_id", "issue", "gap_start", "effective", "economic_from", "inactive_from", "gap_start_state",
          "exchange_suspension_date_in_cutoffs", "confirmed_last_trade")


def verify_inputs(root):
    manifest = (root / BASE / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError("STOP: опись Sol 1 расходится с закрепленной ревизией")
    hashes = {}
    for line in manifest.decode("utf-8").splitlines():
        expected, relative = line.split(maxsplit=1)
        if sha256((root / relative).read_bytes()).hexdigest() != expected:
            raise ValueError(f"STOP: контрольная сумма не совпадает для {relative}")
        hashes[relative] = expected
    return hashes


def _read(path, header):
    rows = {}
    with path.open(encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != header:
            raise ValueError(f"STOP: заголовок {path.name} расходится с контрактом")
        for row in reader:
            if None in row or None in row.values() or row["event_id"] in rows:
                raise ValueError(f"STOP: недопустимая строка или повтор {path.name} {reader.line_num}")
            rows[row["event_id"]] = row
    if len(rows) != 10:
        raise ValueError(f"STOP: ожидаются десять конверсий в {path.name}")
    return rows


def _case(term, bounds, facts):
    from api import apply_conversion

    issue, event_id = term["issue"], term["event_id"]
    record_quantity = 1 if facts["record"] is not None else None
    account = dict(positions={issue: 1}, available={}, free_cash=Fraction(0))
    dates = [("GAP", term["gap"])]
    if facts["economic_from"] is not None:
        dates.append(("FIRST_PROVEN_OPEN", facts["economic_from"].isoformat()))
    for phase, day in dates:
        old_before = account["positions"].get(issue, 0)
        account, effect = apply_conversion(account, term, bounds, day, record_quantity, [])
        again, _ = apply_conversion(account, term, bounds, day, record_quantity, [])
        if again != account:
            raise ValueError(f"STOP: повторная проводка меняет счет {event_id}")
        old_after = account["positions"].get(issue, 0)
        yield dict(
            event_id=event_id, issue=issue, phase=phase, day=day, effective=facts["effective"],
            gap=facts["gap"], economic_from=facts["economic_from"], inactive_from=facts["inactive_from"],
            confirmed_last_trade=facts["last_trade_date"], exchange_suspension=bounds["exchange_suspension_date_in_cutoffs"],
            source_quantity=1, record_date=facts["record"], record_quantity=record_quantity,
            successor=facts["successor"], **effect, held_before=old_before, held_after=old_after,
            removed_now=old_before - old_after, posted_on=account["conversions"][event_id]["posted_on"],
        )


def _obstacles(term, facts, gap, last):
    event_id, issue = term["event_id"], term["issue"]
    evidence = []
    if gap["state"] == "PENDING":
        evidence.append(("economic_open_at_gap", gap["day"],
                         "Подтверждение закрытия сделки с временем вступления обмена в силу для сравнения с открытием GAP"))
    if facts["inactive_from"] is None:
        evidence.append(("inactive_from", gap["day"],
                         "Уведомление площадки о первом открытии без обычных торгов старым выпуском"))
    if facts["cash"] is None:
        evidence.append(("cash", last["day"],
                         "Условие денежной части цены обмена на старую акцию отдельно от специальной выплаты"))
    if last["cash_claim"] is None or last["cash_claim"] > 0:
        evidence.append(("cash_credit", last["day"],
                         "Датированная запись брокера или депозитария о зачислении денежной части по событию"))
    if last["whole_claim"] is None or last["whole_claim"] > 0:
        evidence.append(("whole_delivery", last["day"],
                         "Датированная поставка целых акций с идентификатором выпуска и количеством по событию"))
    if last["fraction_claim"] is None or last["fraction_claim"] > 0:
        evidence.append(("fraction_disposition", last["day"],
                         "Условия погашения дробного права и датированная запись его фактического погашения"))
    if facts["record"] is not None:
        evidence.append(("special_credit", facts["record"],
                         "Остаток на закрытии даты фиксации и датированная запись зачисления специальной выплаты"))
    return [
        dict(event_id=event_id, issue=issue, field=field, related_date=day, status="UNKNOWN", evidence_needed=document)
        for field, day, document in evidence
    ]


def calculate(root):
    from api import resolve_terms

    hashes = verify_inputs(root)
    shared = root / BASE / "shared"
    terms = _read(shared / "conversions.csv", CONVERSIONS)
    bounds = _read(shared / "bounds.csv", BOUNDS)
    if terms.keys() != bounds.keys():
        raise ValueError("STOP: ключи конверсий и границ расходятся")
    applications, obstacles = [], []
    expected_gap_state = {
        "REPLACED_AT_GAP_START": "REPLACED",
        "CONVERSION_CUTOFF_UNRESOLVED_AT_GAP": "PENDING",
    }
    for event_id, term in terms.items():
        boundary = bounds[event_id]
        facts = resolve_terms(term, boundary, [])
        results = list(_case(term, boundary, facts))
        gap = results[0]
        if gap["state"] != expected_gap_state.get(boundary["gap_start_state"]):
            raise ValueError(f"STOP: исходное состояние GAP расходится для {event_id}")
        applications.extend(results)
        obstacles.extend(_obstacles(term, facts, gap, results[-1]))
    receipt = dict(
        status="OK", role="sol_1", revision=REVISION, manifest_sha256=MANIFEST_SHA, input_sha256=hashes,
        events=len(terms), cases=applications,
        limits={
            "market_run": "STOP", "execution_before_delivery": "STOP",
            "actual_holder_quantity": "UNKNOWN", "delivery_or_cash_credit": "UNKNOWN",
            "historical_availability_of_base_terms": "UNKNOWN", "nav_change": "UNKNOWN",
        },
        assumptions={
            "source_quantity": 1, "record_quantity_for_cmx": 1,
            "account": "Раздельная условная проверка каждого исторического события",
            "patches": "Исходная проекция без новых свидетельств",
        },
    )
    return (applications, obstacles), receipt


def _encode(value):
    if value is None:
        return "UNKNOWN"
    if isinstance(value, Fraction):
        return str(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, list):
        return [_encode(item) for item in value]
    if isinstance(value, dict):
        return {key: _encode(item) for key, item in value.items()}
    return value


def write_result(root, output):
    from report import section

    tables, receipt = calculate(root)
    manuscript = section(*tables)
    output.mkdir(parents=True, exist_ok=True)
    for name, rows in zip(("applications.csv", "obstacles.csv"), tables, strict=True):
        with (output / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(map(_encode, rows))
    (output / "summary.json").write_text(
        json.dumps(_encode(receipt), ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
    )
    (output / "section.md").write_text(manuscript, encoding="utf-8")
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    try:
        write_result(args.root, args.output)
    finally:
        sys.path.pop(0)


if __name__ == "__main__":
    main()

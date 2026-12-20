"""Проверка хешей и хронологии трех сохраненных книг S09-M2."""
import argparse
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
import io
import json
from pathlib import Path
import re
import subprocess
import sys


MODULE = Path(__file__).resolve().parent
HQ = "3a10cbb6ce77641b5bd4973550cb4a222263ed6e"
SNAPSHOT = "727361fafa4d591a7cccd5f6d6c50b38ee9994e1"
ARCHIVE = "research/mop_dynamic_policy/nominal_backtest/result.json"
INDEX = "research/hq_reviews/r19/sources.csv"
M2_INPUTS = "S09_M2/inputs.json"
M2_RESULT = "S09_M2/result.json"
M2_BOUNDARY = "S09_M2/boundary.json"
SOURCE_PATHS = (ARCHIVE, M2_INPUTS, "S09_M2/PROTOCOL.md", M2_RESULT, M2_BOUNDARY,
                "S09_M2/common.py", "S09_M2/prepare.py")
BOOKS = {"H": "historical_standard", "B": "boosted_standard", "M": "markowitz_standard"}
LAYERS = ("signals", "submitted", "fills", "daily")
ORIGIN, CUTOFF, LAST = "2019-12-31", "2020-12-30", "2020-12-31"
MISSING = object()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def digest(data):
    return sha256(data).hexdigest()


def encode(obj):
    return json.dumps(obj, ensure_ascii=False, sort_keys=True, default=str, allow_nan=False).encode("utf-8")


def distinct(pairs):
    result = {}
    for key, value in pairs:
        require(key not in result, f"Дубликат свойства JSON: {key}")
        result[key] = value
    return result


def nonfinite(value):
    raise ValueError(f"Недопустимый литерал JSON: {value}")


def decode(data):
    return json.loads(data, object_pairs_hook=distinct, parse_constant=nonfinite)


def from_git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def verified_input(repo, pin, revision):
    require(pin["revision"] == revision, f"{pin['path']}: ревизия входа")
    spec = f"{revision}:{pin['path']}"
    require(from_git(repo, "rev-parse", spec).strip().decode() == pin["git_blob"], f"{spec}: Git blob")
    data = from_git(repo, "show", spec)
    require(digest(data) == pin["sha256"], f"{spec}: SHA-256")
    return data


def pinned_inputs(repo):
    raw = decode((MODULE / "inputs.json").read_bytes())
    require((raw["assignment_commit"], raw["authorized_data_commit"]) == (HQ, SNAPSHOT), "Ревизии протокола")
    rules = {key: verified_input(repo, pin, HQ) for key, pin in raw["rules"].items()}
    require(raw["rules"]["source_index"]["path"] == INDEX, "Путь к описи штаба")
    index = list(csv.DictReader(io.StringIO(rules["source_index"].decode("utf-8"))))
    authorized = {r["path"]: (r["revision"], r["sha256"]) for r in index if r["chat"] == "Sol 2"}
    pins = raw["work_inputs"]
    require(tuple(r["path"] for r in pins) == SOURCE_PATHS and set(authorized) == set(SOURCE_PATHS),
            "Состав семи входов Sol 2")
    for pin in pins:
        require((pin["revision"], pin["sha256"]) == authorized[pin["path"]], f"{pin['path']}: опись штаба")
    return {p["path"]: verified_input(repo, p, SNAPSHOT) for p in pins}


def first_difference(expected, actual, path=()):
    if type(expected) != type(actual):
        return {"path": path, "expected": expected, "observed": actual}
    if isinstance(expected, dict):
        for key in sorted(expected.keys() | actual.keys()):
            if key not in expected or key not in actual:
                return {"path": (*path, key), "expected": expected.get(key), "observed": actual.get(key),
                        "missing": "expected" if key not in expected else "observed"}
            delta = first_difference(expected[key], actual[key], (*path, key))
            if delta is not None:
                return delta
    elif isinstance(expected, list):
        for i, (left, right) in enumerate(zip(expected, actual)):
            delta = first_difference(left, right, (*path, i))
            if delta is not None:
                return delta
        if len(expected) != len(actual):
            i = min(len(expected), len(actual))
            return {"path": (*path, i), "expected": expected[i] if i < len(expected) else None,
                    "observed": actual[i] if i < len(actual) else None,
                    "missing": "observed" if i < len(expected) else "expected"}
    elif encode(expected) != encode(actual):
        return {"path": path, "expected": expected, "observed": actual}
    return None


def keyed_rows(layer, table, dates):
    if layer == "signals":
        require(isinstance(table, dict), "signals должен быть объектом с датами")
        # Ключи дат представляют строки даже при сортировке свойств для SHA-256
        keys = list(table)
        pairs = [(key, table[key]) for key in keys]
    else:
        require(isinstance(table, list), f"{layer} должен быть массивом строк")
        keys, pairs = [], []
        for i, row in enumerate(table):
            if layer == "daily":
                require(isinstance(row, dict) and "date" in row, f"daily[{i}]: отсутствует ключ date")
                stamp = key = row["date"]
            else:
                width = 3 if layer == "submitted" else 5
                require(isinstance(row, list) and len(row) == width, f"{layer}[{i}]: формат строки")
                stamp = row[0]
                if layer == "fills":
                    require(isinstance(row[1], str), f"fills[{i}]: отсутствует CUSIP")
                    key = [stamp, row[1]]
                else:
                    require(isinstance(row[2], list) and all(
                        isinstance(x, list) and len(x) == 3 and isinstance(x[0], str) for x in row[2]
                    ), f"submitted[{i}]: формат заявок")
                    key = [stamp, [x[0] for x in row[2]]]
            keys.append(key)
            pairs.append((stamp, row))
    for i, (stamp, _) in enumerate(pairs):
        require(isinstance(stamp, str) and stamp in dates, f"{layer}[{i}]: дата вне календаря ({stamp})")
    kept = [(stamp, row) for stamp, row in pairs if stamp <= CUTOFF]
    return keys, dict(kept) if layer == "signals" else [row for _, row in kept]


def calendar_for(m2):
    cut_days = m2["calendar"]
    require(len(cut_days) == 253 and cut_days == sorted(set(cut_days)) and
            cut_days[0] == ORIGIN and cut_days[-1] == CUTOFF, "253 ключа календаря S09-M2")
    require(all(date.fromisoformat(x).isoformat() == x for x in cut_days), "Формат календаря S09-M2")
    return cut_days, [*cut_days, LAST]


def references(raw, m2, cut_days, full_days):
    full = decode(raw[ARCHIVE])["branches"]
    full_days_set, cut_days_set = set(full_days), set(cut_days)
    controls = m2["controls"]
    saved = {}
    for book in BOOKS.values():
        reference = full[book]
        for layer in LAYERS:
            original_order, cut = keyed_rows(layer, reference[layer], full_days_set)
            cut_order, _ = keyed_rows(layer, cut, cut_days_set)
            if layer == "daily":
                require(original_order == full_days and cut_order == cut_days, f"{book}: исходные даты оценок")
            elif layer == "signals":
                require(len(cut_order) == 12 and cut_order == sorted(cut_order) and
                        cut_order[0] == ORIGIN and cut_order[-1] == "2020-11-30", f"{book}: даты 12 сигналов")
                signal_dates = cut_order
                execution_days = {cut_days[cut_days.index(day) + 1] for day in signal_dates}
            elif layer == "submitted":
                require([key[0] for key in cut_order] == signal_dates, f"{book}: даты подач")
            else:
                require(all(key[0] in execution_days for key in cut_order), f"{book}: даты исполнений")
            expected = controls[book][layer]
            require(re.fullmatch(r"[a-f0-9]{64}", expected), f"{book}/{layer}: формат эталонного SHA-256")
            saved[book, layer] = (reference[layer], cut, original_order, cut_order, expected)
    return saved


def compare_layer(book, layer, table, reference, scope, dates, source, book_issue):
    original, expected_rows, order_full, order_cut, expected_sha = reference
    actual_rows = observed_sha = delta_order = delta_value = None
    order_status = hash_status = "UNKNOWN"
    reason = ""
    if book_issue:
        order_status, reason = "STOP", book_issue
    elif table is MISSING:
        reason = "Нет таблицы в проверяемом входе"
    else:
        try:
            actual_order, actual_rows = keyed_rows(layer, table, dates)
            wanted = order_full if scope == "archive" else order_cut
            delta_order = first_difference(wanted, actual_order)
            order_status = "STOP" if delta_order else "PASS"
            observed_sha = digest(encode(actual_rows))
            hash_status = "PASS" if observed_sha == expected_sha else "STOP"
            if hash_status == "STOP":
                delta_value = first_difference(expected_rows, actual_rows)
                reason = "SHA-256 среза расходится с эталоном S09-M2"
                if delta_value is None:
                    reason = "Расхождение эталона S09-M2 и закрепленных строк при равенстве таблиц"
            if order_status == "STOP":
                reason = "Порядок или состав ключей расходится" + (f". {reason}" if reason else "")
        except ValueError as exc:
            order_status, reason = "STOP", str(exc)
    status = "STOP" if "STOP" in (order_status, hash_status) else (
        "PASS" if (order_status, hash_status) == ("PASS", "PASS") else "UNKNOWN")
    return {
        "book": book, "branch": BOOKS[book], "layer": layer, "source": source,
        "reference": f"{M2_INPUTS}#/controls/{BOOKS[book]}/{layer}", "source_rows": len(original),
        "input_rows": len(table) if isinstance(table, (dict, list)) else None,
        "checked_rows": len(actual_rows) if actual_rows is not None else None,
        "expected_rows": len(expected_rows), "expected_sha256": expected_sha, "observed_sha256": observed_sha,
        "matched_hashes": None if hash_status == "UNKNOWN" else int(hash_status == "PASS"), "expected_hashes": 1,
        "hash_status": hash_status, "order_status": order_status, "status": status, "reason": reason,
        "order_difference": delta_order, "value_difference": delta_value,
    }


def cells_at(value, path):
    for step in path:
        value = value[step]
    return value


def old_identity(m2, result, boundary, saved, cut_days):
    expected = m2["controls"][BOOKS["M"]]
    record = result["identity"]
    checks, proof = [], {}
    for layer in LAYERS:
        attempted_sha = record["ledger_sha256"][layer]
        require(re.fullmatch(r"[a-f0-9]{64}", attempted_sha), f"{layer}: сохраненный SHA-256 попытки")
        exact = attempted_sha == expected[layer]
        change = boundary["changes"][layer]
        first = record["first_differences"][layer]
        path = first["path"]
        cut = saved[BOOKS["M"], layer][1]
        local_saved = cells_at(cut, path)
        if "expected_sha256" in first:
            require(digest(encode(local_saved)) == first["expected_sha256"], f"{layer}: эталон границы")
            if not path:
                require(first["observed_sha256"] == attempted_sha, f"{layer}: наблюдаемый SHA-256 границы")
            pair = {k: first[k] for k in ("expected_sha256", "observed_sha256")}
        else:
            require(local_saved == first["expected"], f"{layer}: эталонное значение границы")
            pair = {k: first[k] for k in ("expected", "observed")}
        if path:
            stamp = path[0] if layer == "signals" else (
                cut[path[0]]["date"] if layer == "daily" else cut[path[0]][0]
            )
            require(stamp == change["first"], f"{layer}: дата первой записи")
        require(change["first"] in cut_days, f"{layer}: граница вне окна")
        proof[layer] = {"first_date": change["first"], "dates_changed": change["dates_changed"],
                        "saved_json_path": path, **pair}
        checks.append({
            "book": "M", "layer": layer, "source": f"{M2_RESULT}#/identity/ledger_sha256/{layer}",
            "reference": f"{M2_INPUTS}#/controls/{BOOKS['M']}/{layer}",
            "observed_sha256": attempted_sha, "expected_sha256": expected[layer],
            "matched_hashes": int(exact), "expected_hashes": 1, "status": "PASS" if exact else "STOP",
            "reason": "" if exact else "SHA-256 сохраненной попытки не равен архивному",
            "first_date": change["first"], "first_difference": {"path": path, **pair},
        })
    historic_status = result["status"]
    mismatches = [r["layer"] for r in checks if r["status"] == "STOP"]
    require(mismatches == historic_status["identity_mismatches"] == list(LAYERS), "Сохраненная сверка 0 из 4")
    require(historic_status["attempts"] == ["identity"] and historic_status["returned"] == historic_status["solves"] == 12
            and historic_status["status"] == "UNKNOWN" and historic_status["unknown_mass"] == "1"
            and not historic_status["accepted"] and not result["prefixes"] and record["weight"] == "0",
            "Условия остановленной попытки и неизвестная масса")
    require(boundary["through"] == CUTOFF and boundary["orientation"] == "observed minus archived",
            "Горизонт и направление сохраненной разницы")
    booked = saved[BOOKS["M"], "submitted"][1]
    packet = next(row for row in booked if row[0] == proof["submitted"]["first_date"])
    before = saved[BOOKS["M"], "signals"][1][packet[0]]
    orders = {x[0]: x[1] for x in packet[2]}
    require(Decimal(before["nav_usd"]) == Decimal(boundary["common_NAV_USD"]), "Архивный NAV общего сигнала")
    for row in boundary["integer_boundaries"]:
        sid = row["security_id"]
        require(Decimal(before["positions"][sid]) == Decimal(row["prior_units"]) and
                Decimal(orders.get(sid, "0")) == Decimal(row["archived"]["order_shares"]), f"{sid}: архивный лот")
    require(len(boundary["integer_boundaries"]) == 3, "Три граничных лота")
    movements = {k: Decimal(x) for k, x in boundary["first_money_delta"].items()}
    fee_delta = Decimal(boundary["fee_delta_first_day_USD"])
    require(sum(v for k, v in movements.items() if k != "nav_usd") == movements["nav_usd"] == -fee_delta,
            "Денежный мост первой дневной разницы")
    evidence = {
        "source": M2_RESULT, "boundary_source": M2_BOUNDARY, "layers": proof,
        "common_signal_nav_usd": boundary["common_NAV_USD"], "integer_boundaries": boundary["integer_boundaries"],
        "first_money_delta_usd": boundary["first_money_delta"], "fee_delta_first_day_usd": str(fee_delta),
        "delta_orientation": boundary["orientation"], "numerical_cause_status": "UNKNOWN",
        "scope": "Архивная сторона и сохраненная диагностика, без восстановления строк новой книги",
    }
    return checks, evidence


def csv_bytes(rows):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=rows[0].keys(), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({k: encode(x).decode("utf-8") if isinstance(x, (list, tuple, dict)) else x
                         for k, x in row.items()})
    return out.getvalue().encode("utf-8")


def json_bytes(obj):
    return (json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n").encode("utf-8")


def calculate(raw, alternative, scope):
    m2 = decode(raw[M2_INPUTS])
    cut_days, full_days = calendar_for(m2)
    saved = references(raw, m2, cut_days, full_days)
    input_data = raw[ARCHIVE] if alternative is None else alternative
    document = decode(input_data)
    require(isinstance(document, dict) and isinstance(document.get("branches"), dict),
            "Ожидается JSON с объектом branches")
    dates = set(full_days)
    source = ARCHIVE if alternative is None else "JSON по --tables"
    comparisons = []
    for short, name in BOOKS.items():
        book = document["branches"].get(name, {})
        book_issue = "" if isinstance(book, dict) else f"{name}: ожидается объект книги"
        for layer in LAYERS:
            table = MISSING if book_issue else book.get(layer, MISSING)
            comparisons.append(compare_layer(short, layer, table, saved[name, layer], scope, dates, source, book_issue))
    old, boundary = old_identity(m2, decode(raw[M2_RESULT]), decode(raw[M2_BOUNDARY]), saved, cut_days)
    proven = sum(r["status"] == "PASS" for r in comparisons)
    archive_status = ("STOP" if any(r["status"] == "STOP" for r in comparisons) else
                      "PASS" if proven == len(comparisons) else "UNKNOWN")
    report = {
        "archive_status": archive_status, "scope": scope, "input_sha256": digest(input_data),
        "pinned_sources": len(raw), "first_evaluation": ORIGIN, "raw_last_evaluation": LAST,
        "cutoff_inclusive": CUTOFF, "raw_evaluations_per_book": len(full_days), "cut_evaluations_per_book": len(cut_days),
        "cut_transitions_per_book": len(cut_days) - 1, "signals_per_book": 12,
        "archive_hashes": {"matched": sum(r["hash_status"] == "PASS" for r in comparisons), "total": len(comparisons)},
        "archive_order_checks": {"passed": sum(r["order_status"] == "PASS" for r in comparisons), "total": len(comparisons)},
        "archive_checks_passed": proven,
        "old_markowitz_identity": {"status": "STOP", "matched": sum(r["matched_hashes"] for r in old), "total": len(old),
                                  "attempted_decisions": 12, "first_signal_difference": boundary["layers"]["signals"]["first_date"]},
        "new_matched_markowitz_book": "UNKNOWN", "weighted_markowitz_risk": "UNKNOWN",
        "numerical_cause": "UNKNOWN", "new_optimizer_or_trade_calls": 0,
    }
    calendar = [{"ordinal": i + 1, "date": day, "initial": int(day == ORIGIN), "in_m2_slice": int(day <= CUTOFF),
                 "source": f"{M2_INPUTS}#/calendar" if day <= CUTOFF else f"{ARCHIVE}#/branches/*/daily",
                 "status": "PASS", "reason": "" if day <= CUTOFF else "За пределами среза S09-M2"}
                for i, day in enumerate(full_days)]
    artifacts = {
        "archive_checks.csv": csv_bytes(comparisons), "calendar.csv": csv_bytes(calendar),
        "stopped_identity.csv": csv_bytes(old), "first_boundary.json": json_bytes(boundary),
    }
    report["artifacts_sha256"] = {name: digest(data) for name, data in artifacts.items()}
    return {**artifacts, "summary.json": json_bytes(report)}, report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tables", type=Path, help="Свой JSON в структуре исходного архива")
    parser.add_argument("--scope", choices=("archive", "cut"), default="archive")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="Сохранить результат в новый каталог")
    mode.add_argument("--check", action="store_true", help="Побайтно сверить опубликованный повтор")
    args = parser.parse_args()
    if (args.check and args.tables) or (args.scope == "cut" and args.tables is None):
        parser.error("--check относится к выпуску, а --scope cut требует --tables")
    try:
        root = from_git(MODULE, "rev-parse", "--show-toplevel").decode().strip()
        raw = pinned_inputs(root)
        supplied = args.tables.read_bytes() if args.tables else None
        artifacts, summary = calculate(raw, supplied, args.scope)
    except (OSError, ValueError, KeyError, TypeError, subprocess.CalledProcessError) as exc:
        summary = {"archive_status": "STOP", "reason": str(exc), "new_optimizer_or_trade_calls": 0}
        artifacts = {"summary.json": json_bytes(summary)}
    if args.check:
        location = MODULE / "output"
        if summary["archive_status"] == "STOP" and "reason" in summary:
            print(f"STOP: {summary['reason']}", file=sys.stderr)
            return 1
        published = {p.name for p in location.iterdir()} if location.is_dir() else set()
        if set(artifacts) != published or any(
            data != (location / name).read_bytes() for name, data in artifacts.items()
        ):
            print("STOP: файлы выпуска отличаются от повтора", file=sys.stderr)
            return 1
    else:
        try:
            args.out.mkdir(parents=True)
            for name, data in artifacts.items():
                (args.out / name).write_bytes(data)
        except OSError as exc:
            print(f"STOP записи: {exc}", file=sys.stderr)
            return 1
    if "archive_hashes" in summary:
        tested = summary["archive_hashes"]
        old = summary["old_markowitz_identity"]
        print(f"{summary['archive_status']} архив: SHA {tested['matched']}/{tested['total']}, "
              f"полных сверок {summary['archive_checks_passed']}/{tested['total']}; "
              f"{old['status']} старая попытка M: {old['matched']}/{old['total']}; "
              "новая сопоставимая M UNKNOWN")
    else:
        print(f"STOP: {summary['reason']}", file=sys.stderr)
    return 0 if summary["archive_status"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())

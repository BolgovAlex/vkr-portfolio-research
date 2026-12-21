"""Внешняя сверка уже зафиксированных целей R22 с целями R21"""

import argparse
from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha1, sha256
from io import StringIO
import json
from pathlib import Path
import sys


MANIFEST_SHA = "cd1fb6b0c725283380e249f58636354a829c0fd45b7e81116329e84e6e16ffed"
KEY = ("model", "signal", "security_id")
FIELDS = (*KEY, "rule_status", "target_shares")
WITNESSES = {"PEP": "CUSIP.713448108", "RSG": "CUSIP.760759100", "VZ": "CUSIP.92343V104"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def read_targets(raw, date=None):
    result = {}
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    require(tuple(reader.fieldnames or ()) == FIELDS, "неверный заголовок targets.csv")
    for row in reader:
        key = tuple(row[name] for name in KEY)
        require(None not in row and None not in row.values(), f"{key}, строка {reader.line_num}: число полей")
        require(key[0] == "M" and key[2] and (date is None or key[1] == date) and key not in result,
                f"{key}: лишний или повторный ключ")
        require(row["rule_status"] in ("HOLD", "CELL"), f"{key}: недоказанный статус")
        try:
            shares = Fraction(row["target_shares"])
        except (ValueError, ZeroDivisionError):
            raise ValueError(f"{key}: неверное target_shares") from None
        require(shares >= 0 and shares.denominator == 1, f"{key}: нецелое или отрицательное количество")
        result[key] = row["rule_status"], shares.numerator
    return result


def same_targets(expected, actual):
    different_keys = expected.keys() ^ actual.keys()
    require(not different_keys, f"расхождение состава на {min(different_keys) if different_keys else ''}")
    for key in sorted(expected):
        require(actual[key] == expected[key], f"{key}: расчет={actual[key]}, эталон={expected[key]}")


def compare(root, outputs):
    manifest_raw = Path(__file__).with_name("manifest.json").read_bytes()
    require(sha256(manifest_raw).hexdigest() == MANIFEST_SHA, "изменен замороженный манифест")
    manifest = json.loads(manifest_raw)
    actual, unavailable = {}, []
    for date in manifest["signals"]:
        directory = outputs / f"M_{date}"
        report = json.loads((directory / "certificates.json").read_bytes())
        require((report["model"], report["signal"]) == ("M", date), f"M {date}: чужой сертификат")
        if report["status"] != "PASS":
            unavailable.append((date, report["status"]))
            continue
        require(report["cases"].keys() == set(manifest["representations"])
                and all(case["proof"]["status"] == "CERTIFIED" for case in report["cases"].values()),
                f"M {date}: неполное доказательство")
        actual[date] = read_targets((directory / "targets.csv").read_bytes(), date)

    pin = manifest["comparison_only"]
    reference = (root / pin["path"]).read_bytes()
    blob = sha1(f"blob {len(reference)}\0".encode() + reference).hexdigest()
    require(blob == pin["git_blob"], "изменен эталон R21")
    expected = read_targets(reference)
    require({key[1] for key in expected} == set(manifest["signals"]), "состав дат эталона")
    print(f"PASS R21 reference blob {blob} SHA-256 {sha256(reference).hexdigest()}")
    for date, rows in actual.items():
        same_targets({key: value for key, value in expected.items() if key[1] == date}, rows)
        counts = Counter(status for status, _ in rows.values())
        print(f"PASS M {date} {len(rows)} keys HOLD={counts['HOLD']} CELL={counts['CELL']}")
        if date == "2020-01-31":
            for ticker, sid in WITNESSES.items():
                status, shares = rows["M", date, sid]
                print(f"PASS {ticker} {date} {sid} {status} {shares}")
    if unavailable:
        print(f"STOP полная сверка: {unavailable}", file=sys.stderr)
        return 1
    counts = Counter(status for rows in actual.values() for status, _ in rows.values())
    require(sum(counts.values()) == manifest["control"]["keys"] and
            all(counts[k] == manifest["control"][k] for k in ("HOLD", "CELL")),
            "не совпало покрытие контроля")
    print(f"PASS M {sum(counts.values())} keys HOLD={counts['HOLD']} CELL={counts['CELL']}")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("outputs", type=Path)
    args = parser.parse_args()
    try:
        return compare(args.root, args.outputs)
    except (OSError, ValueError, KeyError, csv.Error) as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())

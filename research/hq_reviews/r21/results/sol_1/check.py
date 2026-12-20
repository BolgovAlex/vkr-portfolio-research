"""Сравнение готового вывода M с эталоном после расчета"""

import argparse
from collections import Counter
import csv
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import sys


MANIFEST_SHA = "e741ec8d52cfdea4fa58bab275ee5c2afb8045614cec867debc22af67a2f0f7f"
KEY = ("model", "signal", "security_id")
HEADER = (*KEY, "rule_status", "target_shares")
JANUARY = "2020-01-31"
WITNESSES = {"PEP": "CUSIP.713448108", "RSG": "CUSIP.760759100", "VZ": "CUSIP.92343V104"}


def require(ok, reason):
    if not ok:
        raise ValueError(reason)


def targets(raw, dates, reference=False):
    rows = {}
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    require(tuple(reader.fieldnames or ()) == HEADER, "неверный заголовок целей")
    for row in reader:
        key = tuple(row[k] for k in KEY)
        if reference and (key[0] != "M" or key[1] not in dates):
            continue
        require(None not in row and None not in row.values(), f"{key}, строка {reader.line_num}: число полей")
        require(key[0] == "M" and key[1] in dates and key not in rows, f"{key}: лишний или повторный ключ")
        status = row["rule_status"]
        require(status in ("HOLD", "CELL"), f"{key}: цель {status}")
        try:
            quantity = Fraction(row["target_shares"])
        except (ValueError, ZeroDivisionError):
            raise ValueError(f"{key}: неверное target_shares") from None
        require(quantity.denominator == 1 and quantity >= 0, f"{key}: нецелое или отрицательное количество")
        rows[key] = status, quantity.numerator
    return rows


def compare(root, calculated):
    frozen = Path(__file__).with_name("manifest.json").read_bytes()
    require(sha256(frozen).hexdigest() == MANIFEST_SHA, "изменен замороженный манифест")
    manifest = json.loads(frozen)
    dates = sorted(manifest["signals"])
    result = {}
    for date in dates:
        folder = calculated / date
        report = json.loads((folder / "diagnostics.json").read_bytes())
        require((report.get("model"), report.get("signal"), report.get("status")) == ("M", date, "PASS"),
                f"M {date}: пакет не прошел проверку")
        cases = report["cases"]
        require(cases.keys() == set(manifest["cases"]) and all(p["status"] == "CERTIFIED" for p in cases.values()),
                f"M {date}: неполное доказательство четырех представлений")
        result.update(targets((folder / "targets.csv").read_bytes(), {date}))
    control = manifest["control"]
    require(len(result) == control["keys"], "неполный сформированный вывод M")

    pin = manifest["check_only"]
    reference = (root / pin["path"]).read_bytes()
    require(sha256(reference).hexdigest() == pin["sha256"], "изменен эталон целей")
    expected = targets(reference, set(dates), reference=True)
    diff = expected.keys() ^ result.keys()
    require(not diff, f"расхождение состава {min(diff) if diff else ''}")
    for key in sorted(expected):
        require(expected[key] == result[key], f"{key}: эталон={expected[key]}, расчет={result[key]}")
    counts = Counter(status for status, _ in result.values())
    require(counts == {"HOLD": control["HOLD"], "CELL": control["CELL"]}, "расхождение числа HOLD и CELL")
    for ticker, sid in WITNESSES.items():
        key = "M", JANUARY, sid
        status, quantity = result[key]
        require(status == "HOLD", f"{key}: ожидается строгое удержание")
        print(f"PASS {ticker} {JANUARY} {sid} HOLD {quantity}")
    for date in dates:
        status = Counter(label for key, (label, _) in result.items() if key[1] == date)
        print(f"PASS M {date} {status['HOLD'] + status['CELL']} keys HOLD={status['HOLD']} CELL={status['CELL']}")
    print(f"PASS M {len(result)} keys HOLD={counts['HOLD']} CELL={counts['CELL']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("calculated", type=Path)
    args = parser.parse_args()
    try:
        compare(args.root, args.calculated)
    except (OSError, ValueError, KeyError, csv.Error) as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

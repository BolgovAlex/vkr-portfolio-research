#!/usr/bin/env python3
"""Compare a published SPY NAV snapshot to the archived primary close."""

import argparse
import csv
import hashlib
import json
import re
import xml.etree.ElementTree as ET
from datetime import date
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from zipfile import ZipFile


ROOT = Path(__file__).resolve().parent
NS = {"s": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
HEADER = ["date", "nav_usd"]
MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()


def check_hash(path, expected):
    observed = hashlib.sha256(path.read_bytes()).hexdigest()
    if observed != expected:
        raise ValueError(f"{path.name}: expected {expected}, found {observed}")


def extract_nav(path, protocol):
    source = protocol["issuer_nav"]
    check_hash(path, source["sha256"])
    with ZipFile(path) as book:
        workbook = ET.fromstring(book.read("xl/workbook.xml"))
        sheets = workbook.findall("s:sheets/s:sheet", NS)
        if [sheet.attrib["name"] for sheet in sheets] != [source["sheet"]]:
            raise ValueError("Unexpected NAV workbook sheet")
        strings_xml = ET.fromstring(book.read("xl/sharedStrings.xml"))
        strings = ["".join(el.text or "" for el in si.findall(".//s:t", NS)) for si in strings_xml]
        sheet = ET.fromstring(book.read("xl/worksheets/sheet1.xml"))

    nav = {}
    source_headers = None
    for row in sheet.findall("s:sheetData/s:row", NS):
        cells = {}
        for cell in row.findall("s:c", NS):
            column = cell.attrib["r"].rstrip("0123456789")
            value = cell.findtext("s:v", namespaces=NS)
            if column in ("A", "B") and value is not None:
                cells[column] = strings[int(value)] if cell.get("t") == "s" else value
        if row.get("r") == "4":
            source_headers = [cells.get("A"), cells.get("B")]
        match = re.fullmatch(r"(\d{2})-([A-Z][a-z]{2})-(\d{4})", cells.get("A", ""))
        if match:
            day, month, year = match.groups()
            iso = date(int(year), MONTHS.index(month) + 1, int(day)).isoformat()
            if protocol["first_session"] <= iso <= protocol["last_session"]:
                if iso in nav:
                    raise ValueError(f"Duplicate NAV date {iso}")
                nav[iso] = format(Decimal(cells["B"]).normalize(), "f")
    if source_headers != source["fields"]:
        raise ValueError(f"Unexpected NAV columns {source_headers}")
    return dict(sorted(nav.items()))


def read_marks(protocol):
    spec = protocol["reference"]
    path = ROOT / spec["relative_path"]
    check_hash(path, spec["sha256"])
    with path.open(newline="") as file:
        rows = list(csv.DictReader(file))
    if any(row["status"] != "verified" or row["primary_listing_market"] != "ARCA" for row in rows):
        raise ValueError("Unexpected mark status or listing market")
    marks = {row["date"]: row[spec["field"]] for row in rows}
    if len(marks) != len(rows):
        raise ValueError("Repeated primary mark")
    return marks


def sign(value):
    return (value > 0) - (value < 0)


def compare(marks, nav, protocol):
    dates = list(marks)
    if dates != sorted(dates) or dates != list(nav):
        raise ValueError("Issuer and primary dates must match exactly")
    if (len(dates), dates[0], dates[-1]) != (
        protocol["expected_sessions"], protocol["first_session"], protocol["last_session"]
    ):
        raise ValueError("Unexpected observation window")
    closes = [Fraction(marks[day]) for day in dates]
    estimates = [Fraction(nav[day]) for day in dates]
    if min(closes + estimates) <= 0:
        raise ValueError("All SPY marks must be positive")

    gaps = [abs(estimate - close) / close for close, estimate in zip(closes, estimates)]
    worst = max(range(len(dates)), key=gaps.__getitem__)
    critical = []
    disagreements = []
    for index in range(1, len(dates)):
        prev, cur = closes[index - 1:index + 1]
        nav_prev, nav_cur = estimates[index - 1:index + 1]
        close_sign, nav_sign = sign(cur - prev), sign(nav_cur - nav_prev)
        critical.append(abs(cur - prev) / (cur + prev))
        if close_sign != nav_sign:
            disagreements.append({
                "dates": dates[index - 1:index + 1],
                "primary_close_usd": [marks[day] for day in dates[index - 1:index + 1]],
                "issuer_nav_usd": [nav[day] for day in dates[index - 1:index + 1]],
                "primary_sign": close_sign,
                "issuer_nav_sign": nav_sign,
            })

    first_dates = dates[:2]
    return {
        "session_count": len(dates),
        "transition_count": len(critical),
        "first_transition": {
            "dates": first_dates,
            "primary_close_usd": [marks[day] for day in first_dates],
            "issuer_nav_usd": [nav[day] for day in first_dates],
            "primary_sign": sign(closes[1] - closes[0]),
            "issuer_nav_sign": sign(estimates[1] - estimates[0]),
            "critical_relative_error_fraction": str(critical[0]),
            "critical_relative_error_bps": round(float(critical[0] * 10000), 9),
        },
        "max_relative_nav_gap": {
            "date": dates[worst],
            "primary_close_usd": marks[dates[worst]],
            "issuer_nav_usd": nav[dates[worst]],
            "exact_fraction": str(gaps[worst]),
            "bps": round(float(gaps[worst] * 10000), 9),
        },
        "sign_disagreements": disagreements,
        "can_lose_original_strict_sign_count": {
            str(bps): sum(value <= Fraction(bps, 10000) for value in critical)
            for bps in protocol["rules"]["error_grid_bps"]
        },
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Optional original pinned NAV XLSX")
    parser.add_argument("--check", action="store_true", help="Compare instead of writing outputs")
    args = parser.parse_args()
    protocol = json.loads((ROOT / "protocol.json").read_text())
    nav_path = ROOT / "issuer_nav.csv"
    if args.source:
        extracted = extract_nav(args.source, protocol)
        if not args.check:
            with nav_path.open("w", newline="") as file:
                writer = csv.writer(file, lineterminator="\n")
                writer.writerow(HEADER)
                writer.writerows(extracted.items())
    check_hash(nav_path, protocol["issuer_nav"]["snapshot_csv_sha256"])
    with nav_path.open(newline="") as file:
        reader = csv.reader(file)
        if next(reader) != HEADER:
            raise ValueError("Unexpected issuer CSV columns")
        rows = list(reader)
    nav = dict(rows)
    if len(nav) != len(rows) or (args.source and extracted != nav):
        raise ValueError("NAV snapshot differs from source or repeats a session")
    result = compare(read_marks(protocol), nav, protocol)
    result_path = ROOT / "result.json"
    payload = json.dumps(result, indent=2) + "\n"
    if args.check:
        if result_path.read_text() != payload:
            raise ValueError("Result mismatch")
    else:
        result_path.write_text(payload)
    print(f"{result['session_count']} sessions, {len(result['sign_disagreements'])} sign changes")


if __name__ == "__main__":
    main()

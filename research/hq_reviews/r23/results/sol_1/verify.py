"""Внешняя сверка замороженных входов и разрешенной выдачи R23"""

import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


MANIFEST_SHA = "de50312227d4edf24cc87bd77286a6c9f9adefc306a536b04ac630356ea55e92"
FILL_FIELDS = ("case_id", "status", "visible_shares", "unfilled_visible", "gross_usd", "fee_usd",
               "vwap_usd", "reason")
PUBLIC = ("fills.csv", "depth_summary.csv", "delay_transitions.csv", "stops.csv", "report.json")


def require(ok, message):
    if not ok:
        raise ValueError(message)


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def read_manifest():
    raw = Path(__file__).with_name("manifest.json").read_bytes()
    require(sha256(raw).hexdigest() == MANIFEST_SHA, "изменен замороженный манифест")
    return json.loads(raw)


def verify_inputs(root, cache, source):
    manifest = read_manifest()
    for path, digest in manifest["source_sha256"].items():
        require(checksum(root / path) == digest, f"{path}: SHA-256")
    for symbol, entry in sorted(manifest["archives"].items()):
        archive = cache / f"{symbol}.zip"
        require(archive.stat().st_size == entry["bytes"] and checksum(archive) == entry["sha256"],
                f"{symbol}: размер или SHA-256 ZIP")
        files = manifest["prepared"][symbol]["files"]
        require({path.name for path in (source / symbol).iterdir()} == set(files), f"{symbol}: состав входа")
        for name, digest in files.items():
            require(checksum(source / symbol / name) == digest, f"{symbol}/{name}: SHA-256")
    print("PASS 3 archives and 6 prepared files SHA-256")


def expected_keys(source):
    expected = {}
    for symbol in read_manifest()["prepared"]:
        with (source / symbol / "orders.csv").open(newline="", encoding="utf-8") as stream:
            for order in csv.DictReader(stream, strict=True):
                key = order["case_id"]
                require(key not in expected, f"{key}: повтор входного ключа")
                expected[key] = int(order["shares"])
    return expected


def verify_fills(path, expected):
    found = []
    lower, upper = 0, 0
    with path.open(newline="", encoding="utf-8") as stream:
        reader = csv.DictReader(stream, strict=True)
        require(tuple(reader.fieldnames or ()) == FILL_FIELDS, "неверный заголовок fills.csv")
        for row in reader:
            key = row["case_id"]
            require(None not in row and None not in row.values(), f"{key}: число полей")
            require(key in expected, f"{key}: чужой ключ")
            found.append(key)
            quantity, status, reason = expected[key], row["status"], row["reason"]
            if status == "UNKNOWN" and reason in ("SIGNAL", "ARRIVAL"):
                require(all(not row[field] for field in FILL_FIELDS[2:-1]), f"{key}: числа без доступной цены")
                upper += quantity
                continue
            visible, left = int(row["visible_shares"]), int(row["unfilled_visible"])
            require(visible >= 0 and left >= 0 and visible + left == quantity, f"{key}: остаток")
            status_ok = (
                (status == "UNKNOWN" and reason == "DEPTH" and 0 < visible < quantity)
                or (not reason and ((status == "FULL" and left == 0)
                    or (status == "PARTIAL" and 0 < visible < quantity) or (status == "REJECT" and visible == 0)))
            )
            require(status_ok, f"{key}: статус и количество")
            gross, fee = Fraction(row["gross_usd"]), Fraction(row["fee_usd"])
            require(fee == gross * Fraction(3, 10_000), f"{key}: комиссия")
            if visible:
                require(gross > 0 and Fraction(row["vwap_usd"]) * visible == gross, f"{key}: VWAP")
            else:
                require(gross == 0 and not row["vwap_usd"], f"{key}: стоимость без исполнения")
            lower += visible
            upper += quantity if status == "UNKNOWN" else visible
    require(found == sorted(expected), "состав, дубли или порядок ключей fills.csv")
    return lower, upper


def verify_output(source, output, published):
    expected = expected_keys(source)
    require(len(expected) == read_manifest()["grid"]["cases"], "неполная исходная сетка")
    report = json.loads((output / "report.json").read_bytes())
    require(report["status"] == "PASS" and report["cases"] == len(expected), "неполный выпуск")
    lower, upper = verify_fills(output / "fills.csv", expected)
    require((lower, upper) == (report["totals"]["visible_shares_lower"], report["totals"]["filled_shares_upper"]),
            "сводные границы исполнения")
    require(report["public_sha256"].keys() == set(PUBLIC[:-1]), "состав публичных хешей")
    for name in PUBLIC[:-1]:
        require(checksum(output / name) == report["public_sha256"][name], f"{name}: SHA-256")
    private = report["private"]["levels.csv"]
    require(checksum(output / "levels.csv") == private["sha256"], "приватный журнал уровней: SHA-256")
    print(f"PASS {len(expected)} keyed fills, exact fee and VWAP, private levels SHA-256 {private['sha256']}")
    if published is not None:
        require({path.name for path in published.iterdir()} == set(PUBLIC), "лишние или пропущенные публичные файлы")
        for name in PUBLIC:
            require((output / name).read_bytes() == (published / name).read_bytes(), f"{name}: повтор отличается")
        print("PASS 5 public files byte-identical")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    subs = parser.add_subparsers(dest="action", required=True)
    inputs = subs.add_parser("inputs")
    for name in ("root", "cache", "source"):
        inputs.add_argument(name, type=Path)
    outputs = subs.add_parser("outputs")
    outputs.add_argument("source", type=Path)
    outputs.add_argument("output", type=Path)
    outputs.add_argument("--published", type=Path)
    args = parser.parse_args()
    try:
        if args.action == "inputs":
            verify_inputs(args.root, args.cache, args.source)
        else:
            verify_output(args.source, args.output, args.published)
    except (OSError, ValueError, ZeroDivisionError, KeyError, csv.Error) as err:
        print(f"STOP: {err}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

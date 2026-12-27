"""Детерминированный расчет по двум изолированным тарифам R73"""

import csv
import json
import sys
from argparse import ArgumentParser
from fractions import Fraction
from hashlib import sha256
from pathlib import Path


ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))

from adapter import process
from fee_boundaries import fee_boundaries
from legacy_audit import (
    ASSEMBLER,
    ASSEMBLER_PIN,
    LEGACY_PIN,
    SOURCE,
    SOURCES,
    SOURCES_PIN,
    fill_request,
    legacy_audit,
)
from section import render_section


REVISION = "2e37827873a9844e8678d87b75c321373ab1b54d"
SOURCE_REVISION = "c2162facf06821a7fe9de02d1195776b2c275dd9"
ROLE_MANIFEST = "research/hq_reviews/r73/role.sha256"
PIN = "baebc86eeb552f5b52a0773d4509bd190c1475d8ec471ace0b23ca06cfcde87c"
CONTRACT = "research/hq_reviews/r73/CONTRACT.md"


def prove_input_versions(repo):
    raw = (repo / ROLE_MANIFEST).read_bytes()
    if sha256(raw).hexdigest() != PIN:
        raise ValueError("Хеш описи входов расходится с ревизией выдачи")
    pins = {}
    for line in raw.decode("utf-8").splitlines():
        content_hash, path = line.split(maxsplit=1)
        pins[path] = content_hash
    relevant = {name: pins[name] for name in (ASSEMBLER, SOURCES, "research/hq_reviews/" + SOURCE, CONTRACT)}
    for name, checksum in relevant.items():
        if sha256((repo / name).read_bytes()).hexdigest() != checksum:
            raise ValueError(f"Хеш закрепленного входа расходится {name}")
    if (relevant[ASSEMBLER], relevant[SOURCES], relevant["research/hq_reviews/" + SOURCE]) != (
        ASSEMBLER_PIN, SOURCES_PIN, LEGACY_PIN
    ):
        raise ValueError("Проверка связывает иную сборку или исходный модуль")
    return {
        "input_revision": REVISION,
        "source_revision": SOURCE_REVISION,
        "role_manifest_path": ROLE_MANIFEST,
        "role_manifest_sha256": PIN,
        "checked_files": relevant,
    }


def compare_calculations(legacy, bounds):
    for row in bounds["rows"]["price_boundaries.csv"]:
        fixture = legacy["provenance"][str(row["bp"])]
        limit = fixture["price_limits_by_mark_cents"][str(row["mark_cents"])][row["side"]]
        if limit != row["limit_cents"]:
            raise ArithmeticError("Ценовая формула расходится с закрепленным правилом")

    theory = {(row["bp"], row["cash_case"], row["price_case"]): row for row in bounds["rows"]["reserve_frontier.csv"]}
    names = {
        "RIGHT_NOT_AVAILABLE": ("OPEN_RIGHT", "AT_SIGNAL_MARK"),
        "RIGHT_AVAILABLE": ("AVAILABLE_RIGHT", "AT_SIGNAL_MARK"),
        "OWN_RESERVE_MINUS_MICRO": ("OWN_RESERVE_BELOW", "AT_SIGNAL_MARK"),
        "OWN_RESERVE_EQUAL": ("OWN_RESERVE_EQUAL", "AT_SIGNAL_MARK"),
        "OWN_RESERVE_PLUS_MICRO": ("OWN_RESERVE_ABOVE", "AT_SIGNAL_MARK"),
        "COMMON_RESERVE_MINUS_MICRO_WORSE_TICK": ("COMMON_RESERVE_BELOW", "ABOVE_LIMIT_ONE_TICK"),
        "COMMON_RESERVE_EQUAL_WORSE_TICK": ("COMMON_RESERVE_EQUAL", "ABOVE_LIMIT_ONE_TICK"),
    }
    compared = 0
    for old in legacy["rows"]["fills.csv"]:
        if old["case"] not in names:
            continue
        cash_case, price_case = names[old["case"]]
        model = theory[old["bp"], cash_case, price_case]
        if (old["limit_reserve_micro"], old["cash_micro"], old["legacy_status"], old["filled"],
                old["gross_micro"], old["fee_micro"]) != (
            model["required_reserve_micro"], model["available_cash_micro"], model["status"], model["filled"],
            model["gross_micro"], model["fee_micro"]
        ):
            raise ArithmeticError(f"Кассовая граница расходится со сборкой {old['bp']}/{old['case']}")
        compared += 1
    return {"price_boundaries_compared": len(bounds["rows"]["price_boundaries.csv"]),
            "funding_cases_compared": compared}


def encode_exact(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неподдерживаемый тип {type(value)}")
    if value.denominator == 1:
        return value.numerator
    return str(value)


def write_json(path, payload):
    data = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, default=encode_exact)
    path.write_text(data + "\n", encoding="utf-8")


def write_csv(path, rows):
    if not rows:
        raise ValueError(f"Нет строк результата {path.name}")
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(repo, output):
    if output.exists():
        raise FileExistsError("Для повтора укажите новый каталог")

    inputs = prove_input_versions(repo)
    bounds = fee_boundaries()
    marks = sorted({row["mark_cents"] for row in bounds["rows"]["price_boundaries.csv"]})
    legacy = legacy_audit(repo, marks)
    agreement = compare_calculations(legacy, bounds)
    request = fill_request(10, 10, 10_500, 10_000)
    section = render_section(legacy, bounds, agreement)
    output.mkdir(parents=True)
    for name, rows in {**legacy["rows"], **bounds["rows"]}.items():
        write_csv(output / name, rows)
    write_json(output / "inputs.json", {**inputs, "isolated_variants": legacy["provenance"]})
    write_json(output / "example.json", {"request": request, "response": process(request)})
    write_json(output / "status.json", {
        "scope": "SYNTHETIC_ONLY",
        "legacy": legacy["summary"],
        "arithmetic": bounds["summary"],
        "agreement": agreement,
        "market_execution": "UNKNOWN",
        "observed_order_book_slippage": "UNKNOWN",
        "new_trading_and_optimization": "STOP",
        "annual_account_run": "NOT_GRANTED",
    })
    (output / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    run(args.repo, args.output)

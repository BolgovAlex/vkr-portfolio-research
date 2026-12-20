#!/usr/bin/env python3
"""Независимые синтетические и SHA-проверки сравнения R21 Terra A."""

import csv
import hashlib
import importlib.util
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path


SCRIPT = Path(__file__).resolve().with_name("compare.py")
SPEC = importlib.util.spec_from_file_location("r21_compare_under_test", SCRIPT)
COMPARE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(COMPARE)
KEY = ("H", "2019-12-31", "2020-01-02", "SYN.A")
FAILURES = []
ABSENT = object()


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def serialized(value, pos):
    if value is ABSENT:
        return ""
    item = value[pos]
    return "" if item is None else str(item)


def one_result(left, right, expected_label):
    answer = {} if left is ABSENT else {KEY: left}
    archive = {} if right is ABSENT else {KEY: right}
    rows = COMPARE.compare(answer, archive)
    expected = KEY + (serialized(left, 0), serialized(right, 0),
                      serialized(left, 1), serialized(right, 1), expected_label)
    require(rows == [expected], f"получено {rows!r}, ожидалось {[expected]!r}")


def full_key_and_order():
    first_b = ("B", "2019-12-31", "2020-01-02", "SYN.A")
    first_h = KEY
    second_h = ("H", "2020-01-31", "2020-02-03", "SYN.A")
    answer = {second_h: (3, Fraction(10)), first_h: (2, Fraction(10)), first_b: (1, Fraction(10))}
    archive = {first_h: (2, Fraction(10)), second_h: (3, Fraction(10)), first_b: (1, Fraction(10))}
    rows = COMPARE.compare(answer, archive)
    require([row[:4] for row in rows] == [first_b, first_h, second_h],
            "не сохранены полные ключи или хронология")
    require(all(row[-1] == "MATCH" for row in rows), "неожиданное расхождение полных ключей")


def table_bytes(data):
    return COMPARE.table(data.encode("utf-8"), "synthetic")


def table_row(amount, price):
    return "model,signal,execution,security_id,archived_fill,fill_price_usd\n" + \
           f"H,2019-12-31,2020-01-02,SYN.A,{amount},{price}\n"


def parse_zero_and_fraction():
    zero = table_bytes(table_row("0", ""))
    exact = table_bytes(table_row("1/1", "12.50"))
    require(zero == {KEY: (0, None)}, "нулевой отказ или пустая цена подменены")
    require(exact == {KEY: (1, Fraction(25, 2))}, "дробь или десятичная цена изменена")


def table_must_fail(data):
    try:
        table_bytes(data)
    except (ValueError, ZeroDivisionError, csv.Error):
        return
    raise AssertionError("недопустимая синтетическая таблица принята")


def duplicate_row_fails():
    row = "H,2019-12-31,2020-01-02,SYN.A,1,10\n"
    header = "model,signal,execution,security_id,archived_fill,fill_price_usd\n"
    table_must_fail(header + row + row)


def byte_flip(raw):
    require(bool(raw), "невозможно изменить байт пустого файла")
    changed = bytearray(raw)
    changed[-1] ^= 1
    require(len(changed) == len(raw) and sum(a != b for a, b in zip(raw, changed)) == 1,
            "подмена должна менять ровно один байт")
    return bytes(changed)


def sha_probe(answer_raw, archive_raw, change_answer, change_archive):
    with tempfile.TemporaryDirectory(prefix="r21_compare_synthetic_") as root_name:
        root = Path(root_name)
        answer = root / "frozen.csv"
        archive = root / "archive.csv"
        output = root / "output"
        answer.write_bytes(byte_flip(answer_raw) if change_answer else answer_raw)
        archive.write_bytes(byte_flip(archive_raw) if change_archive else archive_raw)
        proc = subprocess.run([sys.executable, "-I", "-B", str(SCRIPT), str(answer), str(archive), str(output)],
                              capture_output=True, text=True, timeout=15)
        diagnostic = proc.stdout + proc.stderr
        require(proc.returncode != 0, "подмена байта принята")
        require("STOP" in diagnostic and "sha256 mismatch" in diagnostic,
                "нет явной диагностики STOP и несовпадения SHA")
        failed_file = "frozen.csv" if change_answer else "archive.csv"
        require(failed_file in diagnostic, "нет имени поврежденного файла")
        require("Traceback (most recent call last)" not in diagnostic, "неконтролируемое исключение")
        require(not output.exists() or not list(output.iterdir()), "после STOP остались файлы результата")


def run_test(name, function):
    try:
        function()
    except Exception as exc:
        FAILURES.append(name)
        print(f"{name}: FAIL: {exc}", flush=True)
    else:
        print(name + ": PASS", flush=True)


def main(argv):
    if len(argv) != 3:
        print("STOP usage: compare_tests.py FROZEN_FILLS ARCHIVE_FILLS", file=sys.stderr)
        return 2
    try:
        answer_raw = Path(argv[1]).read_bytes()
        archive_raw = Path(argv[2]).read_bytes()
    except OSError as exc:
        print(f"STOP reading SHA probe inputs: {exc}", file=sys.stderr)
        return 1
    if hashlib.sha256(answer_raw).hexdigest() != COMPARE.ANSWER_SHA:
        print("STOP SHA probe baseline answer mismatch", file=sys.stderr)
        return 1
    if hashlib.sha256(archive_raw).hexdigest() != COMPARE.ARCHIVE_SHA:
        print("STOP SHA probe baseline archive mismatch", file=sys.stderr)
        return 1
    run_test("exact_match", lambda: one_result((2, Fraction("10.00")), (2, Fraction("100/10")), "MATCH"))
    run_test("different_quantity", lambda: one_result((2, Fraction(10)), (3, Fraction(10)), "DIFFERENT_QUANTITY"))
    run_test("different_signed_quantity", lambda: one_result((2, Fraction(10)), (-2, Fraction(10)), "DIFFERENT_QUANTITY"))
    run_test("different_price", lambda: one_result((2, Fraction(10)), (2, Fraction(11)), "DIFFERENT_PRICE"))
    run_test("different_both", lambda: one_result((2, Fraction(10)), (3, Fraction(11)), "DIFFERENT_BOTH"))
    run_test("answer_missing", lambda: one_result(ABSENT, (2, Fraction(10)), "ANSWER_MISSING"))
    run_test("archive_missing", lambda: one_result((2, Fraction(10)), ABSENT, "ARCHIVE_MISSING"))
    run_test("zero_refusal_and_blank_price_match", lambda: one_result((0, None), (0, None), "MATCH"))
    run_test("missing_price_is_not_zero", lambda: one_result((0, None), (0, Fraction(0)), "DIFFERENT_PRICE"))
    run_test("full_key_and_chronological_order", full_key_and_order)
    run_test("parse_zero_and_exact_fraction", parse_zero_and_fraction)
    run_test("reject_noninteger_quantity", lambda: table_must_fail(table_row("1/2", "10")))
    run_test("reject_missing_quantity", lambda: table_must_fail(table_row("", "10")))
    run_test("reject_nonzero_without_price", lambda: table_must_fail(table_row("1", "")))
    run_test("reject_duplicate_key", duplicate_row_fails)
    run_test("reject_unclosed_csv", lambda: table_must_fail(table_row("1", '\"10')))
    run_test("sha_tampered_answer", lambda: sha_probe(answer_raw, archive_raw, True, False))
    run_test("sha_tampered_archive", lambda: sha_probe(answer_raw, archive_raw, False, True))
    run_test("sha_tampered_both", lambda: sha_probe(answer_raw, archive_raw, True, True))
    if FAILURES:
        print("FAILURES:", ", ".join(FAILURES))
        return 1
    print("ALL COMPARISON TESTS: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))

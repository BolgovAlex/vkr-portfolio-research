#!/usr/bin/env python3
"""Черноящичные проверки R21 Terra A только на искусственных входах."""

import copy
import csv
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path


RUN = Path(__file__).resolve().with_name("run.py")
SIGNAL_1 = "2019-12-31"
SIGNAL_2 = "2020-01-31"
EXEC_1 = "2020-01-02"
EXEC_2 = "2020-02-03"
SEC_1 = "SYN.A"
SEC_2 = "SYN.B"
KEY_FIELDS = ("model", "signal", "execution", "security_id")
ORDER_FIELDS = KEY_FIELDS + ("held_at_signal", "signed_order", "signal_mark_usd", "order_limit_usd")
MARK_FIELDS = ("signal", "security_id", "active", "signal_at_utc", "next_session", "mark_usd")
CLOSE_FIELDS = ("date", "security_id", "close_usd", "status")
FILL_FIELDS = KEY_FIELDS + ("archived_fill", "fill_price_usd")
DIAG_FIELDS = KEY_FIELDS + ("status", "reason", "close_usd")
CONDITIONAL = "conditional_nominal_vendor_close"
FAILURES = []


def require(condition, message):
    if not condition:
        raise AssertionError(message)


def key(row):
    return tuple(str(row[field]) for field in KEY_FIELDS)


def order(sec=SEC_1, signal=SIGNAL_1, execution=EXEC_1, **change):
    row = {"model": "H", "signal": signal, "execution": execution, "security_id": sec,
           "held_at_signal": "10", "signed_order": "10", "signal_mark_usd": "10.01",
           "order_limit_usd": "10.51"}
    row.update(change)
    return row


def mark(sec=SEC_1, signal=SIGNAL_1, execution=EXEC_1, **change):
    row = {"signal": signal, "security_id": sec, "active": "1",
           "signal_at_utc": signal + "T23:00:00+00:00", "next_session": execution,
           "mark_usd": "10.01"}
    row.update(change)
    return row


def close(sec=SEC_1, execution=EXEC_1, **change):
    row = {"date": execution, "security_id": sec, "close_usd": "10.50", "status": CONDITIONAL}
    row.update(change)
    return row


def fixture():
    return {"orders": [order(), order(SEC_2)],
            "calendar": [SIGNAL_1, EXEC_1, "2020-01-03", SIGNAL_2, EXEC_2],
            "marks": {SIGNAL_1: [mark(), mark(SEC_2)], SIGNAL_2: []},
            "closes": {SIGNAL_1: [close(), close(SEC_2)], SIGNAL_2: []},
            "missing_files": set(), "raw_files": {}, "decoy": False}


def write_table(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def materialize(config, inputs):
    inputs.mkdir()
    if "archive_orders.csv" not in config["missing_files"]:
        write_table(inputs / "archive_orders.csv", ORDER_FIELDS, config["orders"])
    if "calendar.csv" not in config["missing_files"]:
        write_table(inputs / "calendar.csv", ("date",), [{"date": item} for item in config["calendar"]])
    for signal in (SIGNAL_1, SIGNAL_2):
        market = inputs / "market" / signal
        market.mkdir(parents=True)
        for stem, fields in (("marks", MARK_FIELDS), ("closes", CLOSE_FIELDS)):
            name = f"market/{signal}/{stem}.csv"
            if name not in config["missing_files"]:
                write_table(market / (stem + ".csv"), fields, config[stem][signal])
    for relative, raw in config["raw_files"].items():
        target = inputs / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(raw)
    if config["decoy"]:
        (inputs / "archive_fills.csv").write_text("synthetic,unusable,decoy\nNOT,AN,ORACLE\n", encoding="utf-8")


def read_table(path, expected_fields):
    with path.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        require(tuple(reader.fieldnames or ()) == expected_fields,
                f"неверный заголовок {path.name}: {reader.fieldnames}")
        rows = {}
        for row in reader:
            require(None not in row and all(item is not None for item in row.values()),
                    f"неверная форма строки {path.name}")
            identity = key(row)
            require(identity not in rows, f"дубль выходного ключа {identity} в {path.name}")
            rows[identity] = row
        return rows


def invoke(config, existing_output=False):
    with tempfile.TemporaryDirectory(prefix="r21_terra_a_synthetic_") as root_name:
        root = Path(root_name)
        inputs, output = root / "input", root / "output"
        materialize(config, inputs)
        if existing_output:
            output.mkdir()
            (output / "sentinel").write_text("preserve", encoding="utf-8")
        process = subprocess.run([sys.executable, "-I", "-B", str(RUN), str(inputs), str(output)],
                                 capture_output=True, text=True, timeout=15)
        text = process.stdout + process.stderr
        if existing_output:
            require(process.returncode != 0, "существующий выход ошибочно принят")
            require((output / "sentinel").read_text(encoding="utf-8") == "preserve",
                    "существующий выход изменен")
            require("STOP" in text or "UNKNOWN" in text, "нет STOP/UNKNOWN при занятом выходе")
            require({item.name for item in output.iterdir()} == {"sentinel"}, "созданы лишние файлы")
            return process.returncode, {}, {}, text
        fills_path, diag_path = output / "fills.csv", output / "diagnostics.csv"
        require(fills_path.is_file(), f"нет fills.csv, код {process.returncode}: {text}")
        require(diag_path.is_file(), f"нет diagnostics.csv, код {process.returncode}: {text}")
        require("Traceback (most recent call last)" not in text, f"неконтролируемое исключение: {text}")
        return process.returncode, read_table(fills_path, FILL_FIELDS), read_table(diag_path, DIAG_FIELDS), text


def assert_expected(config, expected):
    code, fills, diag, text = invoke(config)
    bad = [identity for identity, outcome in expected.items() if outcome[0] in ("UNKNOWN", "STOP")]
    require((code != 0) if bad else (code == 0), f"неверный код {code}: {text}")
    require(set(diag) == set(expected), f"состав diagnostics {set(diag)} != {set(expected)}")
    for identity, (status, qty, price, quoted) in expected.items():
        require(diag[identity]["status"] == status,
                f"{identity}: статус {diag[identity]['status']!r} вместо {status!r}")
        if status != "CONDITIONAL_FULL":
            require(bool(diag[identity]["reason"]), f"{identity}: нет причины {status}")
        if quoted is not None:
            require(Fraction(diag[identity]["close_usd"]) == Fraction(quoted),
                    f"{identity}: неверная условная цена {diag[identity]['close_usd']!r}")
        if status in ("STOP", "UNKNOWN"):
            require(identity not in fills or fills[identity]["archived_fill"] == "",
                    f"{identity}: неподтвержденное исполнение подставлено в fills")
        else:
            require(identity in fills, f"{identity}: нет определенного результата в fills")
            row = fills[identity]
            require(Fraction(row["archived_fill"]) == Fraction(qty),
                    f"{identity}: неверное количество {row['archived_fill']}")
            if price is None:
                require(row["fill_price_usd"] == "", f"{identity}: цена сделки задана отказу")
            else:
                require(Fraction(row["fill_price_usd"]) == Fraction(price),
                        f"{identity}: неверная цена {row['fill_price_usd']}")
    require(set(fills).issubset(set(expected)), f"лишние выходные ключи {set(fills)-set(expected)}")
    return fills, diag


def run_test(name, function):
    try:
        function()
    except Exception as exc:
        FAILURES.append(name)
        print(f"{name}: FAIL: {exc}", flush=True)
    else:
        print(name + ": PASS", flush=True)


def success(qty="10", price="10.50"):
    return ("CONDITIONAL_FULL", qty, price, price)


def no_fill(status):
    return (status, None, None, None)


def refusal(quoted):
    return ("LIMIT_REFUSAL", "0", None, quoted)


def two_expected(first, second=None):
    return {key(order()): first, key(order(SEC_2)): second or success()}


def first_boundary_cases():
    cfg = fixture()
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "10.51"
    assert_expected(cfg, two_expected(success(price="10.51")))


def first_over_limit():
    cfg = fixture()
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "10.5100001"
    assert_expected(cfg, two_expected(refusal("10.5100001")))


def sell_boundary_cases():
    cfg = fixture()
    cfg["orders"][0].update(signed_order="-4", order_limit_usd="9.51")
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "9.51"
    assert_expected(cfg, two_expected(success(qty="-4", price="9.51")))


def sell_below_limit():
    cfg = fixture()
    cfg["orders"][0].update(signed_order="-4", order_limit_usd="9.51")
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "9.5099999"
    assert_expected(cfg, two_expected(refusal("9.5099999")))


def inactive_entry():
    cfg = fixture()
    cfg["marks"][SIGNAL_1][0]["active"] = "0"
    assert_expected(cfg, two_expected(no_fill("STOP")))


def inactive_sale():
    cfg = fixture()
    cfg["marks"][SIGNAL_1][0]["active"] = "0"
    cfg["orders"][0].update(signed_order="-4", order_limit_usd="9.51")
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "9.60"
    assert_expected(cfg, two_expected(success(qty="-4", price="9.60")))


def holding_case(value, quantity, expected_status):
    cfg = fixture()
    cfg["orders"][0].update(held_at_signal=value, signed_order=quantity,
                             order_limit_usd="9.51" if quantity.startswith("-") else "10.51")
    assert_expected(cfg, two_expected(no_fill(expected_status)))


def duplicate_case(kind):
    cfg = fixture()
    if kind == "orders":
        cfg["orders"].insert(1, copy.deepcopy(cfg["orders"][0]))
    else:
        cfg[kind][SIGNAL_1].append(copy.deepcopy(cfg[kind][SIGNAL_1][0]))
    assert_expected(cfg, two_expected(no_fill("STOP")))


def price_unknown_case(mutation):
    cfg = fixture()
    if mutation == "missing":
        cfg["closes"][SIGNAL_1].pop(0)
    elif mutation == "blank":
        cfg["closes"][SIGNAL_1][0]["close_usd"] = ""
    elif mutation == "status_blank":
        cfg["closes"][SIGNAL_1][0]["status"] = ""
    elif mutation == "status_unverified":
        cfg["closes"][SIGNAL_1][0]["status"] = "unverified"
    assert_expected(cfg, two_expected(no_fill("UNKNOWN")))


def invalid_close(value):
    cfg = fixture()
    cfg["closes"][SIGNAL_1][0]["close_usd"] = value
    assert_expected(cfg, two_expected(no_fill("STOP")))


def order_invalid(field, value):
    cfg = fixture()
    cfg["orders"][0][field] = value
    assert_expected(cfg, two_expected(no_fill("STOP")))


def mark_invalid(field, value):
    cfg = fixture()
    cfg["marks"][SIGNAL_1][0][field] = value
    assert_expected(cfg, two_expected(no_fill("STOP")))


def next_session_conflict():
    cfg = fixture()
    cfg["orders"][0]["execution"] = "2020-01-03"
    identity = key(cfg["orders"][0])
    assert_expected(cfg, {identity: no_fill("STOP"), key(order(SEC_2)): success()})


def missing_mark():
    cfg = fixture()
    cfg["marks"][SIGNAL_1].pop(0)
    assert_expected(cfg, two_expected(no_fill("UNKNOWN")))


def new_issue_before_admission():
    cfg = fixture()
    cfg["marks"][SIGNAL_1].pop(0)
    cfg["closes"][SIGNAL_1].pop(0)
    second = order(SEC_1, SIGNAL_2, EXEC_2)
    cfg["orders"].append(second)
    cfg["marks"][SIGNAL_2].append(mark(SEC_1, SIGNAL_2, EXEC_2))
    cfg["closes"][SIGNAL_2].append(close(SEC_1, EXEC_2))
    expected = two_expected(no_fill("UNKNOWN"))
    expected[key(second)] = success()
    assert_expected(cfg, expected)


def missing_future_snapshot_keeps_earlier():
    cfg = fixture()
    second = order(SEC_1, SIGNAL_2, EXEC_2)
    cfg["orders"].append(second)
    cfg["missing_files"].add(f"market/{SIGNAL_2}/closes.csv")
    cfg["marks"][SIGNAL_2].append(mark(SEC_1, SIGNAL_2, EXEC_2))
    expected = two_expected(success())
    expected[key(second)] = no_fill("UNKNOWN")
    assert_expected(cfg, expected)


def later_data_independence():
    cfg = fixture()
    second = order(SEC_1, SIGNAL_2, EXEC_2)
    cfg["orders"].append(second)
    cfg["marks"][SIGNAL_2].append(mark(SEC_1, SIGNAL_2, EXEC_2))
    cfg["closes"][SIGNAL_2].append(close(SEC_1, EXEC_2))
    cfg["closes"][SIGNAL_1].append(close(SEC_1, "2020-01-03", close_usd="10.25"))
    old_fills, old_diag = assert_expected(cfg, {**two_expected(success()), key(second): success()})
    cfg["closes"][SIGNAL_2][0]["close_usd"] = "20"
    cfg["closes"][SIGNAL_1][-1]["close_usd"] = "100000"
    new_fills, new_diag = assert_expected(cfg, {**two_expected(success()), key(second): refusal("20")})
    for identity in two_expected(success()):
        require(old_fills[identity] == new_fills[identity], f"{identity}: будущее изменило исполнение")
        require(old_diag[identity] == new_diag[identity], f"{identity}: будущее изменило диагностику")


def decoy_archive_does_not_change_result():
    cfg = fixture()
    before = assert_expected(cfg, two_expected(success()))
    cfg["decoy"] = True
    after = assert_expected(cfg, two_expected(success()))
    require(before == after, "синтетический архив-приманка изменил вывод")


def changed_input_changes_decision():
    cfg = fixture()
    before, _ = assert_expected(cfg, two_expected(success()))
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "10.52"
    after, _ = assert_expected(cfg, two_expected(refusal("10.52")))
    require(before[key(order())]["archived_fill"] != after[key(order())]["archived_fill"],
            "подмена условной цены не изменила решение")
    require(before[key(order(SEC_2))] == after[key(order(SEC_2))],
            "подмена одного выпуска изменила независимый выпуск")


def rational_price_and_rounding():
    cfg = fixture()
    cfg["orders"][0].update(signal_mark_usd="12/5", order_limit_usd="63/25", signed_order="7")
    cfg["marks"][SIGNAL_1][0]["mark_usd"] = "12/5"
    cfg["closes"][SIGNAL_1][0]["close_usd"] = "63/25"
    assert_expected(cfg, two_expected(success(qty="7", price="63/25")))


def integer_above_float_precision():
    cfg = fixture()
    large = "9007199254740993"
    cfg["orders"][0].update(held_at_signal=large, signed_order=large)
    assert_expected(cfg, two_expected(success(qty=large)))


def existing_output_is_safe():
    invoke(fixture(), existing_output=True)


def malformed_market_case(stem, kind):
    cfg = fixture()
    second = order(SEC_1, SIGNAL_2, EXEC_2)
    cfg["orders"].append(second)
    cfg["marks"][SIGNAL_2].append(mark(SEC_1, SIGNAL_2, EXEC_2))
    cfg["closes"][SIGNAL_2].append(close(SEC_1, EXEC_2))
    if stem == "closes":
        header = ",".join(CLOSE_FIELDS) + "\n"
        prefix = EXEC_1 + "," + SEC_1 + ","
        raw = ((header + prefix + '\"10.50\n').encode("utf-8") if kind == "csv"
               else (header + prefix).encode("utf-8") + b"\xff," + CONDITIONAL.encode("utf-8") + b"\n")
    else:
        header = ",".join(MARK_FIELDS) + "\n"
        prefix = SIGNAL_1 + "," + SEC_1 + ",1," + SIGNAL_1 + "T23:00:00+00:00," + EXEC_1 + ","
        raw = ((header + prefix + '\"10.01\n').encode("utf-8") if kind == "csv"
               else (header + prefix).encode("utf-8") + b"\xff\n")
    cfg["raw_files"][f"market/{SIGNAL_1}/{stem}.csv"] = raw
    code, fills, diag, text = invoke(cfg)
    require(code != 0, f"поврежденный {stem}.csv принят: {text}")
    other = key(second)
    require(other in diag and diag[other]["status"] == "CONDITIONAL_FULL", "независимый сигнал потерян")
    require(other in fills and Fraction(fills[other]["archived_fill"]) == 10,
            "независимое исполнение потеряно")
    for identity in two_expected(success()):
        require(identity in diag and diag[identity]["status"] in ("STOP", "UNKNOWN"),
                f"нет STOP/UNKNOWN для поврежденного ключа {identity}")
        require(identity not in fills or fills[identity]["archived_fill"] == "",
                f"поврежденный ключ {identity} исполнен")


def malformed_orders_case(kind):
    cfg = fixture()
    header = ",".join(ORDER_FIELDS) + "\n"
    first = ",".join(cfg["orders"][0][field] for field in ORDER_FIELDS) + "\n"
    prefix = ",".join(("H", SIGNAL_1, EXEC_1, SEC_2, "10", "10", "10.01")) + ","
    raw = ((header + first + prefix + '\"10.51\n').encode("utf-8") if kind == "csv"
           else (header + first + prefix).encode("utf-8") + b"\xff\n")
    cfg["raw_files"]["archive_orders.csv"] = raw
    with tempfile.TemporaryDirectory(prefix="r21_terra_a_bad_orders_") as root_name:
        root = Path(root_name)
        inputs, output = root / "input", root / "output"
        materialize(cfg, inputs)
        proc = subprocess.run([sys.executable, "-I", "-B", str(RUN), str(inputs), str(output)],
                              capture_output=True, text=True, timeout=15)
        diagnostic = proc.stdout + proc.stderr
        require(proc.returncode != 0, "поврежденная таблица заявок принята")
        require("STOP" in diagnostic or "UNKNOWN" in diagnostic, "нет STOP/UNKNOWN для поврежденной таблицы")
        require("Traceback (most recent call last)" not in diagnostic, "неконтролируемое исключение")
        fills = output / "fills.csv"
        if fills.is_file():
            require(not read_table(fills, FILL_FIELDS), "созданы сделки из недостоверного источника заявок")


def malformed_keyed_row_case(stem, kind):
    cfg = fixture()
    if stem == "orders":
        path, fields, rows = "archive_orders.csv", ORDER_FIELDS, cfg["orders"]
    elif stem == "marks":
        path, fields, rows = f"market/{SIGNAL_1}/marks.csv", MARK_FIELDS, cfg["marks"][SIGNAL_1]
    else:
        path, fields, rows = f"market/{SIGNAL_1}/closes.csv", CLOSE_FIELDS, cfg["closes"][SIGNAL_1]
    first = [rows[0][field] for field in fields]
    second = [rows[1][field] for field in fields]
    if kind == "missing":
        first = first[:-1]
    else:
        first.append("EXTRA")
    raw = "\n".join((",".join(fields), ",".join(first), ",".join(second))) + "\n"
    cfg["raw_files"][path] = raw.encode("utf-8")
    assert_expected(cfg, two_expected(no_fill("STOP")))


def later_mark_same_security(has_early):
    cfg = fixture()
    if not has_early:
        cfg["marks"][SIGNAL_1].pop(0)
    cfg["marks"][SIGNAL_1].append(mark(SEC_1, SIGNAL_2, EXEC_2, mark_usd="17"))
    expected = success() if has_early else no_fill("UNKNOWN")
    assert_expected(cfg, two_expected(expected))


def main():
    run_test("buy_limit_boundary_inclusive", first_boundary_cases)
    run_test("buy_beyond_limit_explicit_rejection", first_over_limit)
    run_test("sale_limit_boundary_inclusive", sell_boundary_cases)
    run_test("sale_beyond_limit_explicit_rejection", sell_below_limit)
    run_test("inactive_entry_stop_preserves_other", inactive_entry)
    run_test("inactive_existing_position_exit_allowed", inactive_sale)
    run_test("negative_holding_stop", lambda: holding_case("-1", "10", "STOP"))
    run_test("sale_exceeds_available_stop", lambda: holding_case("3", "-4", "STOP"))
    for kind in ("orders", "marks", "closes"):
        run_test("duplicate_" + kind + "_preserves_other", lambda kind=kind: duplicate_case(kind))
    for mutation in ("missing", "blank", "status_blank", "status_unverified"):
        run_test("price_" + mutation + "_unknown_preserves_other", lambda mutation=mutation: price_unknown_case(mutation))
    for value, label in (("NaN", "nan"), ("-1", "negative"), ("0", "zero"), ("1/0", "division_zero")):
        run_test("invalid_close_" + label + "_stop", lambda value=value: invalid_close(value))
    for field, value, label in (("signed_order", "0", "zero_order"),
                                ("signed_order", "3/2", "fractional_order"),
                                ("held_at_signal", "1/2", "fractional_holding"),
                                ("signal_mark_usd", "10.02", "mark_disagreement"),
                                ("order_limit_usd", "10.52", "wrong_limit")):
        run_test(label + "_stop", lambda field=field, value=value: order_invalid(field, value))
    for field, value, label in (("signal_at_utc", "2019-12-31T22:59:59+00:00", "wrong_utc_time"),
                                ("next_session", "2020-01-03", "wrong_market_next_session"),
                                ("active", "maybe", "invalid_active"),
                                ("mark_usd", "NaN", "invalid_mark")):
        run_test(label + "_stop", lambda field=field, value=value: mark_invalid(field, value))
    run_test("order_not_next_session_stop", next_session_conflict)
    run_test("later_mark_same_security_ignored_when_early_exists", lambda: later_mark_same_security(True))
    run_test("later_mark_does_not_replace_missing_early_mark", lambda: later_mark_same_security(False))
    run_test("missing_signal_mark_unknown", missing_mark)
    run_test("new_issue_before_admission_unknown", new_issue_before_admission)
    run_test("missing_later_snapshot_preserves_earlier", missing_future_snapshot_keeps_earlier)
    run_test("later_market_and_close_independence", later_data_independence)
    run_test("synthetic_archive_decoy_ignored", decoy_archive_does_not_change_result)
    run_test("changed_input_changes_only_affected_key", changed_input_changes_decision)
    run_test("rational_prices_and_exact_rounding", rational_price_and_rounding)
    run_test("integer_above_float_precision", integer_above_float_precision)
    for stem in ("marks", "closes"):
        for kind in ("csv", "utf8"):
            run_test("malformed_" + stem + "_" + kind + "_preserves_other_signal",
                     lambda stem=stem, kind=kind: malformed_market_case(stem, kind))
    for kind in ("csv", "utf8"):
        run_test("malformed_orders_" + kind + "_stops_all", lambda kind=kind: malformed_orders_case(kind))
    for stem in ("orders", "marks", "closes"):
        for kind in ("missing", "extra"):
            run_test("malformed_keyed_" + stem + "_" + kind + "_preserves_other",
                     lambda stem=stem, kind=kind: malformed_keyed_row_case(stem, kind))
    run_test("existing_output_not_overwritten", existing_output_is_safe)
    if FAILURES:
        print("FAILURES:", ", ".join(FAILURES))
        return 1
    print("ALL SYNTHETIC TESTS: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())

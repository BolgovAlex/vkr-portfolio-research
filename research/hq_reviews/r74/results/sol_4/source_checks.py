"""Изолированная стыковка R59 и project только на вымышленных ценах"""

import json
import sys
from contextlib import contextmanager
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location

from adapter import KEY_FIELDS, process


SOURCE = "research/hq_reviews/r59/results/sol_4/adapter.py"
SOURCE_PIN = "85da3150f6c46f362118f9058db46327850c1807e70b2efc1a7cc953fc384415"
ISSUE = "SYNTHETIC.ONE"
SIGNAL = "2030-01-03"
DAY = "2030-01-04"


@contextmanager
def source_module(path):
    if sha256(path.read_bytes()).hexdigest() != SOURCE_PIN:
        raise ValueError("Исходник R59 расходится с ревизией выдачи")
    name = "r74_sol4_nominal_receiver"
    spec = spec_from_file_location(name, path)
    if spec is None or spec.loader is None:
        raise ImportError("Недоступен закрепленный приемник R59")
    module = module_from_spec(spec)
    previous = sys.modules.get(name)
    sys.modules[name] = module
    try:
        spec.loader.exec_module(module)
        yield module
    finally:
        if previous is None:
            sys.modules.pop(name, None)
        else:
            sys.modules[name] = previous


def digest(row):
    canonical = json.dumps(row, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return sha256(canonical.encode("utf-8")).hexdigest()


def raw_mark():
    return {
        "signal": SIGNAL,
        "security_id": ISSUE,
        "active": "1",
        "nominal_mark_admitted": "1",
        "admission": "CONDITIONAL",
        "mark_status": "conditional_nominal_close",
        "mark_usd": "2.00",
    }


def raw_quote(source="2.00", admitted="2.00", status="OK"):
    return {
        "signal": SIGNAL, "date": DAY, "security_id": ISSUE, "admissible": status,
        "source_rows": "1", "source_status": "conditional_nominal_vendor_close",
        "source_close_usd": source, "admissible_close_usd": admitted,
        "share_factor_from_anchor": "1", "cash_failure": "false", "basis_failure": "false",
        "unit": "USD", "reason": "SYNTHETIC_PRICE_MISSING" if status == "UNKNOWN" else "",
    }


def projection(phase, status="OK"):
    prices = ("200", "240", "200", "180") if status == "OK" else ("", "", "", "")
    return {
        "phase": phase, "signal": SIGNAL, "date": SIGNAL if phase == "signal" else DAY,
        "security_id": ISSUE, "status": status, "source_cents": prices[0],
        "m0_cents": prices[1], "m1_cents": prices[2], "m2_cents": prices[3],
    }


def request_for(row, nominal, regime="0", scale="6/5"):
    return {
        "op": "project", **{field: row[field] for field in KEY_FIELDS},
        "row": dict(row), "nominal_cents": nominal, "regime": regime, "scale": scale,
    }


def accept_nominal(legacy, phase, raw):
    """Достает целые центы из проверяющих функций, которые принимают только ценовые строки"""
    universe = {ISSUE: {"active": "1"}}
    if phase == "signal":
        prepared = legacy.prepare_marks({"marks": [raw]}, universe, SIGNAL, False)
        copy, = prepared["marks"]
        known = legacy.cents(copy["mark_usd"], ISSUE) if copy["nominal_mark_admitted"] == "1" else None
    else:
        source = "closes" if phase == "close" else "execution"
        copies, admitted, _ = legacy.prepare_quote_slice({source: [raw]}, universe, source, SIGNAL, DAY, False)
        copy, = copies
        known = admitted.get(ISSUE)
    if copy != raw:
        raise ArithmeticError("Номинальная проверка вернула модифицированную строку")
    return known


def result_row(case, phase, raw, before, source, request, response):
    after = digest(raw)
    if before != after:
        raise ArithmeticError(f"Исходная строка изменилась в вымышленном опыте {case}")
    return {
        "scope": "SYNTHETIC_ONLY",
        "case": case,
        "phase": phase,
        "source_version_sha256": SOURCE_PIN,
        "raw_sha256_before": before,
        "raw_sha256_after": after,
        "raw_source_close_usd": raw.get("source_close_usd"),
        "raw_admissible_close_usd": raw.get("admissible_close_usd"),
        "raw_mark_usd": raw.get("mark_usd"),
        "source_status": source["status"],
        "source_reason": source.get("reason"),
        "admitted_nominal_cents": source.get("cents"),
        "project_nominal_cents": request["nominal_cents"] if request is not None else None,
        "requested_scale": request["scale"] if request is not None else None,
        "project_stage": response["status"] if response is not None else "NOT_REACHED",
        "project_reason": response.get("reason") if response is not None else None,
        "out_cents": response.get("cents") if response is not None else None,
        "consumer_quote_usd": response.get("quote_usd") if response is not None else None,
    }


def check_original(legacy, case, phase, raw, row):
    before = digest(raw)
    try:
        nominal = accept_nominal(legacy, phase, raw)
    except legacy.InputIssue as issue:
        return result_row(case, phase, raw, before, {"status": issue.status, "reason": issue.reason}, None, None)
    request = request_for(row, nominal)
    response = process(request)
    source = {"status": "OK" if nominal is not None else "UNKNOWN", "cents": nominal}
    return result_row(case, phase, raw, before, source, request, response)


def synthetic_checks(path):
    rows = []
    example = {"request": request_for(projection("close"), 200)}
    example["response"] = process(example["request"])
    with source_module(path) as legacy:
        for phase in ("signal", "close", "execution"):
            raw = raw_mark() if phase == "signal" else raw_quote()
            row = check_original(legacy, f"VERIFIED_{phase.upper()}", phase, raw, projection(phase))
            if (row["source_status"], row["project_stage"], row["out_cents"]) != ("OK", "OK", 240):
                raise ArithmeticError(f"Не совпала вымышленная цепочка приема {phase}")
            rows.append(row)

        conflict = check_original(
            legacy, "SOURCE_PAIR_CONFLICT", "close", raw_quote(admitted="2.40"), projection("close")
        )
        if (conflict["source_status"], conflict["source_reason"], conflict["project_stage"]) != (
            "STOP", "CLOSE_VALUE_CONFLICT", "NOT_REACHED"
        ):
            raise ArithmeticError("Поправка скрыла противоречие исходной пары")
        rows.append(conflict)

        missing = check_original(
            legacy, "SOURCE_UNKNOWN", "close", raw_quote("", "", "UNKNOWN"), projection("close", "UNKNOWN")
        )
        if (missing["project_stage"], missing["out_cents"]) != ("UNKNOWN", None):
            raise ArithmeticError("Вымышленный пропуск был подменен ценой")
        rows.append(missing)

        raw = raw_quote()
        before = digest(raw)
        nominal = accept_nominal(legacy, "close", raw)
        source = {"status": "OK", "cents": nominal}
        once = example["response"]["cents"]
        altered = (
            ("PROJECTED_PRICE_AS_NOMINAL", request_for(projection("close"), once), "NOMINAL_CENTS_CONFLICT"),
            ("DOUBLE_TRANSFORMED_PROJECTION",
             request_for({**projection("close"), "m0_cents": "288"}, nominal), "DERIVED_PRICE_CONFLICT"),
        )
        for name, request, expected in altered:
            response = process(request)
            if response != {"status": "STOP", "reason": expected}:
                raise ArithmeticError(f"Неверная производная прошла проверку {name}")
            rows.append(result_row(name, "close", raw, before, source, request, response))

        coincidence = {**projection("close"), "m0_cents": "200"}
        request = request_for(coincidence, nominal, scale="1001/1000")
        response = process(request)
        if response != {"status": "OK", "nominal_cents": 200, "cents": 200, "quote_usd": "2.00"}:
            raise ArithmeticError("Нарушена точная проверка численного совпадения")
        rows.append(result_row("SAME_CENTS_NONUNIT_SCALE", "close", raw, before, source, request, response))

    return {"summary": {
        "cases": len(rows),
        "nominal_source_stops": sum(row["source_status"] == "STOP" for row in rows),
        "projection_stops": sum(row["project_stage"] == "STOP" for row in rows),
        "unknown": sum(row["project_stage"] == "UNKNOWN" for row in rows),
        "source_unchanged": all(row["raw_sha256_before"] == row["raw_sha256_after"] for row in rows),
    }, "rows": {"synthetic_source_checks.csv": rows}, "example": example}

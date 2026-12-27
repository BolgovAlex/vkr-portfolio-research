"""Повторяет статическую диагностику и вымышленные закрытия R81"""

import argparse
import csv
import io
import json
import sys
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path


if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from adapter import CENT_MICRO, FEE_BP, MODELS, OUTSIDE, calendar_index, process, sale_timeline


BASE_SHA = "d887d4f0f6c96e9dda334298c8bf450bb206435c"
CYCLE = "research/hq_reviews/r81"
MANIFEST = f"{CYCLE}/sol_4.sha256"
MANIFEST_SHA = "cc32238c2e685440ec2c8c1865c1ec832d62b241ec209d5d05c3c7d2e499741b"
OLD_ADAPTER = "research/hq_reviews/r58/results/sol_4/adapter.py"
CALENDAR = "research/hq_reviews/r80/panel/calendar.csv"
SCHEDULE = f"{CYCLE}/shared/schedule.csv"
ARTIFICIAL = f"{CYCLE}/shared/artificial.json"
YEARS = ("2019", "2020", "2021")
CLOSES = {y: f"research/hq_reviews/r80/panel/closes_{y}.csv" for y in YEARS}
INPUTS = (OLD_ADAPTER, CALENDAR, SCHEDULE, ARTIFICIAL, *CLOSES.values(), f"{CYCLE}/HQ_REVIEW_R81.md",
          f"{CYCLE}/CONTRACT.md", f"{CYCLE}/ADAPTER_PROTOCOL.md", f"{CYCLE}/ADAPTER_ADMISSION.md", f"{CYCLE}/sol_4-paths.txt")


def read_inputs(repo):
    manifest_path = repo / MANIFEST
    if not manifest_path.is_file():
        raise ValueError(f"Нет закрепленного входа {MANIFEST}")
    manifest = manifest_path.read_bytes()
    if sha256(manifest).hexdigest() != MANIFEST_SHA:
        raise ValueError("Изменилась опись Sol 4 R81")
    checks = {}
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split(maxsplit=1)
        if name in checks:
            raise ValueError(f"Повтор пути в описи {name}")
        checks[name] = digest
    data = {}
    for name in INPUTS:
        path = repo / name
        if not path.is_file():
            raise ValueError(f"Нет закрепленного входа {name}")
        raw = path.read_bytes()
        if sha256(raw).hexdigest() != checks.get(name):
            raise ValueError(f"Неверная версия входа {name}")
        data[name] = raw
    return data, {MANIFEST: MANIFEST_SHA, **{name: checks[name] for name in INPUTS}}


def table(raw):
    return list(csv.DictReader(io.StringIO(raw.decode("utf-8"))))


def orders_for_example(case):
    """Задает только две ручные заявки из учебного пакета штаба"""
    if case["label"] != "SYNTHETIC":
        raise ValueError("Счет примера должен быть искусственным")
    stock = case["account"]["stock"]
    active = case["document"]["ids"]
    buy = active[0]
    price = case["marks_cents"][buy]
    upper = 105 * price // 100
    held = stock.get(buy, 0)
    goal = case["targets"][buy]["shares"]
    old = set(stock) - set(active)
    if not old:
        return [{"security_id": buy, "held": held, "change": goal - held, "limit_cents": upper, "required_exit": False}]
    if len(old) != 1 or goal - held != 10:
        raise ValueError("Разошлось исходное учебное состояние")
    issue = next(iter(old))
    lower = (95 * case["marks_cents"][issue] + 99) // 100
    unit_reserve = (CENT_MICRO + FEE_BP) * upper
    if not 9 * unit_reserve <= case["account"]["cash_micro"] < 10 * unit_reserve:
        raise ValueError("Не подтверждается ручная отсечка покупки до 9 акций")
    return [{"security_id": buy, "held": held, "change": 9, "limit_cents": upper, "required_exit": False},
            {"security_id": issue, "held": stock[issue], "change": -stock[issue], "limit_cents": lower, "required_exit": True}]


def synthetic_requests(cases, calendars):
    for case_number, case in enumerate(cases, 1):
        for model in MODELS:
            request = {"op": "close", "model": model, "year": case["year"], "signal": case["signal"], "date": case["date"],
                       "synthetic": True, "account": {**deepcopy(case["account"]), "model": model},
                       "calendar": calendars[case["year"]], "orders": orders_for_example(case),
                       "prices_cents": dict(case["prices_cents"])}
            yield case_number, model, request


def legacy_module(path):
    spec = spec_from_file_location("r81_pinned_r58_sol4", path)
    if spec is None or spec.loader is None:
        raise ValueError("Не удалось загрузить штатный адаптер исполнения R58")
    legacy = module_from_spec(spec)
    spec.loader.exec_module(legacy)
    return legacy


def legacy_row(signal, day, issue, cents):
    value = f"{cents // 100}.{cents % 100:02d}"
    return {"signal": signal, "date": day, "security_id": issue, "unit": "USD", "source_rows": "1",
            "source_status": "conditional_nominal_vendor_close", "share_factor_from_anchor": "1",
            "cash_failure": "false", "basis_failure": "false", "admissible": "OK", "reason": "",
            "source_close_usd": value, "admissible_close_usd": value}


def compare_legacy(legacy, request, response):
    scope = calendar_index(request["year"], request["calendar"])
    signal, day = request["signal"], request["date"]
    rows = {issue: legacy_row(signal, day, issue, cents) for issue, cents in response["prices_cents"].items()}
    timeline = sale_timeline(scope, day)
    settle = {"sale_date": day, "settlement_t_plus_2": timeline["settlement_date"],
              "first_open_strictly_after": timeline["release"]}
    old = legacy.process({"op": "close", "model": request["model"], "signal": signal, "date": day,
                          "days": list(scope["trading"]), "account": deepcopy(request["account"]),
                          "orders": deepcopy(request["orders"]), "closes": list(rows.values()),
                          "execution": [rows[row["security_id"]] for row in request["orders"]], "settlement": [settle]})
    return all(old.get(key) == value for key, value in response.items())


def example_outputs(repo, cases, calendars):
    examples, comparisons = [], []
    legacy = legacy_module(repo / OLD_ADAPTER)
    for number, model, request in synthetic_requests(cases, calendars):
        snapshot = deepcopy(request)
        response = process(request)
        if response["status"] != "OK" or request != snapshot or not compare_legacy(legacy, request, response):
            raise ValueError(f"Пример R81 расходится с R58 {number}/{model}")
        examples.append({"case": number, "model": model, "op": "close", "request": request, "response": response})
        comparisons.append({"case": number, "model": model, "date": request["date"], "matched_r58": True})
    return examples, comparisons


def synthetic_year_boundary(calendars, day="2020-12-28"):
    """Вымышленный поздний сигнал на разрешенных датах календаря"""
    year = day[:4]
    calendar = [dict(row) for row in calendars[year]]
    scope = calendar_index(year, calendar)
    signal = scope["trading"][scope["trading"].index(day) - 1]
    next(row for row in calendar if row["date"] == signal)["signal"] = "1"
    issue = "CUSIP.ZZ0000017"
    account = {"model": "M", "date": signal, "cash_micro": 0, "nav_micro": 100_000_000,
               "stock": {issue: 10}, "marks_cents": {issue: 1000}, "rights": [], "unsettled": []}
    return {"op": "close", "model": "M", "synthetic": True, "year": year, "signal": signal, "date": day,
            "calendar": calendar, "account": account, "prices_cents": {issue: 950},
            "orders": [{"security_id": issue, "held": 10, "change": -10, "limit_cents": 950, "required_exit": True}]}


def validation_examples(examples, cases, calendars):
    first, mixed = (next(row["request"] for row in examples if row["case"] == case and row["model"] == "H") for case in (1, 2))
    buy, sell = mixed["orders"]
    buy_issue, sell_issue = buy["security_id"], sell["security_id"]
    prices = mixed["prices_cents"]
    lower = sell["limit_cents"]
    only_buy = dict(mixed, orders=[buy])
    missing = {issue: value for issue, value in prices.items() if issue != sell_issue}
    invalid_calendar = [dict(row) for row in mixed["calendar"]]
    invalid_calendar[5]["year"] = "2020"
    start_2020 = dict(first, year="2020", signal="2019-12-31", date="2020-01-02", calendar=calendars["2020"],
                      account=dict(first["account"], date="2019-12-31"))
    initial_2021 = dict(first["account"], date="2020-12-31")
    start_2021 = dict(first, year="2021", signal="2020-12-31", date="2021-01-04", calendar=calendars["2021"],
                      account=initial_2021)
    checks = {
        "buy_next_tick": (dict(mixed, prices_cents={**prices, buy_issue: buy["limit_cents"] + 1}), "OK", None),
        "sell_at_limit": (dict(mixed, prices_cents={**prices, sell_issue: lower}), "OK", None),
        "mandatory_exit_refusal": (dict(mixed, prices_cents={**prices, sell_issue: lower - 1}), "OK", None),
        "absent_price_of_held_without_own_order": (dict(only_buy, prices_cents=missing), "UNKNOWN", "CLOSE_PRICE_MISSING"),
        "absent_price_with_orders": (dict(mixed, prices_cents=missing), "UNKNOWN", "CLOSE_PRICE_MISSING"),
        "sell_above_holdings": (dict(mixed, orders=[buy, dict(sell, change=-11)]), "STOP", "ZERO_ORDER_OR_SELL_ABOVE_HOLDING"),
        "invalid_nav": (dict(mixed, account=dict(mixed["account"], nav_micro=1)), "STOP", "ACCOUNT_BALANCE_MISMATCH"),
        "duplicate_order": (dict(mixed, orders=[buy, sell, buy]), "STOP", "DUPLICATE_ORDER"),
        "future_signal": (dict(mixed, signal=mixed["date"]), "STOP", "STALE_OR_FUTURE_SIGNAL"),
        "stale_signal": (dict(mixed, signal=first["signal"]), "STOP", "STALE_OR_FUTURE_SIGNAL"),
        "later_session_orders": (dict(mixed, date="2019-02-04", account=dict(mixed["account"], date=mixed["date"])),
                                  "STOP", "ORDERS_OUTSIDE_FIRST_SESSION"),
        "mixed_calendar": (dict(mixed, calendar=invalid_calendar), "STOP", "Неверная схема или год календарной строки"),
        "future_quote_payload": (dict(mixed, future_prices_cents={buy_issue: 1}), "STOP", "UNEXPECTED_REQUEST_FIELD"),
        "current_proceeds_cannot_fund_buy": (dict(mixed, orders=[dict(buy, change=10), sell]), "STOP", "INSUFFICIENT_SIGNAL_CASH"),
        "synthetic_guard": (dict(first, synthetic=False), "STOP", "SYNTHETIC_INPUT_REQUIRED"),
        "late_sale_T2_inside_release_outside": (synthetic_year_boundary(calendars), "OK", None),
        "late_sale_T2_outside": (synthetic_year_boundary(calendars, "2020-12-30"), "OK", None),
        "separate_2020_initial_account": (start_2020, "OK", None),
        "separate_2021_initial_account": (start_2021, "OK", None),
        "bad_2021_initial_account": (dict(start_2021, account=dict(initial_2021, cash_micro=0, nav_micro=0)),
                                     "STOP", "INVALID_INITIAL_ACCOUNT"),
        "no_account_transfer_over_new_year": (dict(start_2021, account=dict(initial_2021, date="2020-12-30")),
                                               "STOP", "EXPECTED_PREVIOUS_CLOSE_OF_OWN_BOOK"),
    }
    result = {}
    for name, (request, expected, reason) in checks.items():
        response = process(request)
        if response["status"] != expected or (reason and response["issues"][0]["reason"] != reason):
            raise ValueError(f"Не совпала контрольная проба {name} {response}")
        row = {"year": request["year"], "signal": request["signal"], "date": request["date"], "response": response}
        if name in ("late_sale_T2_inside_release_outside", "late_sale_T2_outside"):
            row["synthetic_signal_added"] = True
            row["timeline"] = sale_timeline(calendar_index(request["year"], request["calendar"]), request["date"])
            if response["fills"][0]["release"] != OUTSIDE:
                raise ValueError(f"Выручка за границей получила дату внутри старта {name}")
        result[name] = row
    if result["buy_next_tick"]["response"]["fills"][0]["filled"] != 0:
        raise ValueError("Покупка за лимитом неправомерно прошла")
    if result["sell_at_limit"]["response"]["fills"][1]["filled"] != -10:
        raise ValueError("Продажа на лимите неправомерно отклонена")
    mandatory = result["mandatory_exit_refusal"]["response"]["fills"][1]
    if not mandatory["required_exit"] or mandatory["filled"] or mandatory["fee_micro"] or mandatory["release"] is not None:
        raise ValueError("Неверно обработан отказ обязательного выхода")
    _, _, no_future = next(synthetic_requests(cases[:1], calendars))
    isolated = process(no_future)
    if isolated != examples[0]["response"]:
        raise ValueError("Выход изменился без последующего примера")
    result["known_calendar_without_future_quotes"] = {"case": 1, "model": "H", "response": isolated}
    return result


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False, sort_keys=True, default=fraction_json) + "\n",
                    encoding="utf-8")


def fraction_json(value):
    if not isinstance(value, Fraction):
        raise TypeError(f"Неожиданный тип результата {type(value).__name__}")
    return str(value)


def write_csv(path, rows):
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def analyze(repo):
    from static import static_analysis

    data, hashes = read_inputs(repo)
    calendar = table(data[CALENDAR])
    by_year = {year: table(data[name]) for year, name in CLOSES.items()}
    static = static_analysis(calendar, by_year, table(data[SCHEDULE]))
    calendars = {year: [row for row in calendar if row["year"] == year] for year in YEARS}
    cases = json.loads(data[ARTIFICIAL])
    examples, comparisons = example_outputs(repo, cases, calendars)
    probes = validation_examples(examples, cases, calendars)
    summary = {"base_sha": BASE_SHA, "inputs_sha256": hashes, "static": static["summary"],
               "synthetic_examples": len(examples), "r58_agreement": comparisons,
               "probe_statuses": {name: case["response"]["status"] for name, case in probes.items()},
               "new_trading": "STOP", "market_execution": "UNKNOWN", "observed_slippage": "UNKNOWN",
               "actual_cash_available": "UNKNOWN"}
    return summary, examples, probes, static["rows"]


def generate(repo, target):
    from section import render

    try:
        summary, examples, probes, tables = analyze(repo)
    except (ValueError, KeyError) as error:
        target.mkdir(parents=True, exist_ok=True)
        write_json(target / "summary.json", {"base_sha": BASE_SHA, "input_status": "STOP",
                   "dependent_results": "UNKNOWN", "reason": str(error)})
        raise
    target.mkdir(parents=True, exist_ok=True)
    for name, rows in tables.items():
        write_csv(target / name, rows)
    write_json(target / "summary.json", summary)
    write_json(target / "examples.json", examples)
    write_json(target / "probes.json", probes)
    (target / "section.md").write_text(render(summary, examples, probes), encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    generate(args.repo.resolve(), args.output.resolve())


if __name__ == "__main__":
    main()

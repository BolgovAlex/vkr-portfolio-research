"""Датированные фрагменты R87 из проверенных производных таблиц"""

import csv
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from ledger import KEY, METHODS, SHARES, YEARS, Refusal, amount, fragment, iso, minimum_rate, need, right_calendar, sign


SOURCE = "02c751ef5fe7051a118a6eb96872096a91879f84"
R82 = Path("research/hq_reviews/r82/shared")
R86 = Path("research/hq_reviews/r86")
R87 = Path("research/hq_reviews/r87")

POSITION_FIELDS = (*KEY, "opening_usd", "stock_usd", "right_usd", "total_usd", "change_usd")
THRESHOLD_FIELDS = (*KEY, "method", "price_cents", "break_even_usd")


@dataclass(frozen=True)
class Case:
    key: tuple[str, str, str, str]
    prices: dict[str, Fraction | None]
    approved_cents: Fraction | None
    rate_usd: Fraction | None
    price_status: str
    event_status: str
    event_result: str
    payment_scope: str


def verify_inputs(root):
    hashes = {}
    manifest = root / R87 / "sol_2.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        path = root / file
        need(path.is_file(), file, "Закрепленная проекция отсутствует", "UNKNOWN")
        need(sha256(path.read_bytes()).hexdigest() == expected,
             file, "Проекция расходится с SHA-256 описи")
        hashes[file] = expected
    return hashes


def read_rows(root, path):
    with (root / path).open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        rows = list(reader)
        label = path.as_posix()
        need(reader.fieldnames and len(set(reader.fieldnames)) == len(reader.fieldnames)
             and all(None not in row and None not in row.values() for row in rows),
             label, "Структура CSV нарушена")
        return rows


def key_for(row):
    values = tuple(row[name] for name in KEY)
    year, signal, event_date, code = values
    label = "/".join(values)
    need(year in YEARS and code and code == code.strip(), label, "Неверный год или код выпуска")
    first = iso(signal, label)
    event = iso(event_date, label)
    need(f"{int(year)-1}-12-31" <= signal and first < event and event.year == int(year),
         label, "Дата вне окна своего старта")
    return values


def index(rows, *, with_kind=False):
    indexed = {}
    for row in rows:
        key = key_for(row)
        if with_kind:
            key = (*key, row["kind"])
        need(key not in indexed, "/".join(key), "Дубликат ключа")
        indexed[key] = row
    return indexed


def same_keys(left, right, reason):
    diff = left ^ right
    if diff:
        raise Refusal("STOP", "/".join(min(diff)), reason)


def make_case(priority, quote, event):
    key = key_for(priority)
    label = "/".join(key)
    need(key_for(quote) == key_for(event) == key, label, "Цена и событие относятся к разным ключам")
    need(quote["kind"] == "CLOSE" and event["kind"] == "dividends"
         and quote["focus"] == event["focus"] == "1"
         and quote["reason"] == "BASIS" and event["reason"] == "EVENT",
         label, "Неверная фаза или вид приоритетной записи")

    prices = {method: amount(priority[field], f"{label}/{method}", price=True)
              for method, field in METHODS.items()}
    approved = amount(priority["conditional_cents"], f"{label}/CLOSE", price=True)
    rate = amount(priority["rate_usd"], f"{label}/RATE")
    price_status, event_status = priority["price_status"], priority["event_status"]
    need(prices["PREV"] is not None, label, "Отсутствует предыдущая оценка R86", "UNKNOWN")
    need(prices["CANDIDATE"] is not None and prices["CANDIDATE"].denominator == 1
         and prices["CANDIDATE"] == amount(quote["candidate_cents"], label, price=True)
         and approved == amount(quote["conditional_cents"], label, price=True)
         and rate == amount(event["rate_usd"], label), label, "Цена или ставка расходятся с проекцией R86")
    need(quote["result"] == price_status and event["source_status"] == event_status and event["result"] == "UNKNOWN"
         and quote["source_status"] == "conditional_nominal_vendor_close"
         and amount(quote["factor"], label, price=True) == 1
         and quote["cash_failure"] == event["cash_failure"] == "1"
         and quote["basis_failure"] == event["basis_failure"] == "0",
         label, "Статус или масштаб расходятся с проекцией R86")

    if event_status == "payment_outside_development":
        need(rate is not None and rate > 0 and event["scheduled"] == "",
             label, "Неполное или противоречивое основание условного права")
        payment_scope = "OUTSIDE"
    else:
        need(event_status == "unresolved_cash_amount_or_payment" and rate is None and event["scheduled"] == "",
             label, "Ставка или дата выплаты без допустимого основания")
        payment_scope = "UNKNOWN"

    if price_status == "CASH_ONLY":
        need(approved == prices["CANDIDATE"] and payment_scope == "OUTSIDE",
             label, "CASH_ONLY без принятого значения и отдельного денежного основания")
    else:
        need(price_status == "UNKNOWN" and approved is None,
             label, "Диагностическая цена выдана за допущенное закрытие")
    return Case(key, prices, approved, rate, price_status, event_status, event["result"], payment_scope)


def calendar_by_year(root):
    calendar = read_rows(root, R82 / "calendar.csv")
    result = {}
    for year in YEARS:
        rows = [row for row in calendar if row["year"] == year]
        dates = [iso(row["date"], year) for row in rows]
        need(dates and dates[0].isoformat() == f"{int(year)-1}-12-31"
             and dates[-1].isoformat() == f"{year}-12-31", year, "Неполная шкала старта", "UNKNOWN")
        need(all(right - left == timedelta(days=1) for left, right in zip(dates, dates[1:])),
             year, "Разрыв или перестановка дат календаря")
        need(all(row[flag] in ("0", "1") for row in rows for flag in ("trading", "settlement", "signal")),
             year, "Неверный календарный признак")
        trading = {row["date"] for row in rows if row["trading"] == "1"}
        signals = {row["date"] for row in rows if row["signal"] == "1"}
        need(len(trading) == 253 and len(signals) == 12 and signals <= trading, year, "Календарь расходится с R82")
        result[year] = (rows, trading, signals)
    return result


def load_cases(root):
    calendar = calendar_by_year(root)
    priority = index(read_rows(root, R86 / "acceptance/output/priority.csv"))
    focus = [row for row in read_rows(root, R87 / "keys.csv") if row["focus"] == "1"]
    same_keys(priority.keys(), index(focus).keys(), "Изменился набор приоритетов R86")
    recovery = index([row for row in read_rows(root, R86 / "shared/recovery.csv") if row["focus"] == "1"],
                     with_kind=True)
    same_keys(recovery.keys(), {(*key, kind) for key in priority for kind in ("CLOSE", "dividends")},
              "Неполная пара цены и события")
    need(len(priority) == 20 and len({(key[0], key[2]) for key in priority}) == 19,
         "priority", "Знаменатель не равен 20 ключам на 19 датах")
    cases = []
    for key, row in sorted(priority.items()):
        _, trading, signals = calendar[key[0]]
        need(key[1] in signals and key[2] in trading and key[1] == max(when for when in signals if when < key[2]),
             "/".join(key), "Событие за границей окна календаря")
        cases.append(make_case(row, recovery[(*key, "CLOSE")], recovery[(*key, "dividends")]))
    return cases, calendar


def study(cases, calendar):
    positions, sensitivity, thresholds, comparisons, rights, right_dates = [], [], [], [], [], []
    for case in cases:
        key = dict(zip(KEY, case.key, strict=True))
        previous = case.prices["PREV"]
        baseline = fragment(previous, case.approved_cents, case.rate_usd)
        positions.append(dict(key, **baseline, previous_cents=previous,
                              close_cents=case.approved_cents, rate_usd=case.rate_usd,
                              shares=SHARES, price_status=case.price_status, event_status=case.event_status,
                              event_result=case.event_result, payment_scope=case.payment_scope,
                              scheduled_payment_date="", actual_credit_status="UNKNOWN", cash_availability="UNKNOWN"))

        for method, price in case.prices.items():
            estimated = fragment(previous, price, case.rate_usd)
            movement = estimated["stock_usd"] - estimated["opening_usd"] if price is not None else None
            sensitivity.append(dict(key, method=method, price_cents=price, **estimated,
                                    stock_change_usd=movement, rate_usd=case.rate_usd, basis="SENSITIVITY_ONLY"))
            if case.approved_cents is None and case.rate_usd is None and price is not None:
                thresholds.append(dict(key, method=method, price_cents=price, **minimum_rate(previous, price)))
            if case.rate_usd is not None:
                baseline_sign, scenario_sign = sign(baseline["change_usd"]), sign(estimated["change_usd"])
                comparable = "UNKNOWN" not in (baseline_sign, scenario_sign)
                flip = {scenario_sign, baseline_sign} == {"POSITIVE", "NEGATIVE"}
                change_zero = scenario_sign != baseline_sign and "ZERO" in (scenario_sign, baseline_sign)
                comparisons.append(dict(
                    key, method=method, price_cents=price, rate_usd=case.rate_usd,
                    zero_change_price_cents=previous - 100 * case.rate_usd,
                    approved_price_cents=case.approved_cents, approved_change_usd=baseline["change_usd"],
                    approved_sign=baseline_sign, scenario_change_usd=estimated["change_usd"],
                    scenario_sign=scenario_sign, strict_flip=int(flip) if comparable else None,
                    zero_touch=int(change_zero) if comparable else None,
                    status="OK" if comparable else "UNKNOWN",
                ))

        if case.rate_usd is not None:
            rows, trading, _ = calendar[case.key[0]]
            last_close = max(trading)
            payment = right_calendar(case.key, baseline["right_usd"], case.payment_scope, rows, last_close)
            rights.extend(payment["rows"])
            right_dates.append(dict(key, event_right_usd=baseline["right_usd"], payment_scope=case.payment_scope,
                                    last_close=last_close, dates=len(payment["rows"]),
                                    trading_closes=sum(row["trading"] == "1" for row in payment["rows"]),
                                    available_cash_status="UNKNOWN", status=payment["status"], reason=payment["reason"]))
    return dict(positions=positions, sensitivity=sensitivity, thresholds=thresholds,
                signs=comparisons, rights_calendar=rights, right_dates=right_dates)

"""Датированные исходы для утвержденной проекции R88"""

import csv
from dataclasses import dataclass
from datetime import timedelta
from fractions import Fraction
from hashlib import sha256
from pathlib import Path

from ledger import (
    KEY, SHARES, UNKNOWN, YEARS, Calendar, Refusal,
    amount, iso, need, project_claim, sign, subtract,
)


SOURCE = "87e457c4bdab16c382b648de9e16c4ba718dc0ac"
HQ = Path("research/hq_reviews")
R82 = HQ / "r82/shared"
R88 = HQ / "r88"
POSITION_FIELDS = (*KEY, "model_rate_usd", "right_usd", "change_usd", "cta_change_usd",
                   "paid_close", "available_open", "next_signal", "at_next_signal_usd", "status")


@dataclass(frozen=True)
class Case:
    key: tuple[str, str, str, str]
    symbol: str
    previous_cents: Fraction
    candidate_cents: Fraction
    cta_cents: Fraction | None
    nominal_rate: Fraction | None
    prior_r86_rate: Fraction | None
    record: str
    pay: str
    basis: str
    identity: str
    evidence: str
    price_status_r86: str
    group: str
    first_close: str
    rate_reason: str
    r87: dict


def verify_inputs(root):
    hashes = {}
    manifest = root / R88 / "sol_2.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        path = root / file
        need(path.is_file(), file, "Закрепленная проекция отсутствует", UNKNOWN)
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


def indexed(rows):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in KEY)
        need(key not in result, "/".join(key), "Дубликат ключа")
        result[key] = row
    return result


def same_keys(left, right, reason):
    diff = left ^ right
    if diff:
        raise Refusal("STOP", "/".join(min(diff)), reason)


def load_calendars(root):
    raw = read_rows(root, R82 / "calendar.csv")
    schedule = read_rows(root, R82 / "schedule.csv")
    calendars, windows = {}, {}
    for year in YEARS:
        year_rows = [row for row in raw if row["year"] == year]
        dates = tuple(row["date"] for row in year_rows)
        start, end = f"{int(year)-1}-12-31", f"{year}-12-31"
        need(dates and dates[0] == start and dates[-1] == end, year, "Неполная шкала года", UNKNOWN)
        parsed = [iso(day, year) for day in dates]
        need(all(right - left == timedelta(days=1) for left, right in zip(parsed, parsed[1:])),
             year, "Разрыв или перестановка дат календаря")
        need(all(row[flag] in ("0", "1") for row in year_rows for flag in ("trading", "settlement", "signal")),
             year, "Неверный календарный признак")
        trading = tuple(row["date"] for row in year_rows if row["trading"] == "1")
        signals = tuple(row["date"] for row in year_rows if row["signal"] == "1")
        same_year = [row for row in schedule if row["year"] == year]
        need(len(trading) == 253 and trading[0] == start and len(signals) == len(same_year) == 12
             and signals[0] == start and set(signals) <= set(trading) and trading[-1] not in signals,
             year, "Торговый календарь или сигналы не совпали с R82")
        for slot, (signal, window, last) in enumerate(zip(signals, same_year, (*signals[1:], trading[-1]),
                                                           strict=True), 1):
            next_session = trading[trading.index(signal) + 1]
            need((window["signal"], window["next_session"], window["end"], window["slot"])
                 == (signal, next_session, last, str(slot)),
                 f"{year}/{signal}", "Окно не совпало с известным днем сигнала")
            windows[year, signal] = window
        calendars[year] = Calendar(year, dates, trading, signals)
    return calendars, windows


def make_case(key, priority, joint, reference, overlap):
    label = "/".join(key)
    previous = amount(priority["prev_cents"], f"{label}/PREV", positive=True)
    candidate = amount(priority["candidate_cents"], f"{label}/CANDIDATE", positive=True)
    need(previous is not None and candidate is not None, label, "Нет исходной цены R86", UNKNOWN)
    cta = amount(reference["cta_cents"], f"{label}/CTA", positive=True)
    need(reference["symbol"] == joint["symbol"] and reference["price_status_r86"] == priority["price_status"]
         and candidate == amount(joint["candidate_cents"], label, positive=True)
         and cta == amount(joint["cta_cents"], label, positive=True)
         and candidate - previous == amount(joint["stock_change_usd"], label, signed=True),
         label, "Исходная цена, символ или фаза сравнения расходятся")
    prior = amount(priority["rate_usd"], f"{label}/R86", positive=True)
    nominal = amount(reference["model_rate_usd"], f"{label}/R88", positive=True)
    basis = reference["basis"]
    need(basis in ("R86", "SUPPLEMENT", "NO_USD_ROW", "ABSENT"), label, "Неразрешенный вид основания")
    if nominal is not None:
        need(basis in ("R86", "SUPPLEMENT") and reference["identity"] in ("CUSIP_IN_TABLE", "SIGNAL_SYMBOL")
             and reference["evidence"], label, "Номинал не обеспечен основанием R88")
    if basis == "R86":
        need(prior is not None and priority["price_status"] == "CASH_ONLY", label, "Нет принятой ставки R86")
    rate_reason = "OK" if nominal is not None else basis if basis in ("NO_USD_ROW", "ABSENT") else UNKNOWN
    if prior is not None and nominal is not None and nominal != prior:
        nominal = None
        rate_reason = "CONFLICT_WITH_R86"

    r87 = {}
    for method, suffix in (("SCALED", "scaled"), ("SECONDARY", "secondary")):
        rate = amount(joint[f"{suffix}_usd"], label)
        change = amount(joint[f"change_{suffix}_usd"], label, signed=True)
        need((rate is None) == (change is None), label, "Неполная гипотеза R87")
        r87[method] = (rate, change)
    return Case(key, reference["symbol"], previous, candidate, cta, nominal, prior,
                reference["record"], reference["pay"], basis, reference["identity"], reference["evidence"],
                reference["price_status_r86"], overlap["group"], overlap["first_close"], rate_reason, r87)


def load_cases(root):
    calendars, windows = load_calendars(root)
    priorities = indexed(read_rows(root, HQ / "r86/acceptance/output/priority.csv"))
    joint = indexed(read_rows(root, HQ / "r87/acceptance/output/joint.csv"))
    references = indexed(read_rows(root, R88 / "shared/reference.csv"))
    overlaps = indexed(read_rows(root, HQ / "r85/acceptance/output/overlap.csv"))
    for source in (priorities, joint, overlaps):
        same_keys(references.keys(), source.keys(), "Состав приоритетных ключей расходится")
    need(len(references) == 20 and len({(key[0], key[2]) for key in references}) == 19
         and all(sum(key[0] == year for key in references) == 10 for year in YEARS),
         "reference", "Изменился знаменатель двух стартов")
    cases = []
    for key, reference in sorted(references.items()):
        year, signal, when, code = key
        calendar = calendars[year]
        window = windows.get((year, signal))
        need(code and window is not None and when in calendar.trading
             and window["next_session"] <= when <= window["end"]
             and overlaps[key]["first_close"] == window["next_session"]
             and overlaps[key]["event"] == "dividends",
             "/".join(key), "Дата права или вид события вне закрепленного окна")
        cases.append(make_case(key, priorities[key], joint[key], reference, overlaps[key]))
    return cases, calendars


def comparison_rows(case, key, change, cta_change, price_leg):
    for method, (rate, old_change) in case.r87.items():
        rate_leg = SHARES * (case.nominal_rate - rate) if case.nominal_rate is not None and rate is not None else None
        rounding = subtract(case.candidate_cents - case.previous_cents + SHARES * rate, old_change) if rate is not None else None
        direct = subtract(change, old_change)
        bridge = subtract(cta_change, old_change)
        if direct is not None:
            need(direct == rate_leg + rounding, "/".join(case.key), "Сценарии R87 и R88 не сверились по ставке")
        if bridge is not None:
            need(bridge == direct + price_leg, "/".join(case.key), "Не сошлась разность по источнику цены")
        yield dict(key, method=method, model_rate_usd=case.nominal_rate, r87_rate_usd=rate,
                   r87_change_usd=old_change, r87_sign=sign(old_change),
                   candidate_change_usd=change, candidate_sign=sign(change),
                   cta_change_usd=cta_change, cta_sign=sign(cta_change),
                   rate_effect_usd=rate_leg, r87_precision_residual_usd=rounding,
                   price_effect_usd=price_leg, candidate_minus_r87_usd=direct, cta_minus_r87_usd=bridge,
                   candidate_strict_flip=int({sign(change), sign(old_change)} == {"POSITIVE", "NEGATIVE"})
                   if direct is not None else None,
                   status="OK" if direct is not None else UNKNOWN)


def study(cases, calendars):
    positions, comparisons, timelines, signals, amounts, exits = [], [], [], [], [], []
    for case in cases:
        key = dict(zip(KEY, case.key, strict=True))
        claim = project_claim(calendars[case.key[0]], case.key[2], case.nominal_rate, case.pay)
        right = claim["right_usd"]
        change = None if right is None else case.candidate_cents + right - case.previous_cents
        cta_change = None if right is None or case.cta_cents is None else case.cta_cents + right - case.previous_cents
        price_leg = subtract(case.cta_cents, case.candidate_cents)
        positions.append(dict(
            key, model_rate_usd=case.nominal_rate, right_usd=right, change_usd=change, cta_change_usd=cta_change,
            paid_close=claim["paid_close"], available_open=claim["available_open"], next_signal=claim["next_signal"],
            at_next_signal_usd=claim["at_next_signal_usd"],
            status="OK" if right is not None and claim["paid_close"] != UNKNOWN else UNKNOWN,
            symbol=case.symbol, group=case.group, first_close=case.first_close, record=case.record, pay=case.pay or UNKNOWN,
            basis=case.basis, identity=case.identity, evidence=case.evidence, rate_reason=case.rate_reason,
            price_status_r86=case.price_status_r86, r86_rate_usd=case.prior_r86_rate,
            opening_usd=case.previous_cents, candidate_cents=case.candidate_cents, cta_cents=case.cta_cents,
            candidate_value_usd=case.candidate_cents + right if right is not None else None,
            cta_value_usd=case.cta_cents + right if cta_change is not None else None,
            change_sign=sign(change), cta_change_sign=sign(cta_change),
            change_bp_from_open=10_000 * change / case.previous_cents if change is not None else None,
            cta_change_bp_from_open=10_000 * cta_change / case.previous_cents if cta_change is not None else None,
            cta_price_effect_usd=price_leg,
            cta_price_effect_bp=10_000 * price_leg / case.candidate_cents if price_leg is not None else None,
            cta_status="OK" if case.cta_cents is not None else UNKNOWN,
            next_signal_status=claim["next_signal_status"],
            hold_at_next_signal_usd=claim["hold_at_next_signal_usd"],
            immediate_error_at_next_signal_usd=claim["immediate_error_at_next_signal_usd"],
            event_cash_open_usd=claim["event_cash_open_usd"], event_cash_close_usd=claim["event_cash_close_usd"],
            immediate_error_on_event_usd=claim["immediate_error_on_event_usd"],
            immediate_error_vs_event_close_usd=claim["immediate_error_vs_event_close_usd"],
            actual_cash=UNKNOWN, actual_credit=UNKNOWN,
        ))
        comparisons.extend(comparison_rows(case, key, change, cta_change, price_leg))
        timelines.extend(dict(key, **row) for row in claim["timeline"])
        signals.extend(dict(key, **row) for row in claim["signals"])
        end = claim["timeline"][-1]
        amounts.append(dict(
            key, model_rate_usd=case.nominal_rate, right_usd=right, pay=case.pay or UNKNOWN,
            paid_close=claim["paid_close"], available_open=claim["available_open"],
            horizon_end=end["calendar_date"], calendar_days=len(claim["timeline"]),
            plan_right_days=claim["plan_right_days"], hold_right_days=claim["hold_right_days"],
            plan_usd_days=claim["plan_usd_days"], hold_usd_days=claim["hold_usd_days"],
            extra_hold_usd_days=subtract(claim["hold_usd_days"], claim["plan_usd_days"]),
            plan_end_right_usd=end["plan_right_usd"], plan_end_cash_usd=end["plan_cash_close_usd"],
            hold_end_right_usd=end["hold_right_usd"], hold_end_cash_usd=end["hold_cash_close_usd"],
            status="OK" if claim["plan_usd_days"] is not None else UNKNOWN,
        ))
        if case.group == "EXIT":
            exits.append(dict(
                key, first_close=case.first_close, model_rate_usd=case.nominal_rate,
                new_right_if_out_before_event_usd=0, right_if_held_on_event_then_sold_usd=right,
                next_signal=claim["next_signal"], plan_cash_at_next_signal_usd=claim["at_next_signal_usd"],
                immediate_error_at_next_signal_usd=claim["immediate_error_at_next_signal_usd"],
                actual_exit=UNKNOWN,
            ))
    return dict(positions=positions, comparisons=comparisons, calendar=timelines,
                signal_cash=signals, amount_days=amounts, exits=exits)

"""Повтор условного анализа кассы и независимой календарной оценки"""

import csv
import hashlib
import importlib.util
import json
import sys
from bisect import bisect_left
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R62, R58 = f"{HQ}/r62", f"{HQ}/r58"
REVISION = "a078041f809e97ed50f547a9735e13ae5aefe3a3"
FIXED_END = "2020-03-31"


def module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


cash = module("r62_sol_3_adapter", HERE / "adapter.py")


def input_pins(root):
    manifest = HERE / "inputs.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        digest, relative = line.split("  ", 1)
        path = root / relative
        cash.need(path.is_file() and not path.is_symlink(), relative, "MISSING_PINNED_FILE", "UNKNOWN")
        cash.need(hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative, "PINNED_HASH_MISMATCH")
    return hashlib.sha256(manifest.read_bytes()).hexdigest()


def group_rows(rows, field):
    grouped = defaultdict(list)
    for row in rows:
        grouped[row[field]].append(row)
    return grouped


def annual_events(root):
    common = module("r58_static_calendar", root / R58 / "common.py")
    rights = module("r58_static_terms", root / R58 / "results/sol_3/adapter.py")
    grid = common.calendar()
    universe = group_rows(common.read(root / cash.R25 / "inputs/universe.csv"), "signal")
    actions = group_rows(common.read(root / cash.ACTION_FILE), "date")
    coverage = group_rows(common.read(root / cash.R25 / "results/terra_b/final/coverage.csv"), "date")
    days = [cash.START, *(day for dates, _ in grid.values() for day in dates)]
    index = {day: i for i, day in enumerate(days)}
    signals = list(grid)
    cash.need(set(coverage) == set(days[1:]) and set(actions) <= set(days[1:]), "annual/calendar", "OUTSIDE_ANNUAL_GRID")
    rows, delays, counts = [], [], Counter()
    for signal, (window, _) in grid.items():
        for day in window:
            _, registered, evidence = rights.tape(signal, day, universe[signal], coverage[day], actions.get(day, []))
            counts["calendar_keys"] += evidence["coverage_keys"]
            counts["no_source_row"] += evidence["coverage_keys"] - evidence["registered_events"]
            for event in registered:
                terms = rights.event_terms(event)
                payment = rights.plan_close(days, terms.planned) if terms.status == "OK" else None
                next_index = bisect_left(signals, day)
                nearest = signals[next_index] if next_index < len(signals) else None
                amount = 100 * terms.per_share_micro if terms.status == "OK" else "UNKNOWN"
                minimum = "UNKNOWN_TERMS" if terms.status != "OK" else "NO_NEXT_SIGNAL"
                end_index = index[payment] if payment else len(days)
                if terms.status == "OK" and nearest:
                    minimum = max(0, index[nearest] - end_index + 1)
                row = dict(window_signal=signal, origin=day, security_id=event["security_id"], symbol=event["source_symbol"],
                           source_status=event["source_status"], source_grade=event["cash_source_grade"],
                           status=terms.status, issue=terms.reason,
                           plan=terms.planned or "UNKNOWN", model_pay_close=payment or (
                               "AFTER_CALENDAR" if terms.status == "OK" else "UNKNOWN"), next_signal=nearest or "OUTSIDE_CALENDAR",
                           amount_100_micro=amount, first_delay_past_signal=minimum,
                           actual_payment="UNKNOWN", actual_spendability="UNKNOWN")
                rows.append(row)
                for delay in cash.DELAYS:
                    scenario = dict(row, delay_sessions=delay, exposure_100_micro_usd_sessions="UNKNOWN",
                                    held_at_signal_100_micro="UNKNOWN")
                    if terms.status == "OK":
                        scenario["exposure_100_micro_usd_sessions"] = amount * (min(end_index + delay, len(days)) - index[day])
                        scenario["held_at_signal_100_micro"] = (
                            amount if delay >= minimum else 0
                        ) if nearest else "NO_NEXT_SIGNAL"
                    delays.append(scenario)
    counts.update(registered=len(rows), supported=sum(r["status"] == "OK" for r in rows),
                  unresolved=sum(r["status"] != "OK" for r in rows),
                  after_calendar=sum(r["model_pay_close"] == "AFTER_CALENDAR" for r in rows),
                  known_without_next_signal=sum(r["first_delay_past_signal"] == "NO_NEXT_SIGNAL" for r in rows))
    return rows, delays, counts


def summarize_months(delays):
    groups = defaultdict(list)
    for row in delays:
        for clock, month in (("ORIGIN", row["origin"][:7]), ("NEXT_SIGNAL", row["next_signal"][:7]
                              if row["next_signal"] != "OUTSIDE_CALENDAR" else "NO_NEXT_SIGNAL")):
            groups[clock, month, row["delay_sessions"]].append(row)
    output = []
    for (clock, month, delay), rows in sorted(groups.items()):
        known = [r for r in rows if r["status"] == "OK"]
        eligible = [r for r in known if isinstance(r["first_delay_past_signal"], int)]
        baseline = [r for r in eligible if r["first_delay_past_signal"] == 0]
        moved = [r for r in eligible if 0 < r["first_delay_past_signal"] <= delay]
        output.append(dict(month_by=clock, month=month, delay_sessions=delay, recorded_events=len(rows),
                           supported_events=len(known), unresolved_events=len(rows) - len(known),
                           supported_without_signal=len(known) - len(eligible), pending_without_delay=len(baseline),
                           moved_past_signal=len(moved),
                           base_pending_100_micro=sum(r["amount_100_micro"] for r in baseline),
                           extra_held_at_signal_100_micro=sum(r["amount_100_micro"] for r in moved),
                           total_known_held_at_signal_100_micro=sum(r["held_at_signal_100_micro"] for r in eligible),
                           known_time_exposure_100_micro_usd_sessions=sum(r["exposure_100_micro_usd_sessions"] for r in known)))
    return output


def verify_quarter(result, events):
    q = result["summary"]
    rows = result["rows"]["event_rights"]
    cash.need((q["valuation_rows"], q["submitted_orders"], q["earned_rows"], q["paid_rows"],
               q["no_holding_unknown_terms_rows"]) == (189, 105, 63, 54, 3), "quarter", "PINNED_PANEL_COUNTS")
    expected = {(m, r["origin"], r["security_id"]) for m in cash.MODELS for r in events if r["origin"] <= FIXED_END}
    actual = {(r["model"], r["origin"], r["security_id"]) for r in rows}
    missing = sorted(expected - actual)
    extra = sorted(actual - expected)
    if missing:
        raise cash.Issue("UNKNOWN", "/".join(missing[0]), "SOURCE_EVENT_MISSING_IN_QUARTER")
    if extra:
        raise cash.Issue("STOP", "/".join(extra[0]), "EXTRA_QUARTER_EVENT")


def usd(micro, places=2):
    return f"{Decimal(micro) / cash.MICRO:,.{places}f}".replace(",", " ").replace(".", ",")


def diploma(result, annual, delays, months):
    q = result["summary"]
    minimum = q["smallest_all_held_reserve"]
    m = {r["delay_sessions"]: r for r in result["rows"]["cash_scenarios"]
         if r["model"] == minimum["model"] and r["signal"] == minimum["signal"]}
    exposures = {(r["model"], r["delay_sessions"]): r["exposure_micro_usd_sessions"]
                 for r in result["rows"]["exposure_by_book"]}
    all_rates = [r for r in annual if isinstance(r["first_delay_past_signal"], int)]
    first = [r for r in all_rates if r["first_delay_past_signal"] == 1]
    total_next = sum(r["amount_100_micro"] for r in first)
    month = max((row for row in months if row["month_by"] == "NEXT_SIGNAL" and row["delay_sessions"] == 1),
                key=lambda row: row["extra_held_at_signal_100_micro"])
    example = next(r for r in first if r["symbol"] == "PEP" and r["next_signal"] == "2020-03-31")
    year_table = []
    for delay in cash.DELAYS:
        records = [r for r in delays if r["delay_sessions"] == delay and isinstance(r["held_at_signal_100_micro"], int)]
        moved = sum(0 < r["first_delay_past_signal"] <= delay for r in records)
        total = sum(r["held_at_signal_100_micro"] for r in records)
        year_table.append(f"| {delay} | {moved} | {usd(total)} |\n")
    quarter_table = "".join(
        f"| {d} | {usd(m[d]['lost_cash_micro'])} | {usd(m[d]['slack_micro'])} | "
        + " | ".join(usd(exposures[book, d]) for book in cash.MODELS) + " |\n" for d in cash.DELAYS
    )
    return f"""# Дивидендные права и доступность кассы

Право на дивиденд возникает у позиции до исполнения сделок. В модельном счете требование входит в капитал с даты права, а деньги доступны с первого открытия после условного закрытия выплаты. На закрытии сигнала выплата этого дня участвует в обеспечении следующего пакета. Сумма акций, открытых прав и незавершенных продаж образует разницу между капиталом и свободной кассой. При сдвиге выплаты сумма переходит между правами и кассой, сохраняя капитал, если состав и заявки фиксированы

## Что меняется при задержке

Условная проверка охватывает {q['valuation_rows']} оценок трех счетов и {q['submitted_orders']} заявок с января по март 2020 года. На закрытии 28 февраля у календарного Марковица было {usd(minimum['cash_micro'], 6)} USD свободных денег. {usd(minimum['reserve_micro'], 6)} USD требовалось для покупок по целочисленным лимитам с комиссией 3 б.п. Удержание всех {usd(minimum['all_held_micro'])} USD уже учтенных выплат сокращает запас с {usd(minimum['base_slack_micro'], 6)} до {usd(minimum['all_held_slack_micro'], 6)} USD. Это минимум по всем девяти пакетам. Ни одна целая задержка не нарушает их обеспечение при фиксированных исходных требованиях, поскольку удержать больше ранее зачисленной суммы невозможно. Продажи нового пакета и выплаты после сигнала в его резерв не входят

| Сдвиг, сессии | Снижение кассы Марковица на 28.02, USD | Запас Марковица, USD | Ожидание H, USD × сессии | Ожидание B, USD × сессии | Ожидание M, USD × сессии |
| ---: | ---: | ---: | ---: | ---: | ---: |
{quarter_table}
Ожидание считается как сумма открытых требований на каждом закрытии до 31 марта включительно. У Келли с историей сдвиг на 20 сессий увеличивает эту величину на {usd(exposures['H', 20] - exposures['H', 0])} USD × сессии. Права, срок которых выходит за 31 марта, учитываются только до границы наблюдения

## Ближайшие сигналы календаря 2020 года

Для отдельного события с условным закрытием выплаты на сессии p и ближайшим закрытием сигнала s первая целая задержка за сигнал равна max(0, s − p + 1). Ноль означает, что право к сигналу еще открыто без дополнительного сдвига. Сигнал на дате права учитывается, поскольку право возникает до его закрытия. Для {len(all_rates)} событий с подтвержденными плановыми условиями есть такой сигнал. У {len(first)} из них достаточно одной сессии. Например, по 100 акций {example['symbol']} плановая выплата {usd(example['amount_100_micro'])} USD приходится на закрытие 31 марта. Сдвиг на одну сессию исключает всю сумму из кассы этого сигнала

| Сдвиг, сессии | Дополнительно перенесенных событий | Условно недоступно к своим сигналам, USD на 100 акций в каждом событии |
| ---: | ---: | ---: |
{''.join(year_table)}
При сдвиге на одну сессию {usd(total_next)} USD по отдельным стандартным позициям уходят за свои сигналы. Самая высокая дополнительная сумма приходится на сентябрьский сигнал, {usd(month['extra_held_at_signal_100_micro'])} USD по {month['moved_past_signal']} событиям. Суммы в таблице сравнивают чувствительность календарных событий при одинаковом размере позиции. Фактическое владение и совокупный денежный поток портфеля из них не следуют. Реальные дата зачисления и расходуемость денег на конкретном счете остаются неизвестными
"""


def write_table(out, name, rows, empty_fields=()):
    fields = list(rows[0]) if rows else list(empty_fields)
    with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = dict(revision=REVISION, quarter_status="UNKNOWN", annual_static_status="UNKNOWN",
                  annual_slots_not_granted=72, strict_gate="STOP", actual_payment="UNKNOWN", actual_spendability="UNKNOWN")
    try:
        cash.need(root.resolve() == cash.ROOT, "root", "REPOSITORY_ROOT_MISMATCH")
        status["input_manifest_sha256"] = input_pins(root)
        result = cash.analyze(root / R62 / "fixed", FIXED_END)
        status.update(quarter_status=result["status"], quarter_end=result["end"], quarter=result["summary"], issues=result["issues"])
        annual, delays, counts = annual_events(root)
        counts["with_signal"] = sum(isinstance(r["first_delay_past_signal"], int) for r in annual)
        counts["thresholds"] = dict(sorted(Counter(r["first_delay_past_signal"] for r in annual
                                                  if isinstance(r["first_delay_past_signal"], int)).items()))
        status.update(annual_static_status="OK", annual=counts)
        for name, rows in result["rows"].items():
            write_table(out, name, rows, ("model", "signal", "delay_sessions") if name == "delay_breakpoints" else ())
        write_table(out, "annual_events", annual)
        write_table(out, "annual_delay", delays)
        months = summarize_months(delays)
        write_table(out, "annual_months", months)
        if result["status"] == "OK":
            verify_quarter(result, annual)
            (out / "diploma.md").write_text(diploma(result, annual, delays, months), encoding="utf-8")
    except cash.Issue as err:
        status["verification_status"] = err.status
        status.setdefault("issues", []).append(err.detail)
    finally:
        (out / "status.json").write_text(json.dumps(status, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return status


if __name__ == "__main__":
    result = run(Path(sys.argv[1]), Path(sys.argv[2]))
    if result.get("verification_status", result["quarter_status"]) != "OK" or result["annual_static_status"] != "OK":
        raise SystemExit(1)

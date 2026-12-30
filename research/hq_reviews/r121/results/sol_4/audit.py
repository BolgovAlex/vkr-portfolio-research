"""Контроль сохраненных пакетов, физические срезы и выручка к расчету."""

import csv
from bisect import bisect_right
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from api import CENT_MICRO, FEE_MICRO_PER_CENT, MODELS, OUTCOMES, SUBMITTED, iso_day, transfers

FIRST = "2019-12-31"
LAST = "2020-12-30"
CUTOFFS = ("2020-10-30", "2020-11-30")
MICRO_PER_USD = 1_000_000


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream, strict=True))


def key(row):
    return row["model"], row["signal"], row["issue"]


def _books(submitted, outcomes, asof):
    combined = []
    if any(row.get("model") not in MODELS for row in (*submitted, *outcomes)):
        raise ValueError("STOP неизвестная книга в submitted/outcomes")
    for model in MODELS:
        combined.extend(transfers(
            [row for row in submitted if row["model"] == model],
            [row for row in outcomes if row["model"] == model],
            asof,
        ))
    return sorted(combined, key=lambda row: (row["date"], row["model"], int(row["issue"])))


def _calendar(rows):
    by_book = defaultdict(set)
    for row in rows:
        model = row["model"]
        day = iso_day(row["date"], "calendar.date")
        if model not in MODELS or day in by_book[model]:
            raise ValueError("STOP календарь содержит чужую книгу или повтор даты")
        by_book[model].add(day)
    if set(by_book) != set(MODELS) or any(
        len(days) != 253 or min(days) != FIRST or max(days) != LAST for days in by_book.values()
    ):
        raise ValueError("STOP календарь отличается от согласованного периода")
    return {model: sorted(days) for model, days in by_book.items()}


def batch_checks(batches, submitted, calendar):
    grouped = defaultdict(list)
    for row in submitted:
        grouped[row["model"], row["signal"]].append(row)
    seen = set()
    checks = []
    for batch in batches:
        model, signal = batch["model"], batch["signal"]
        address = model, signal
        if address in seen or address not in grouped:
            raise ValueError(f"STOP batches: повторный или чужой пакет {address}")
        seen.add(address)
        planned = batch["execution"]
        days = calendar[model]
        next_index = bisect_right(days, signal)
        if signal not in days or next_index == len(days) or days[next_index] != planned:
            raise ValueError(f"STOP batches: нарушена следующая сессия {address}")
        packet = grouped[address]
        if any(row["execution"] != planned for row in packet):
            raise ValueError(f"STOP batches: разные даты исполнения {address}")
        reserve = sum(
            int(row["sent"]) * int(row["limit_cents"]) * (CENT_MICRO + FEE_MICRO_PER_CENT)
            for row in packet if int(row["sent"]) > 0
        )
        if int(batch["lines"]) != len(packet) or int(batch["reserve_micro"]) != reserve:
            raise ValueError(f"STOP batches: расходится размер или резерв {address}")
        checks.append({
            "model": model, "signal": signal, "execution": planned, "lines": len(packet),
            "buy_lines": sum(int(row["sent"]) > 0 for row in packet),
            "reserve_micro": reserve, "archived_reserve_micro": int(batch["reserve_micro"]),
            "reserve_difference_micro": reserve - int(batch["reserve_micro"]),
        })
    if seen != set(grouped):
        raise ValueError("STOP batches: отсутствует контроль пакета")
    return sorted(checks, key=lambda row: (row["signal"], row["model"]))


def cash_effects(rows, calendar):
    """Посчитать дневную разность в кассе от досрочного зачисления только продаж."""
    buys = Counter()
    trading = Counter()
    trading_gross = Counter()
    settling = Counter()
    settling_gross = Counter()
    for row in rows:
        model, day, release = row["model"], row["date"], row["release"]
        sale, buy, fee = (int(row[name]) for name in ("sale_micro", "buy_micro", "fee_micro"))
        days = calendar[model]
        if day not in days:
            raise ValueError("STOP дата движения отсутствует в календаре")
        buys[model, day] += buy
        if sale:
            if release <= days[-1] and release not in days:
                raise ValueError("STOP расчет продажи внутри периода не приходится на сессию")
            gross = sale + fee
            trading[model, day] += sale
            trading_gross[model, day] += gross
            settling[model, release] += sale
            settling_gross[model, release] += gross

    observations = []
    for model, days in sorted(calendar.items()):
        outstanding = gross_outstanding = 0
        for day in days:
            address = model, day
            released, released_gross = settling[address], settling_gross[address]
            open_pending = outstanding - released
            open_gross = gross_outstanding - released_gross
            if min(open_pending, open_gross) < 0:
                raise ValueError("STOP расчет превышает сумму ожидаемой выручки")
            outstanding = open_pending + trading[address]
            gross_outstanding = open_gross + trading_gross[address]
            observations.append({
                "model": model, "date": day, "released_at_open_micro": released,
                "new_sale_net_micro": trading[address], "new_sale_gross_micro": trading_gross[address],
                "buy_debit_micro": buys[address], "cash_delta_from_trades_micro": released - buys[address],
                "early_cash_overstatement_at_open_micro": open_pending,
                "early_cash_overstatement_at_close_micro": outstanding,
                "early_cash_overstatement_at_close_usd": Fraction(outstanding, MICRO_PER_USD),
                "pending_gross_at_close_micro": gross_outstanding,
                "overstatement_share_of_pending_gross": Fraction(outstanding, gross_outstanding) if gross_outstanding else None,
            })
    return observations


def _write_slice(path, fields, rows, available_on, asof):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(row for row in rows if row[available_on] <= asof)


def physical_slice(submitted, outcomes, calendar, asof):
    """Материализовать отдельные CSV, затем передать в API только их содержимое."""
    with TemporaryDirectory() as temp:
        folder = Path(temp)
        submitted_path, outcomes_path = folder / "submitted.csv", folder / "outcomes.csv"
        _write_slice(submitted_path, SUBMITTED, submitted, "signal", asof)
        _write_slice(outcomes_path, OUTCOMES, outcomes, "execution", asof)
        prefix_orders = read(submitted_path)
        prefix_outcomes = read(outcomes_path)
        prefix_movements = _books(prefix_orders, prefix_outcomes, asof)
    pending = [
        {"asof": asof, **row, "status": "NOT_DUE"}
        for row in prefix_orders if row["execution"] > asof
    ]
    cash = cash_effects(prefix_movements, {
        model: [day for day in days if day <= asof] for model, days in calendar.items()
    })
    check_rows = []
    for model in MODELS:
        dated = [row for row in prefix_outcomes if row["model"] == model]
        closing = next(row for row in cash if row["model"] == model and row["date"] == asof)
        check_rows.append({
            "asof": asof, "model": model,
            "submitted_rows": sum(row["model"] == model for row in prefix_orders),
            "outcome_rows": len(dated),
            "transfer_rows": sum(row["model"] == model for row in prefix_movements),
            "not_due_rows": sum(row["model"] == model for row in pending),
            "last_outcome_date": max((row["execution"] for row in dated), default=None),
            "first_not_due_execution": min((row["execution"] for row in pending if row["model"] == model), default=None),
            "pending_sale_micro": closing["early_cash_overstatement_at_close_micro"],
        })
    return check_rows, pending, prefix_movements


def _focus(submitted, outcomes, movements):
    sent = {key(row): row for row in submitted}
    by_day = {(r["model"], r["date"], r["issue"]): r for r in movements}
    t = next(row for row in outcomes if row["model"] == "H" and row["issue"] == "3" and row["execution"] == "2020-03-02")
    b = max(
        (row for row in outcomes if row["model"] == "B" and int(row["filled"]) < 0),
        key=lambda row: int(by_day[row["model"], row["execution"], row["issue"]]["sale_micro"]),
    )
    focus = []
    for name, result in (("H_T_REFUSAL", t), ("B_MAX_NET_SALE", b)):
        submission = sent[key(result)]
        row = by_day[result["model"], result["execution"], result["issue"]]
        fee, sale, filled = (int(row[field]) for field in ("fee_micro", "sale_micro", "filled"))
        limit, close = int(submission["limit_cents"]), int(result["close_cents"])
        nominal = abs(filled) * close * CENT_MICRO
        focus.append({
            "case": name, "model": row["model"], "issue": row["issue"],
            "signal": result["signal"], "execution": row["date"], "release": row["release"],
            "sent": int(submission["sent"]), "filled": filled,
            "limit_usd_per_share": Fraction(limit, 100), "recorded_close_usd_per_share": Fraction(close, 100),
            "close_minus_limit_usd_per_share": Fraction(close - limit, 100),
            "close_minus_limit_share_of_limit": Fraction(close - limit, limit),
            "requested_nominal_at_limit_usd": Fraction(abs(int(submission["sent"])) * limit, 100),
            "executed_nominal_usd": Fraction(nominal, MICRO_PER_USD),
            "fee_usd": Fraction(fee, MICRO_PER_USD), "fee_share_of_executed_nominal": Fraction(fee, nominal) if nominal else None,
            "sale_receivable_usd": Fraction(sale, MICRO_PER_USD),
            "sale_share_of_executed_nominal": Fraction(sale, nominal) if nominal else None,
            "buy_debit_usd": Fraction(int(row["buy_micro"]), MICRO_PER_USD),
            "early_cash_overstatement_usd_if_sale_released_at_trade": Fraction(sale, MICRO_PER_USD),
        })
    return focus


def build(folder):
    submitted = read(folder / "submitted.csv")
    outcomes = read(folder / "outcomes.csv")
    calendar = _calendar(read(folder / "calendar.csv"))
    movements = _books(submitted, outcomes, LAST)
    batch_audit = batch_checks(read(folder / "batches.csv"), submitted, calendar)
    cash = cash_effects(movements, calendar)
    fit, outstanding = [], []
    for cutoff in CUTOFFS:
        checks, pending, prefix_movements = physical_slice(submitted, outcomes, calendar, cutoff)
        if prefix_movements != [row for row in movements if row["date"] <= cutoff]:
            raise ValueError(f"STOP физический срез {cutoff} меняет известные движения")
        fit.extend(checks)
        outstanding.extend(pending)
    return {
        "transfers": movements, "batch_checks": batch_audit, "cash_effects": cash,
        "asof_checks": fit, "pending_submissions": outstanding, "focus": _focus(submitted, outcomes, movements),
    }

"""Повтор Sol 4 из опубликованных производных таблиц R90 и R70"""

import csv
import hashlib
import json
import sys
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path

if __name__ == "__main__" and sys.flags.isolated:
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from data import MANIFEST, MODELS, SOURCE_SHA, ZERO, Account, Inputs, Key, load
from pricing import Batch, Mark, batch, boundary, reverse_mark, value
from report import section


def exact(value: Fraction | int | None) -> str:
    return "" if value is None else str(value)


def difference(left: Fraction | None, right: Fraction | None) -> Fraction | None:
    return left - right if left is not None and right is not None else None


def bp(amount: Fraction | None, base: Fraction | None) -> str:
    return exact(10_000 * amount / base) if amount is not None and base is not None else ""


def verdict(value: Fraction | None, blocked: bool = False) -> str:
    if blocked:
        return "STOP"
    if value is None:
        return "UNKNOWN"
    return "MATCH" if value == 0 else "DIFFERENT"


def check_timing(trades, required_signal, end, lower=None):
    if trades is None:
        return
    signals = {trade.signal for trade in trades}
    if len(signals) != 1:
        raise ValueError(f"В партии {end} обнаружены разные сигналы")
    signal = next(iter(signals))
    if (required_signal is not None and signal != required_signal) or signal >= end or (
        lower is not None and signal <= lower
    ):
        raise ValueError(f"Конфликт сигнала и даты партии: {signal}, {end}")


def history(inputs: Inputs, key: Key, a: Account, rows, transaction_dates):
    start = inputs.daily.get((key.year, a.model, key.start))
    end = inputs.daily.get((key.year, a.model, key.end))
    if (start is not None and (start.nav != a.nav_start or start.count != a.count)) or (
        end is not None and end.nav != a.nav_end
    ):
        raise ValueError(f"Граничные состояния R70 и R90 расходятся: {key}, {a.model}")
    middle = [row for day, row in rows if key.start <= day < key.end]
    if len(middle) > a.transitions or any(row.count != a.count for row in middle) or any(
        key.start < day < key.end for day in transaction_dates
    ):
        raise ValueError(f"Архив не подтверждает неизменный состав между партиями: {key}, {a.model}")
    return start, end, "MATCH_COUNTS" if len(middle) == a.transitions and end is not None else "UNKNOWN"


def neighbor_rows(key: Key, following: Key, marks: dict[str, Mark]):
    for security, mark in marks.items():
        diff = difference(mark.exit_x, mark.entry_e)
        yield {
            **key.fields(), "next_period": following.period, "next_signal": following.signal,
            "date": key.end, "security_id": security,
            "exit_x_usd": exact(mark.exit_x), "next_entry_e_usd": exact(mark.entry_e),
            "x_minus_e_usd": exact(diff), "status": verdict(diff, mark.source == "CONFLICT"),
            "source": mark.source, "in_old_panel": int(mark.in_old_panel), "in_new_panel": int(mark.in_new_panel),
        }


def fill_rows(key: Key, a: Account, phase: str, checks: Batch, before, after):
    for row in checks.rows:
        trade, mark = row.trade, row.mark
        contribution, delta, mark_price = row.contribution, row.difference, mark.value
        q_before = before.get(trade.security, 0) if before is not None else None
        q_after = after.get(trade.security, 0) if after is not None else None
        yield {
            **key.fields(), "model": a.model, "phase": phase, "execution": trade.date,
            "execution_signal": trade.signal, "ordinal": trade.ordinal, "security_id": trade.security,
            "side": trade.side, "sent": exact(trade.sent), "filled_signed": exact(trade.filled),
            "q_before": exact(q_before), "q_after": exact(q_after),
            "in_old_panel": int(mark.in_old_panel), "in_new_panel": int(mark.in_new_panel),
            "fill_outcome": trade.outcome, "fill_record": trade.fill_record,
            "reference_status": trade.reference_status, "nonexecution_reason": trade.nonexecution_reason,
            "market_outcome": trade.market_outcome, "status": row.status,
            "reason": row.reason, "mark_source": mark.source,
            "exit_x_usd": exact(mark.exit_x), "entry_e_usd": exact(mark.entry_e),
            "mark_usd": exact(mark_price), "model_price_usd": exact(trade.price),
            "absolute_nominal_usd": exact(trade.nominal), "fee_usd": exact(trade.fee),
            "price_ratio": exact(trade.price / mark_price) if delta is not None
            and trade.price is not None and mark_price is not None else "",
            "p_minus_mark_usd": exact(delta), "price_gap_bp_from_mark": bp(delta, mark_price),
            "signed_mark_minus_fill_usd": exact(contribution),
            "capital_gap_bp_from_n": bp(contribution, a.nav_start),
        }


def held_rows(period, a: Account):
    for security, row in sorted((period.positions | period.outside).items()):
        q = row.quantity(a.model)
        if q <= 0 or row.path_status == "CONDITIONAL":
            continue
        change = q * (row.exit - row.entry) if row.entry is not None and row.exit is not None else None
        yield {
            **period.key.fields(), "model": a.model, "security_id": security, "quantity": q,
            "path_status": row.path_status, "first_problem": row.problem,
            "entry_usd": exact(row.entry), "exit_usd": exact(row.exit),
            "price_change_usd": exact(change), "price_change_bp_from_n": bp(change, a.nav_start),
            "price_status": "KNOWN" if change is not None else "UNKNOWN",
        }


def check_account(inputs, period, previous, following, m, marks_entry, marks_exit, daily_rows, transaction_dates):
    key, a = period.key, period.accounts[m]
    start, end, history_status = history(inputs, key, a, daily_rows, transaction_dates)
    holdings = period.holdings(m)
    if len(holdings) != a.count:
        raise ValueError(f"Число положительных количеств R90 расходится со счетом: {key}, {m}")

    trades0 = inputs.tape.get((key.year, m, key.start))
    trades1 = inputs.tape.get((key.year, m, key.end))
    check_timing(trades0, key.signal, key.start)
    check_timing(trades1, following.key.signal if following else None, key.end, key.signal)
    entry, exit_ = batch(trades0, marks_entry), batch(trades1, marks_exit)

    initial = inputs.daily.get((key.year, m, key.signal))
    old = previous.holdings(m) if previous else ({} if initial is not None and initial.count == 0 else None)
    reconstructed_start = entry.after(old) if old is not None else None
    if reconstructed_start is not None and reconstructed_start != holdings:
        raise ValueError(f"Входная партия не сверилась с количествами: {key}, {m}")

    reconstructed_end = exit_.after(holdings)
    if reconstructed_end is not None:
        if end is not None and len(reconstructed_end) != end.count:
            raise ValueError(f"Выходная партия не сверилась с числом позиций: {key}, {m}")
        if following is not None and reconstructed_end != following.holdings(m):
            raise ValueError(f"Выходная партия не сверилась со следующим составом: {key}, {m}")

    start_value = value(
        holdings, {s: p.entry for s, p in period.positions.items()},
        {s for s, mark in marks_entry.items() if mark.source == "CONFLICT"},
    )
    exit_conflicts = {s for s, mark in marks_exit.items() if mark.source == "CONFLICT"}
    end_value = value(holdings, {s: p.exit for s, p in period.positions.items()}, exit_conflicts)
    gross_buy, gross_sell = exit_.gross("BUY"), exit_.gross("SELL")
    exit_fee = exit_.fee
    fee_diff = difference(exit_fee, a.exit_fee)
    if fee_diff is not None and fee_diff != 0:
        raise ValueError(f"Выходная комиссия проекций расходится: {key}, {m}")
    reverse = reverse_mark(end.mark, gross_buy, gross_sell) if end is not None else None
    initial_gap = difference(start.mark if start else None, start_value.total)
    final_gap = difference(reverse, end_value.total)
    net = difference(end_value.total, start_value.total)

    effect_known = exit_.contributions_known if exit_.available else None
    effect_total = exit_.contributions_total
    remainder = difference(final_gap, effect_known)
    post_mark = value(reconstructed_end, {s: mark.value for s, mark in marks_exit.items()}, exit_conflicts) if (
        reconstructed_end is not None
    ) else None
    post_gap = difference(end.mark if end else None, post_mark.total if post_mark else None)
    if final_gap is not None and effect_total is not None and post_gap is not None and final_gap != post_gap + effect_total:
        raise AssertionError(f"Не замкнулось разложение оценки: {key}, {m}")

    unmarked = post_mark.missing if post_mark else ()
    block_mark = end.mark - post_mark.known if end is not None and post_mark is not None and unmarked and not (
        post_mark.conflicts
    ) else None
    block_fills = [row.trade for row in exit_.fills if row.trade.security in unmarked]
    block_nominals = [trade.nominal for trade in block_fills]
    block_buy_nominal = sum((p for p in block_nominals if p is not None), ZERO) if block_fills and None not in (
        block_nominals
    ) and all(t.side == "BUY" for t in block_fills) else None

    value_row = {
        **key.fields(), "model": m,
        "start_value_usd": exact(start_value.total), "end_value_usd": exact(end_value.total),
        "price_change_usd": exact(net), "entry_gap_usd": exact(initial_gap), "exit_gap_usd": exact(final_gap),
        "start_value_status": start_value.status, "end_value_status": end_value.status,
        "entry_gap_status": verdict(initial_gap, start_value.status == "STOP"),
        "exit_gap_status": verdict(final_gap, end_value.status == "STOP"),
        "entry_gap_bp_from_n": bp(initial_gap, a.nav_start), "exit_gap_bp_from_n": bp(final_gap, a.nav_start),
        "price_change_bp_from_n": bp(net, a.nav_start), "n_usd": exact(a.nav_start),
        "archive_entry_after_usd": exact(start.mark if start else None),
        "archive_exit_after_usd": exact(end.mark if end else None),
        "archive_exit_before_via_nominal_usd": exact(reverse),
        "entry_buy_nominal_usd": exact(entry.gross("BUY")), "entry_sell_nominal_usd": exact(entry.gross("SELL")),
        "exit_buy_nominal_usd": exact(gross_buy), "exit_sell_nominal_usd": exact(gross_sell),
        "exit_fee_usd": exact(exit_fee), "exit_fee_gap_usd": exact(fee_diff),
        "entry_price_check": entry.comparison_status, "exit_price_check": exit_.comparison_status,
        "entry_comparable_fills": sum(row.difference is not None for row in entry.fills),
        "exit_comparable_fills": sum(row.difference is not None for row in exit_.fills),
        "entry_archived_fills": len(entry.fills) if entry.available else "",
        "exit_archived_fills": len(exit_.fills) if exit_.available else "",
        "entry_absent_fills": len(entry.rows) - len(entry.fills) if entry.available else "",
        "exit_absent_fills": len(exit_.rows) - len(exit_.fills) if exit_.available else "",
        "exit_observed_trade_effect_usd": exact(effect_known),
        "exit_observed_trade_effect_bp_from_n": bp(effect_known, a.nav_start),
        "exit_full_trade_effect_usd": exact(effect_total),
        "exit_combined_remainder_usd": exact(remainder),
        "archive_exit_post_mark_gap_usd": exact(post_gap),
        "history_status": history_status,
        "entry_quantity_check": "MATCH" if reconstructed_start is not None else "UNKNOWN",
        "exit_quantity_check": ("MATCH_NEXT" if following is not None else "MATCH_COUNT_ONLY") if (
            reconstructed_end is not None and end is not None
        ) else "UNKNOWN",
        "path_unknown_held": sum(period.positions[s].path_status != "CONDITIONAL" for s in holdings if s in period.positions),
        "outside_start_positions": sum(s in period.outside for s in holdings),
        "entry_missing_prices": "|".join(start_value.missing),
        "exit_missing_prices": "|".join(end_value.missing),
        "entry_conflicting_prices": "|".join(start_value.conflicts),
        "exit_conflicting_prices": "|".join(end_value.conflicts),
    }
    outside_row = {
        **key.fields(), "model": m, "outside_start_positions": value_row["outside_start_positions"],
        "post_positions_outside_start_panel": "" if reconstructed_end is None else sum(
            s not in period.positions for s in reconstructed_end
        ),
        "post_mark_unpriced_positions": len(unmarked) if post_mark else "",
        "post_mark_unpriced_securities": "|".join(unmarked),
        "post_mark_known_usd": exact(post_mark.known if post_mark else None),
        "archive_mark_of_unpriced_block_usd": exact(block_mark),
        "buy_nominal_of_unpriced_block_usd": exact(block_buy_nominal),
        "mark_minus_nominal_of_unpriced_block_usd": exact(difference(block_mark, block_buy_nominal)),
        "post_mark_status": post_mark.status if post_mark else "UNKNOWN",
    }
    rows = list(fill_rows(key, a, "ENTRY", entry, old, reconstructed_start))
    rows.extend(fill_rows(key, a, "EXIT", exit_, holdings, reconstructed_end))
    return value_row, outside_row, rows


def calculate(inputs: Inputs) -> dict[str, list[dict]]:
    prices, executions, neighbors, outside, unknown = [], [], [], [], []
    days, transactions = defaultdict(list), defaultdict(list)
    for (year, model, day), row in sorted(inputs.daily.items()):
        days[year, model].append((day, row))
    for year, model, day in inputs.tape:
        transactions[year, model].append(day)
    for (year, number), period in sorted(inputs.periods.items()):
        previous, following = inputs.periods.get((year, number - 1)), inputs.periods.get((year, number + 1))
        marks_entry, marks_exit = boundary(previous, period), boundary(period, following)
        if following is not None:
            neighbors.extend(neighbor_rows(period.key, following.key, marks_exit))
        for model in MODELS:
            priced, extra, fills = check_account(inputs, period, previous, following, model, marks_entry, marks_exit,
                                                   days[year, model], transactions[year, model])
            prices.append(priced)
            outside.append(extra)
            executions.extend(fills)
            unknown.extend(held_rows(period, period.accounts[model]))
    return {"prices": prices, "executions": executions, "neighbors": neighbors,
            "outside": outside, "held_unknown": unknown}


def summary(root: Path, tables):
    prices, executions, neighbors, outside = (tables[name] for name in ("prices", "executions", "neighbors", "outside"))
    unique = {}
    for row in executions:
        key = tuple(row[k] for k in ("year", "model", "execution", "ordinal"))
        if key in unique and tuple(row[k] for k in ("status", "reason", "mark_usd", "model_price_usd")) != tuple(
            unique[key][k] for k in ("status", "reason", "mark_usd", "model_price_usd")
        ):
            raise ValueError(f"Разная оценка одной архивной записи на общей сессии: {key}")
        unique[key] = row
    records = list(unique.values())
    accepted = [row for row in records if row["fill_outcome"] == "FILLED" and row["fill_record"] == "PRESENT"]
    return {
        "base_sha": SOURCE_SHA,
        "manifest_sha256": hashlib.sha256((root / MANIFEST).read_bytes()).hexdigest(),
        "country": "US",
        "periods": len({(row["year"], row["period"]) for row in prices}),
        "account_intervals": len(prices),
        "account_counts": {
            field: dict(Counter(row[field] for row in prices))
            for field in ("entry_gap_status", "exit_gap_status", "entry_price_check",
                          "exit_price_check", "history_status", "exit_quantity_check")
        },
        "year_counts": {
            year: {"account_intervals": sum(row["year"] == year for row in prices),
                   "entry_exact": sum(row["year"] == year and row["entry_gap_status"] == "MATCH" for row in prices),
                   "exit_exact": sum(row["year"] == year and row["exit_gap_status"] == "MATCH" for row in prices)}
            for year in sorted({row["year"] for row in prices})
        },
        "phase_counts": {
            phase: dict(Counter(row["status"] for row in executions if row["phase"] == phase))
            for phase in ("ENTRY", "EXIT")
        },
        "unique_archived_orders": len(records),
        "unique_accepted_fills": len(accepted),
        "unique_accepted_status_counts": dict(Counter(row["status"] for row in accepted)),
        "unique_missing_mark_fills": sum(row["mark_usd"] == "" for row in accepted),
        "unique_absent_fills": len(records) - len(accepted),
        "absent_reference_statuses": dict(Counter(row["reference_status"] for row in records
                                               if row["fill_record"] != "PRESENT")),
        "neighbor_statuses": dict(Counter(row["source"] for row in neighbors)),
        "unknown_held_rows": len(tables["held_unknown"]),
        "unknown_path_account_intervals": sum(row["path_unknown_held"] > 0 for row in prices),
        "positive_outside_start": sum(row["outside_start_positions"] for row in outside),
        "post_unpriced_accounts": sum(bool(row["post_mark_unpriced_positions"]) for row in outside),
        "real_execution": "UNKNOWN",
        "market_admission": "STOP",
    }


def run(root: Path, out: Path):
    if not out.is_absolute():
        raise ValueError("Каталог результата должен быть абсолютным")
    tables = calculate(load(root))
    stats = summary(root, tables)
    text = section(stats, tables)
    out.mkdir()
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
    (out / "summary.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                                     encoding="utf-8")
    (out / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_АБСОЛЮТНЫЙ_КАТАЛОГ")
    try:
        run(Path(sys.argv[1]), Path(sys.argv[2]))
    except (ValueError, KeyError, FileNotFoundError) as error:
        raise SystemExit(f"STOP: {error}") from error

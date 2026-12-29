"""Воспроизводимые таблицы причин остановок и масок дивидендов R86."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parent))
from audit import (KEY, OUTSIDE, UNKNOWN, InvalidInput, event_key, explain_gap, iso,
                   mask_event, priority_example, require)


BASE = "908e0b2ae70ff365adea33568d6360745e4c7537"
R82 = Path("research/hq_reviews/r82/shared")
R85 = Path("research/hq_reviews/r85")
R86 = Path("research/hq_reviews/r86")
YEARS = ("2019", "2021")
KINDS = ("dividends", "splits")


def versions(root):
    manifest = R86 / "sol_3.sha256"
    files = {}
    for line in (root / manifest).read_text(encoding="utf-8").splitlines():
        digest, relative = line.split(maxsplit=1)
        path = root / relative
        require(path.is_file() and sha256(path.read_bytes()).hexdigest() == digest,
                relative, "INPUT_HASH_MISMATCH")
        files[relative] = digest
    return {"base_commit": BASE, "manifest": manifest.as_posix(), "sha256": files}


def _read(root, name):
    with (root / name).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))


def index(rows, name, key=event_key):
    indexed = {}
    for row in rows:
        k = key(row)
        require(k not in indexed, (name, *k), "DUPLICATE_KEY")
        indexed[k] = row
    return indexed


def match_keys(reference, other, label):
    different = reference.keys() ^ other.keys()
    if different:
        raise InvalidInput("/".join((label, *min(different))), "KEY_SET_MISMATCH")


def _check_calendar(root, source_events):
    calendar = index(_read(root, R82 / "calendar.csv"), "calendar",
                     key=lambda row: (row["year"], row["date"]))
    windows = index(_read(root, R82 / "schedule.csv"), "schedule",
                    key=lambda row: (row["year"], row["signal"]))
    known_signals = set()
    for year in YEARS:
        trading = sorted(row["date"] for row in calendar.values()
                         if row["year"] == year and row["trading"] == "1")
        signals = sorted(row["date"] for row in calendar.values()
                         if row["year"] == year and row["signal"] == "1")
        start = f"{int(year) - 1}-12-31"
        require(len(trading) == 253 and len(signals) == 12 and trading[0] == signals[0] == start
                and trading[-1] == f"{year}-12-31" and set(signals) <= set(trading),
                year, "INCOMPLETE_TRADING_CALENDAR")
        known_signals.update((year, signal) for signal in signals)
        for i, signal in enumerate(signals):
            key = (year, signal)
            require(key in windows, key, "MISSING_WINDOW")
            w = windows[key]
            end = signals[i + 1] if i + 1 < len(signals) else trading[-1]
            require((w["slot"], w["next_session"], w["end"]) ==
                    (str(i + 1), trading[bisect_right(trading, signal)], end),
                    key, "WINDOW_CALENDAR_MISMATCH")

        for key in source_events:
            y, signal, day, sid, kind = key
            if y != year:
                continue
            record = source_events[key]
            require(kind in KINDS and sid and sid == sid.strip(), key, "INVALID_EVENT_KEY")
            day_value = iso(day, "/".join(key))
            i = bisect_left(signals, day) - 1
            require(str(day_value.year) == year and i >= 0 and signal == signals[i]
                    and (year, day) in calendar and calendar[year, day]["trading"] == "1"
                    and record["trading"] == "1", key, "EVENT_OUTSIDE_TRADING_WINDOW")

    require(windows.keys() == known_signals, "schedule", "UNEXPECTED_START_OR_WINDOW")
    require(all(key[0] in YEARS for key in source_events), "events", "WRONG_START")


def _event_projection(rows, name):
    require(all(row["kind"] in (*KINDS, "CLOSE", "MARK") for row in rows),
            name, "UNEXPECTED_QUEUE_KIND")
    return index((row for row in rows if row["kind"] in KINDS), name)


def load(root):
    originals = index(_read(root, R82 / "events.csv"), "r82/events")
    old = index(_read(root, R85 / "results/sol_3/output/events.csv"), "r85/events")
    overlaps = index(_read(root, R85 / "acceptance/output/overlap.csv"), "r85/overlap",
                     key=lambda row: event_key(row, "event"))
    queue = _event_projection(_read(root, R86 / "queue.csv"), "r86/queue")
    recovery = _event_projection(_read(root, R86 / "shared/recovery.csv"), "r86/recovery")
    _check_calendar(root, originals)
    match_keys(originals, old, "r85/events")
    gaps = {}
    for key, row in originals.items():
        saved = old[key]
        unsupported = int(row["kind"] != "dividends" or row["status"] != "CONDITIONAL")
        require((saved["status"], saved["unsupported"], saved["scheduled"], saved["source_rows"]) ==
                (row["status"], str(unsupported), row["scheduled"] or UNKNOWN, row["rows"]),
                key, "R85_EVENT_FIELDS_CHANGED")
        if unsupported:
            gaps[key] = row
    match_keys(gaps, queue, "r86/queue")
    match_keys(gaps, recovery, "r86/recovery")
    focused = {key: row for key, row in queue.items() if row["focus"] == "1"}
    match_keys(focused, overlaps, "r85/overlap")
    require((len(originals), len(gaps), len(focused)) == (286, 40, 20),
            "event_inputs", "UNEXPECTED_PINNED_COUNTS")
    for key, row in queue.items():
        rec = recovery[key]
        require(row["reason"] == rec["reason"] == "EVENT"
                and row["focus"] == rec["focus"] == old[key]["incoming_possible"],
                key, "RECOVERY_PRIORITY_MISMATCH")
    return originals, recovery


def analyze(originals, recovery):
    histories = defaultdict(list)
    for row in originals.values():
        histories[row["year"], row["security_id"]].append(row)
    masks, gaps = [], []
    checks = Counter()
    for key, row in sorted(originals.items()):
        history = histories[row["year"], row["security_id"]]
        cutoff = [other for other in history if other["date"] < row["date"]]
        if key in recovery:
            result = explain_gap(recovery[key], row, history)
            stripped = explain_gap(recovery[key], row, cutoff)
            gaps.append(result)
            checks["gaps"] += 1
        else:
            result = mask_event(row, history)
            stripped = mask_event(row, cutoff)
            require(result is not None, key, "MISSING_MASK_CONTROL_TERMS")
            masks.append(result)
            checks["masks"] += 1
        require(result == stripped, key, "FUTURE_CUTOFF_CHANGED_ESTIMATE")
    return masks, gaps, dict(checks)


def _ratio(n, d):
    return f"{Decimal(n) / Decimal(d):.6f}" if d else None


def _metrics(rows, unit, value_field):
    known = sum(row[value_field] is not None for row in rows)
    have = [row for row in rows if row[f"{unit}_abs_error"] is not None]
    exact = sum(row[f"{unit}_exact"] for row in have)
    label = "rate" if unit == "rate_usd" else "lag"
    reason = "OK" if have else ("NO_COMPARABLE_MASKS" if known else "NO_KNOWN_TARGETS")
    return {
        f"{label}_known": known,
        f"{label}_covered": len(have),
        f"{label}_coverage": _ratio(len(have), known),
        f"{label}_exact": exact,
        f"{label}_exact_share": _ratio(exact, len(have)),
        f"{unit}_mae": _ratio(sum(row[f"{unit}_abs_error"] for row in have), len(have)),
        f"{unit}_max_abs_error": max((row[f"{unit}_abs_error"] for row in have), default=None),
        f"{label}_status": "OK" if have else UNKNOWN,
        f"{label}_reason": reason,
    }


def errors(masks):
    stats = []
    for year in (*YEARS, "ALL"):
        rows = [r for r in masks if year == "ALL" or r["year"] == year]
        cohorts = [("TOTAL", "ALL", rows)]
        cohorts.extend(
            ("PRIOR_MONTH", relation, [r for r in rows if r["month_relation"] == relation])
            for relation in ("DIFFERENT_MONTH", "SAME_MONTH", "NO_HISTORY")
        )
        if year != "ALL":
            cohorts.extend(
                ("TARGET_MONTH", month, [r for r in rows if r["target_month"] == month])
                for month in (f"{year}-{i:02d}" for i in range(1, 13))
            )
        for dimension, group, sample in cohorts:
            stats.append({
                "year": year, "dimension": dimension, "group": group, "n_masks": len(sample),
                **_metrics(sample, "rate_usd", "rate_usd"),
                **_metrics(sample, "lag_days", "lag_days"),
            })
    return stats


def _gap_counts(gaps):
    dividends = [r for r in gaps if r["kind"] == "dividends"]
    unknown = [row for row in dividends if row["rate_usd"] is None]
    outside = [row for row in dividends if row["source_payment_scope"] == OUTSIDE]
    comparable_outside = [row for row in outside if row["proxy_rate_usd"] is not None]
    return {
        "n": len(gaps), "dividends": len(dividends), "splits": len(gaps) - len(dividends),
        "unknown_dividend_rate": len(unknown), "outside_payment": len(outside),
        "admitted_rate": len(dividends) - len(unknown),
        "dividends_with_historical_rate": sum(row["prior_rate_usd"] is not None for row in dividends),
        "dividends_with_proxy": sum(row["proxy_rate_usd"] is not None for row in dividends),
        "unknown_rate_with_proxy": sum(row["proxy_rate_usd"] is not None for row in unknown),
        "unknown_rate_without_history": sum(row["prior_rate_usd"] is None for row in unknown),
        "proxy_blocked_by_split": sum(row["prior_reason"] == "INTERVENING_UNRESOLVED_SPLIT" for row in dividends),
        "outside_with_comparable_prior_rate": len(comparable_outside),
        "outside_prior_rate_exact": sum(row["proxy_rate_usd"] == row["rate_usd"] for row in comparable_outside
                                         if row["rate_usd"] is not None),
        "outside_lag_would_suggest_in_window": sum(row["proxy_payment_scope"] == "IN_WINDOW" for row in outside),
    }


def _output(value):
    if isinstance(value, Decimal):
        text = format(value, "f")
        return text.rstrip("0").rstrip(".") if "." in text else text
    return value


def normalized(row):
    return {key: _output(value) for key, value in row.items()}


def _human(value):
    result = str(_output(value))
    return result.replace(".", ",")


def chapter(stats, by_year, focus, masks):
    totals = {r["year"]: r for r in stats if r["dimension"] == "TOTAL"}
    total = totals["ALL"]
    rate_worst = max((r for r in masks if r["rate_usd_abs_error"] is not None),
                     key=lambda row: row["rate_usd_abs_error"])
    lag_worst = max((r for r in masks if r["lag_days_abs_error"] is not None),
                    key=lambda row: row["lag_days_abs_error"])
    example = next(r for r in focus if r["security_id"] == "CUSIP.713448108" and r["date"] == "2021-12-02")
    saved_focus = by_year["ALL"]["focus"]
    outside_examples = by_year["ALL"]["all"]["outside_lag_would_suggest_in_window"]
    rows = [
        "## Ставка дивиденда и срок выплаты при пропуске",
        "",
        "На календарях разработки США за 2019 и 2021 годы сверили 40 исходных остановок с разовой проекцией R86. "
        "У 28 дивидендных записей ставка и срок остаются неподтвержденными. Еще у 10 известна положительная "
        "номинальная ставка, а платеж относится к периоду за границей года. У двух сплитов не определена "
        "база пересчета. [Исходные события](../../../../r82/shared/events.csv) и "
        "[проекция штаба](../../../shared/recovery.csv)",
        "",
        "Контроль включает 246 дивидендов с известной ставкой по условной модели R82. "
        "Для каждого события $t$ скрывали его ставку и срок. Оценка $\\widehat a_t=a_p$, "
        "где $p$ - последнее подтвержденное событие того же выпуска с датой строго раньше $t$ "
        "в пределах этого же годового старта. Календарный лаг равен числу дней от события до плановой даты. "
        "Оценка лага $\\widehat L_t=L_p$ доступна при известной дате у предыдущего события. "
        "Девять контрольных событий со сроком OUTSIDE входят в проверку ставки, их точный лаг неизвестен",
        "",
        "| Год | Проверено ставок / известно | Точных ставок / проверено | Средняя абсолютная ошибка, USD на акцию | "
        "Проверено лагов / известно | Точных лагов / проверено | Средняя абсолютная ошибка, дни |",
        "|---|---:|---:|---:|---:|---:|---:|",
    ]
    for year in (*YEARS, "ALL"):
        r = totals[year]
        label = "Оба года" if year == "ALL" else year
        rows.append(
            f"| {label} | {r['rate_covered']} / {r['rate_known']} | {r['rate_exact']} / {r['rate_covered']} "
            f"| {_human(r['rate_usd_mae'])} | {r['lag_covered']} / {r['lag_known']} "
            f"| {r['lag_exact']} / {r['lag_covered']} | {_human(r['lag_days_mae'])} |"
        )
    for_months = next(r for r in stats if r["year"] == "ALL" and r["group"] == "DIFFERENT_MONTH")
    rate_percent = 100 * Decimal(total["rate_exact"]) / total["rate_covered"]
    lag_percent = 100 * Decimal(total["lag_exact"]) / total["lag_covered"]
    rows += [
        "",
        f"Все {for_months['rate_covered']} сопоставимых ставок относятся к событиям в разных месяцах. "
        f"Ставка совпала в {_human(f'{rate_percent:.1f}')}% сопоставимых случаев, "
        f"лаг - в {_human(f'{lag_percent:.1f}')}% случаев с обеими датами. "
        f"Наибольший промах ставки составил {_human(rate_worst['rate_usd_abs_error'])} USD на акцию "
        f"по {rate_worst['security_id']} на {rate_worst['date']}. Максимальный промах срока составил "
        f"{lag_worst['lag_days_abs_error']} календарных дней по {lag_worst['security_id']} "
        f"на {lag_worst['date']}. [Маски по ключам](masked.csv) и [разбивка ошибок](errors.csv)",
        "",
        f"Из 20 приоритетных событий у {saved_focus['admitted_rate']} есть ставка со сроком за пределами года, "
        f"у {saved_focus['unknown_dividend_rate']} ставка неизвестна. Для этих 16 строк подтвержденного "
        "предыдущего дивиденда по тому же коду в своем году нет. Во всей очереди из 28 дивидендов с неизвестной "
        "ставкой один получил косвенный ориентир. Еще у одного прежнюю ставку отделяет сплит с неопределенной базой",
        "",
        f"По {example['security_id']} на {example['date']} проекция сохранила "
        f"{_human(example['source_rate_usd'])} USD на акцию. Для условных 100 акций это "
        f"{_human(format(example['source_conditional_right_usd'], '.2f'))} USD возможного права. "
        f"Ставка прошлого события совпадает, его лаг {example['proxy_lag_days']} дней дает ориентир "
        f"{example['proxy_payment_date']}. Проекция указывает срок за пределами 2021 года. "
        f"Всего в {outside_examples} случаях прежний лаг дал бы дату внутри года при известном сроке за границей. "
        "[Двадцать примеров](priority_100.csv)",
        "",
        "Ошибки измерены на известных в модели дивидендах. Для неподтвержденных ставок и сроков точность "
        "самой оценки остается UNKNOWN. Возникновение права зависит от позиции, фактическое зачисление "
        "и расходуемость остаются UNKNOWN",
    ]
    return "\n".join(rows) + "\n"


def _write_csv(target, name, rows, key):
    rows = sorted(rows, key=key)
    with (target / name).open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(map(normalized, rows))


def _write_json(target, name, report):
    (target / name).write_text(json.dumps(report, ensure_ascii=False, sort_keys=True, allow_nan=False,
                                          indent=2) + "\n", encoding="utf-8")


def run(root, target):
    inputs = versions(root)
    originals, recovery = load(root)
    masks, gaps, cutoff_checks = analyze(originals, recovery)
    stats = errors(masks)
    focus = [priority_example(row) for row in gaps if row["focus"]]
    require((len(masks), len(gaps), len(focus)) == (246, 40, 20), "output", "UNEXPECTED_ROW_COUNTS")
    by_year = {}
    for year in (*YEARS, "ALL"):
        sample = [r for r in gaps if year == "ALL" or r["year"] == year]
        by_year[year] = {
            "all": _gap_counts(sample), "focus": _gap_counts([r for r in sample if r["focus"]]),
            "causes": dict(Counter(r["cause"] for r in sample)),
        }
    summary = {
        "status": "OK", "base_commit": BASE, "scope": "STATIC_US_DEVELOPMENT_EVENT_PROJECTIONS",
        "gaps": by_year, "mask_totals": {r["year"]: normalized(r) for r in stats if r["dimension"] == "TOTAL"},
        "cutoff_checks": cutoff_checks,
        "actual_position": UNKNOWN, "actual_payment_date": UNKNOWN, "actual_cash_availability": UNKNOWN,
    }
    text = chapter(stats, by_year, focus, masks)
    target.mkdir()
    _write_csv(target, "events.csv", gaps, event_key)
    _write_csv(target, "masked.csv", masks, event_key)
    _write_csv(target, "errors.csv", stats, lambda row: (row["year"], row["dimension"], row["group"]))
    _write_csv(target, "priority_100.csv", focus, event_key)
    _write_json(target, "input_versions.json", inputs)
    _write_json(target, "summary.json", summary)
    (target / "section.md").write_text(text, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    target = Path(sys.argv[2])
    try:
        run(Path(sys.argv[1]), target)
    except InvalidInput as exc:
        target.mkdir()
        _write_json(target, "summary.json", {"status": "STOP", "base_commit": BASE, "issues": [exc.issue]})
        raise SystemExit(str(exc)) from None

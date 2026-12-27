"""Доступность закрепленных цен и порядок условных остановок"""

from collections import Counter
from datetime import date


class AvailabilityError(ValueError):
    def __init__(self, status, key, reason):
        self.status = status
        self.key = key
        self.reason = reason
        super().__init__(f"{key}: {reason}")


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise AvailabilityError(status, key, reason)


def canonical_day(day):
    try:
        return isinstance(day, str) and date.fromisoformat(day).isoformat() == day
    except ValueError:
        return False


def index_rows(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row.get(field) for field in fields)
        require(all(isinstance(part, str) and bool(part) for part in key), label,
                "Неполный ключ исходной строки")
        require(key not in result, label + "/" + "/".join(key), "Дубликат ключа")
        result[key] = row
    return result


def same_keys(index, expected, label):
    extra = sorted(index.keys() - expected)
    if extra:
        raise AvailabilityError("STOP", label + "/" + "/".join(extra[0]), "Ключ вне календарной сетки")
    missing = sorted(expected - index.keys())
    if missing:
        raise AvailabilityError("UNKNOWN", label + "/" + "/".join(missing[0]), "Строка не представлена")


def calendar_keys(grid):
    require(bool(grid), "calendar", "Нет календаря", "UNKNOWN")
    signals = sorted(grid)
    signal_keys, close_keys, execution_keys = set(), set(), set()
    for i, signal in enumerate(signals):
        days, ids = grid[signal]
        require(canonical_day(signal) and days and ids and len(ids) == len(set(ids)) and
                all(isinstance(issue, str) and bool(issue) for issue in ids), "calendar/" + signal,
                "Некорректный состав окна")
        require(all(canonical_day(day) for day in days) and list(days) == sorted(set(days)) and signal < days[0],
                "calendar/" + signal, "Некорректные даты окна")
        if i + 1 < len(signals):
            require(days[-1] == signals[i + 1], "calendar/" + signal,
                    "Следующий сигнал не совпал с последним закрытием окна")
        signal_keys.update((signal, issue) for issue in ids)
        close_keys.update((signal, day, issue) for day in days for issue in ids)
        execution_keys.update((signal, days[0], issue) for issue in ids)
    return signal_keys, close_keys, execution_keys


def admitted_close(row, label):
    state = row.get("admissible")
    require(state in ("OK", "UNKNOWN"), label, "Неизвестный статус допуска цены")
    if state == "OK":
        require(bool(row.get("admissible_close_usd")), label, "У допущенной строки отсутствует цена")
    return state == "OK"


def admitted_mark(row, label):
    flag = row.get("nominal_mark_admitted")
    require(flag in ("0", "1") and row.get("active") in ("0", "1"), label, "Некорректный флаг отметки")
    if flag == "1":
        require(bool(row.get("mark_usd")), label, "У допущенной отметки отсутствует цена")
    return flag == "1"


def check_status_join(grid, marks, closes, execution, gaps, thresholds, proposed_keys):
    mark_unknown = {
        (signal, grid[signal][0][0], issue)
        for (signal, issue), row in marks.items()
        if not admitted_mark(row, f"marks/{signal}/{issue}")
    }
    close_unknown = {
        key for key, row in closes.items() if not admitted_close(row, "closes/" + "/".join(key))
    }
    execution_unknown = {
        key for key, row in execution.items() if not admitted_close(row, "execution/" + "/".join(key))
    }
    same_keys(gaps, mark_unknown | close_unknown | execution_unknown, "gap_reachability")
    same_keys(thresholds, set(gaps), "gap_thresholds")
    for key, gap in gaps.items():
        signal, _, issue = key
        threshold = thresholds[key]
        active = "ACTIVE" if marks[signal, issue]["active"] == "1" else "OLD"
        applicability = gap.get("applicability")
        expected_applicability = ("NEEDED_IF_HELD",) if active == "ACTIVE" else (
            "ZERO_AFTER_EXIT", "ZERO_WITHOUT_ENTRY",
        )
        require(
            gap.get("status") == threshold.get("source_status") == "UNKNOWN"
            and gap.get("cohort") == threshold.get("cohort") == active
            and applicability == threshold.get("baseline_applicability")
            and applicability in expected_applicability
            and bool(gap.get("signal_mark_issue")) == (key in mark_unknown)
            and bool(gap.get("close_issue")) == (key in close_unknown)
            and bool(gap.get("execution_issue")) == (key in execution_unknown),
            "gap_reachability/" + "/".join(key), "Статическая опись расходится с источниками",
        )
    for key in proposed_keys:
        row = closes.get(key)
        require(row is not None and key in close_unknown and
                gaps[key]["applicability"] == "NEEDED_IF_HELD" and
                gaps[key].get("r25_event_usability") == "STOP" and
                row.get("reason") == "CASH_FAILURE" and row.get("cash_failure") == "true",
                "proposals/" + "/".join(key), "Предложение вне неизвестной цены с денежным событием")
    expected = {key for key, row in gaps.items() if row["applicability"] == "NEEDED_IF_HELD"}
    missing = sorted(expected - proposed_keys)
    if missing:
        raise AvailabilityError("UNKNOWN", "proposals/" + "/".join(missing[0]),
                                "Нет подготовленного предложения по ключу")
    return mark_unknown, close_unknown, execution_unknown


def daily_rows(grid, marks, gaps, proposed, mark_unknown, close_unknown, execution_unknown):
    result = []
    for signal, (days, ids) in sorted(grid.items()):
        for day in days:
            keys = {(signal, day, issue) for issue in ids}
            first = day == days[0]
            daily_mark = sorted(keys & mark_unknown)
            daily_execution = sorted(keys & execution_unknown)
            daily_close = sorted(keys & close_unknown)
            proposed_today = sorted(keys & proposed)
            counts = Counter(gaps[key]["applicability"] for key in daily_close)
            mark_execution_total = len(ids) if first else 0
            active_total = sum(marks[signal, issue]["active"] == "1" for issue in ids)
            active_unknown = sum(gaps[key]["cohort"] == "ACTIVE" for key in daily_close)
            known = len(ids) - len(daily_close)
            result.append({
                "signal": signal, "date": day, "first_session": int(first),
                "mark_keys_at_signal": mark_execution_total,
                "mark_admitted": mark_execution_total - len(daily_mark), "mark_unknown": len(daily_mark),
                "execution_keys": mark_execution_total,
                "execution_admitted": mark_execution_total - len(daily_execution),
                "execution_unknown": len(daily_execution),
                "close_keys": len(ids), "active_close_keys": active_total,
                "old_close_keys": len(ids) - active_total,
                "baseline_close_admitted": known, "baseline_close_unknown": len(daily_close),
                "proposal_only_close_admitted": known, "proposal_only_close_unknown": len(daily_close),
                "active_close_unknown": active_unknown, "old_close_unknown": len(daily_close) - active_unknown,
                "price_needed_if_held": counts["NEEDED_IF_HELD"],
                "zero_after_full_exit": counts["ZERO_AFTER_EXIT"],
                "zero_without_entry": counts["ZERO_WITHOUT_ENTRY"],
                "proposal_keys": len(proposed_today), "proposals_applied": 0,
                "proposal_authorization": "NOT_GRANTED" if proposed_today else "",
                "mark_issue_ids": "|".join(key[-1] for key in daily_mark),
                "close_issue_ids": "|".join(key[-1] for key in daily_close),
                "execution_issue_ids": "|".join(key[-1] for key in daily_execution),
            })
    return result


def dependency(kind, scope, signal, issue, symbol, trigger, blocker, stage, status,
               close_date="", later_gate="", condition="", explanation=""):
    return {
        "case": kind, "scope": scope, "signal": signal, "security_id": issue, "symbol": symbol,
        "condition": condition, "trigger_date": trigger, "first_block_date": blocker,
        "first_block_stage": stage, "first_block_status": status,
        "close_date": close_date, "close_status": "UNKNOWN" if close_date else "",
        "next_decision_stop_if_held": later_gate, "explanation": explanation,
    }


def dependency_rows(grid, gaps, thresholds, exit_trace, proposed_keys):
    signals = sorted(grid)
    next_signal = dict(zip(signals[:-1], signals[1:], strict=True))
    result = [dependency(
        "ANNUAL_ADMISSION", "Годовой запуск", signals[0], "", "", signals[0], signals[0],
        "Допуск", "STOP", condition="Попытка годового вызова на рыночной сетке",
        explanation="Все 72 слота NOT_GRANTED, остановка до вызова решения",
    )]
    if "2020-02-28" in grid and grid["2020-02-28"][0][0] == "2020-03-02":
        result.append(dependency(
            "STRICT_CONTINUATION", "Строгий вариант", "2020-02-28", "", "FE", "2020-03-02", "2020-03-02",
            "Право и поступление", "STOP",
            condition="Продолжение строгой реконструкции после 28 февраля",
            explanation="Неподтвержденная дата зачисления FE и неполнота состава реальных событий",
        ))
    for (signal, execution, issue), row in sorted(exit_trace.items()):
        if row.get("status") != "STOP_AT_NEXT_SIGNAL_IF_HELD":
            continue
        next_day = next_signal.get(signal)
        if next_day is None:
            continue
        result.append(dependency(
            "REQUIRED_EXIT_REJECTED", "PLAN_CLOSE", signal, issue, row["symbol"], execution, next_day,
            "Следующее решение", "STOP", later_gate=next_day,
            condition="Положительный остаток перед обязательной продажей",
            explanation=(
                f"Цена {row['execution_cents']} центов ниже лимита {row['sell_limit_cents']} центов. "
                "До следующего сигнала сохраненный остаток подлежит оценке"
            ),
        ))
    for key, row in sorted(gaps.items()):
        signal, day, issue = key
        threshold = thresholds[key]
        label = "PLAN_CLOSE"
        kind = threshold["condition"]
        if key in proposed_keys:
            result.append(dependency(
                "ACTIVE_EVENT_IF_HELD", label, signal, issue, row["symbol"], day, day,
                "Права до оценки Close", row["r25_event_usability"], close_date=day,
                condition="Положительный остаток перед закрытием, более ранние ворота пройдены",
                explanation=(
                    "Непринятое денежное событие проверяется до оценки Close. Предложение SCENARIO_ONLY "
                    "сохраняет оба исходных статуса и требует совместного допуска"
                ),
            ))
        elif kind == "FIRST_EXIT_WINDOW_IF_SALE_REFUSED":
            first_exit = threshold["first_exit_session"]
            next_day = threshold["stop_at_next_signal_if_first_exit_refused"]
            result.extend([
                dependency(
                    "OMITTED_REQUIRED_EXIT", label, signal, issue, row["symbol"], signal, signal,
                    "Проверка пакета", "STOP", close_date=day,
                    condition="Обязательная продажа пропущена при нулевой цели и положительном остатке",
                    explanation="Проверка пакета останавливается на сигнале. Отсутствие самой цели дает UNKNOWN",
                ),
                dependency(
                    "PRICE_AFTER_REQUIRED_EXIT_REFUSAL", label, signal, issue, row["symbol"], first_exit, day,
                    "Права до оценки Close", row["r25_event_usability"], close_date=day,
                    later_gate=next_day,
                    condition=(
                        "Положительный остаток на первом выходе, ухудшение только цены продажи "
                        f"свыше {threshold['first_exit_refused_above_cents']} центов или "
                        f"{threshold['first_exit_refused_above_bp']} б.п., цена остается положительной"
                    ),
                    explanation=(
                        "Отказ сохраняет остаток на текущий месяц. При владении денежное событие "
                        "останавливает зависимый шаг раньше оценки Close в ту же сессию"
                    ),
                ),
            ])
        elif kind == "AFTER_FIRST_EXIT_WINDOW" and (
            row.get("r25_event_type") == "splits" or row.get("signal_mark_issue")
        ):
            change_basis = row.get("r25_event_type") == "splits"
            next_day = threshold["stop_at_next_signal_if_first_exit_refused"]
            change_name = "измененная база на корпоративном событии" if change_basis else "пропуск отметки и двух цен"
            result.append(dependency(
                "BASIS_AFTER_EARLIER_EXIT" if change_basis else "MISSING_MARK_AFTER_EARLIER_EXIT",
                label, signal, issue, row["symbol"], threshold["first_exit_session"], next_day,
                "Следующее решение", "STOP", close_date=day, later_gate=next_day,
                condition=(
                    "Отказ первой обязательной продажи положительного остатка. Порог строго выше "
                    f"{threshold['first_exit_refused_above_cents']} центов или "
                    f"{threshold['first_exit_refused_above_bp']} б.п."
                ),
                explanation=(
                    f"STOP раньше позднего пробела ({change_name}). После успешного полного выхода "
                    "положительного остатка нет. При гипотетическом положительном остатке на поздней дате "
                    + ("права блокируют сессию до оценки Close" if change_basis else
                       f"отметка UNKNOWN уже на сигнале {signal}")
                ),
            ))
    return sorted(result, key=lambda row: (row["first_block_date"], row["case"], row["close_date"]))


def availability_tables(grid, marks, closes, execution, gap_rows, thresholds, exit_trace, proposed_keys):
    """Отчет по входным строкам, без применения предложений и расчета состояний"""
    signal_fields = ("signal", "security_id")
    close_fields = ("signal", "date", "security_id")
    execution_fields = ("signal", "execution", "security_id")
    signal_keys, close_keys, execution_keys = calendar_keys(grid)
    mark_index = index_rows(marks, signal_fields, "marks")
    close_index = index_rows(closes, close_fields, "closes")
    execution_index = index_rows(execution, close_fields, "execution")
    gap_index = index_rows(gap_rows, close_fields, "gap_reachability")
    thresholds_index = index_rows(thresholds, close_fields, "gap_thresholds")
    trace_index = index_rows(exit_trace, execution_fields, "exit_trace")
    same_keys(mark_index, signal_keys, "marks")
    same_keys(close_index, close_keys, "closes")
    same_keys(execution_index, execution_keys, "execution")
    same_keys(trace_index, execution_keys, "exit_trace")
    gaps = check_status_join(grid, mark_index, close_index, execution_index, gap_index,
                             thresholds_index, proposed_keys)
    return {
        "daily_availability.csv": daily_rows(grid, mark_index, gap_index, proposed_keys, *gaps),
        "first_dependencies.csv": dependency_rows(grid, gap_index, thresholds_index, trace_index, proposed_keys),
    }

"""Разность счетов на общей хронологии подтвержденных закрытий"""

from collections import Counter


class HistoryError(ValueError):
    def __init__(self, key, reason):
        super().__init__(reason)
        self.key = key


FIELDS = ("targets", "orders", "composition", "quantities", "rights", "free_cash", "nav")
PARTS = ("price_move", "earned", "negative_fees")


def differences(left, right):
    on_signal = left["targets"] is not None
    return dict(targets=(left["targets"] != right["targets"]) if on_signal else None,
                orders=left["orders"] != right["orders"],
                composition=left["stock"].keys() != right["stock"].keys(),
                quantities=left["stock"] != right["stock"], rights=left["rights"] != right["rights"],
                free_cash=left["free_cash_micro"] != right["free_cash_micro"],
                nav=left["nav_micro"] != right["nav_micro"])


def observed(day, confirmed=None):
    return dict(status="OK", date=day, confirmed_close=confirmed or day)


def missing():
    return dict(status="NOT_OBSERVED", date=None, confirmed_close=None)


def checkpoints(rows, initial_date, initial_gap, first_close, second_signal):
    codes = ("nav_diff_micro", *(f"cumulative_{name}_diff_micro" for name in PARTS),
             "reconstructed_nav_diff_micro", "residual_micro")
    by_date = {row["date"]: row for row in rows}
    initial = dict(date=initial_date, status="OK", nav_diff_micro=initial_gap,
                   **{f"cumulative_{name}_diff_micro": 0 for name in PARTS},
                   reconstructed_nav_diff_micro=initial_gap, residual_micro=0)
    result = {"initial": initial}
    final_date = rows[-1]["date"] if rows else None
    for name, when in (("first_close", first_close), ("before_second_signal", second_signal),
                       ("last_common_close", final_date)):
        if when in by_date:
            result[name] = dict(status="OK", date=when, **{key: by_date[when][key] for key in codes})
        else:
            result[name] = dict(status="UNKNOWN", date=when, reason="NOT_REACHED",
                                **dict.fromkeys(codes))
    return result


def compare_history(year, pair, left_rows, right_rows, *, initial_date, first_close,
                    second_signal, initial_gap=0, rights_scope="IDENTITIES"):
    """Рассчитать наблюдаемые различия и сверить их с разложением в микро-USD"""
    if len(left_rows) != len(right_rows):
        raise HistoryError(pair, "Разные границы двух историй")
    first = {name: missing() for name in FIELDS}
    first_equal, first_zero = missing(), missing()
    counts = Counter(dict.fromkeys((f"{name}_differences" for name in FIELDS), 0))
    counts.update(equal_quantities_different_nav=0, equal_count_different_composition=0,
                  later_target_differences=0, later_order_differences=0, observed_signals=0)
    rows, leader_changes, zero_returns = [], [], []
    cumulative = dict.fromkeys(PARTS, 0)
    previous_date, previous_gap = initial_date, initial_gap
    last_direction, last_leader_date = 0, None

    for left, right in zip(left_rows, right_rows, strict=True):
        when, signal = left["date"], left["signal"]
        key = f"{year}/{pair}/{when}"
        if right["date"] != when or right["signal"] != signal or when <= previous_date:
            raise HistoryError(key, "Разные или непоследовательные даты")
        if (left["targets"] is None) != (right["targets"] is None):
            raise HistoryError(key, "Цели даны только для одной книги на сигнале")
        diff = differences(left, right)
        if left["targets"] is not None:
            counts["observed_signals"] += 1
            if when != first_close:
                counts["later_target_differences"] += int(diff["targets"])
                counts["later_order_differences"] += int(diff["orders"])
        for name, changed in diff.items():
            if changed:
                counts[f"{name}_differences"] += 1
                if first[name]["status"] != "OK":
                    first[name] = observed(signal if name in ("targets", "orders") else when, when)
        same_number = len(left["stock"]) == len(right["stock"])
        counts["equal_count_different_composition"] += int(same_number and diff["composition"])
        counts["equal_quantities_different_nav"] += int(not diff["quantities"] and diff["nav"])
        if first["quantities"]["status"] == "OK" and not diff["quantities"] and first_equal["status"] != "OK":
            first_equal = observed(when)

        gap = left["nav_micro"] - right["nav_micro"]
        day_parts = {name: left[f"{name}_micro"] - right[f"{name}_micro"] for name in PARTS}
        for name, amount in day_parts.items():
            cumulative[name] += amount
        reconstructed = initial_gap + sum(cumulative.values())
        if gap != reconstructed or gap - previous_gap != sum(day_parts.values()):
            raise HistoryError(key, "Разность NAV расходится с дневными статьями")
        direction = (gap > 0) - (gap < 0)
        if direction:
            leader = pair.split("-")[0 if direction > 0 else 1]
            if last_direction and direction != last_direction:
                leader_changes.append(dict(date=when, previous_leader_date=last_leader_date,
                                           leader=leader, nav_diff_micro=gap))
            last_direction, last_leader_date = direction, when
        else:
            leader = "TIE"
            if previous_gap != 0 and first["nav"]["status"] == "OK":
                zero_returns.append(when)
                if first_zero["status"] != "OK":
                    first_zero = observed(when)

        rows.append(dict(year=year, pair=pair, date=when, signal=signal,
                         left_nav_micro=left["nav_micro"], right_nav_micro=right["nav_micro"],
                         nav_diff_micro=gap, daily_nav_diff_micro=gap - previous_gap,
                         free_cash_diff_micro=left["free_cash_micro"] - right["free_cash_micro"],
                         **{f"{name}_diff_micro": value for name, value in day_parts.items()},
                         **{f"cumulative_{name}_diff_micro": value for name, value in cumulative.items()},
                         reconstructed_nav_diff_micro=reconstructed, residual_micro=gap - reconstructed,
                         **{f"{name}_different": value for name, value in diff.items()},
                         equal_position_count=same_number, leader=leader))
        previous_date, previous_gap = when, gap

    marks = checkpoints(rows, initial_date, initial_gap, first_close, second_signal)
    if first_equal["status"] == "OK":
        equal_row = next(row for row in rows if row["date"] == first_equal["date"])
        first_equal["nav_diff_micro"] = equal_row["nav_diff_micro"]
    totals = (dict(nav_diff_micro=previous_gap, residual_micro=rows[-1]["residual_micro"],
                   **{f"{name}_diff_micro": value for name, value in cumulative.items()})
              if rows else {})
    return dict(status="OK" if rows else "UNKNOWN", year=year, pair=pair, through=previous_date,
                transitions=len(rows), initial_nav_diff_micro=initial_gap, rights_scope=rights_scope,
                first_difference=first, first_quantities_reunited=first_equal, first_nav_gap_closed=first_zero,
                counts=dict(counts), leader_changes=leader_changes, zero_returns=zero_returns,
                checkpoints=marks, rows=rows, totals=totals)

"""Календарные коэффициенты до допуска сценария к счетам"""

from bisect import bisect_left
from decimal import Decimal

from adapter import END, MICRO, amount_micro, require

DELAYS = (0, 1, 5)
SHARES = 100


def as_usd(micro):
    return format(Decimal(micro) / MICRO, "f")


def calendar_sensitivity(scenario, grid):
    days = [day for closes, _ in grid.values() for day in closes]
    require(days[-1] == END, "calendar", "CALENDAR_END_MISMATCH")
    sessions = {day: index for index, day in enumerate(days)}
    signals = list(grid)
    summary, markers = [], []
    for key, event in sorted(scenario.items()):
        signal, origin, planned = event["signal"], event["date"], event["scheduled"]
        require(origin in sessions and origin in grid[signal][0], key, "ORIGIN_OUTSIDE_WINDOW")
        origin_pos = sessions[origin]
        base_pos = bisect_left(days, planned)
        require(base_pos >= origin_pos, key, "PAY_PLAN_BEFORE_ORIGIN")
        amount = SHARES * amount_micro(event["historical_share_usd"], key)
        identity = dict(key=key, symbol=event["symbol"], date_ex=origin, planned=planned, shares=SHARES,
                        amount_micro=amount, amount_usd=as_usd(amount))
        for delay in DELAYS:
            # Сдвиг за границу учитывается только до последнего заданного закрытия
            pay_pos = min(base_pos + delay, len(days))
            pending_closes = pay_pos - origin_pos
            pay_close = days[pay_pos] if pay_pos < len(days) else None
            first_open = days[pay_pos + 1] if pay_pos + 1 < len(days) else None
            first_signal = next((point for point in signals if pay_close and point >= pay_close), None)
            pending_signals = [point for point in signals if origin <= point and (pay_close is None or point < pay_close)]
            summary.append(dict(
                **identity, delay_sessions=delay, timing_status="MODEL_CLOSE" if pay_close else "AFTER_HORIZON",
                model_pay_close=pay_close or "UNKNOWN", first_later_open=first_open or "UNKNOWN",
                first_cash_signal=first_signal or "UNKNOWN", first_cash_execution=grid[first_signal][0][0] if first_signal else "UNKNOWN",
                pending_closes_through_horizon=pending_closes, pending_signal_dates=len(pending_signals),
                open_right_exposure_micro_usd_sessions=amount * pending_closes,
                open_right_exposure_change_micro_usd_sessions=amount * (pay_pos - base_pos),
                open_right_exposure_usd_sessions=as_usd(amount * pending_closes),
                open_right_exposure_change_usd_sessions=as_usd(amount * (pay_pos - base_pos)),
                year_end_open_right_micro=amount if not pay_close else 0,
                full_wait_sessions=pending_closes if pay_close else "UNKNOWN", actual_spendability="UNKNOWN",
            ))
            for point in signals:
                execution = grid[point][0][0]
                baseline = days[base_pos] if base_pos < len(days) else None
                for phase, date in (("SIGNAL_CLOSE", point), ("EXECUTION_OPEN", execution), ("EXECUTION_CLOSE", execution)):
                    born = origin < date if phase == "EXECUTION_OPEN" else origin <= date
                    cash = int(born and bool(pay_close) and (pay_close < date if phase == "EXECUTION_OPEN" else pay_close <= date))
                    main = int(born and bool(baseline) and (baseline < date if phase == "EXECUTION_OPEN" else baseline <= date))
                    reserve = int(bool(pay_close) and pay_close <= point)
                    base_reserve = int(bool(baseline) and baseline <= point)
                    markers.append(dict(
                        **identity, delay_sessions=delay, signal=point, execution=execution, phase=phase, date=date,
                        cash_cumulative_micro=amount * cash, cash_delta_vs_on_time_micro=amount * (cash - main),
                        open_right_micro=amount * (int(born) - cash), open_right_delta_vs_on_time_micro=amount * (main - cash),
                        cash_at_reserve_micro=amount * reserve, reserve_cash_delta_vs_on_time_micro=amount * (reserve - base_reserve),
                        model_only=True, actual_spendability="UNKNOWN",
                    ))
    return summary, markers

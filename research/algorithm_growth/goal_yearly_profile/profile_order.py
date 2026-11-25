"""Общий годовой коридор для дневного счета SPY."""

from decimal import Decimal as D, ROUND_CEILING, ROUND_HALF_UP

from drawdown_guard import endpoint_margins


def equity_at_fraction(valuation, current_equity, fraction, fee):
    """Стоимость лотов, дающая указанную долю после комиссии при оценке на сигнале."""
    if fraction * valuation >= current_equity:
        return fraction * (valuation + fee * current_equity) / (1 + fraction * fee)
    return fraction * (valuation - fee * current_equity) / (1 - fraction * fee)


def safe_order(signal, shares, setup):
    value = shares * signal.price
    budget = max(0, setup.budget - signal.prior_misses)
    if min(endpoint_margins(
        signal.nav, signal.equity + value, abs(value) * setup.fee, signal.watermark_ratio,
        setup.reserve(budget), setup.cap, setup.low, setup.high,
    )) < 0:
        return False
    if shares and budget:
        return min(endpoint_margins(
            signal.nav, signal.equity, D(0), signal.watermark_ratio,
            setup.reserve(budget - 1), setup.cap, setup.low, setup.high,
        )) >= 0
    return True


def choose_profile(centres, half_width, stock_limit, setup, stock_order, *, dynamic_preference=None):
    """Календарь держится центра; динамика сохраняет разрешенную часть запроса."""
    def choose(signal):
        centre = centres[signal.month // 12]
        lower, upper = max(D(0), centre - half_width), min(D(1), centre + half_width)
        held = signal.equity / signal.price
        valuation = signal.nav
        fee = setup.fee
        lo = equity_at_fraction(valuation, signal.equity, lower, fee)
        hi = equity_at_fraction(valuation, signal.equity, upper, fee)
        max_quote = min(hi, max(signal.equity, stock_limit * signal.cpi_factor), valuation)
        original, details = (
            dynamic_preference(signal) if dynamic_preference is not None
            else (equity_at_fraction(valuation, signal.equity, centre, fee), {})
        )
        ideal = min(max(original, lo), max_quote)
        lower_units = int((lo / signal.price).to_integral_value(rounding=ROUND_CEILING))
        upper_units = int(max_quote / signal.price)
        rounded = int((ideal / signal.price).to_integral_value(rounding=ROUND_HALF_UP))
        wanted = min(upper_units, max(lower_units, rounded))

        def planned(units):
            target = D(0) if units == 0 else (D(units) + D('.5')) * signal.price
            # Котировка внутри бакета предотвращает потерю лота при target/NAV и обратно
            orders = [] if units == held else stock_order(target, signal.price, held, valuation, signal.settled, fee)
            quantity = orders[0][1] if orders else D(0)
            return target, quantity

        target, change = planned(wanted)
        guard_adjusted = not safe_order(signal, change, setup)
        impossible = False
        if guard_adjusted:
            zero_target, exit_change = planned(0)
            impossible = not safe_order(signal, exit_change, setup)
            target, change = zero_target, exit_change
            if not impossible:
                # Минимальный запас безопасности убывает с числом лотов после исполнения
                left, right = 0, wanted
                while right - left > 1:
                    middle = (left + right) // 2
                    option, amount = planned(middle)
                    if safe_order(signal, amount, setup):
                        left = middle
                        target, change = option, amount
                    else:
                        right = middle
        executed_value = change * signal.price
        projected = (signal.equity + executed_value) / (valuation - abs(executed_value) * fee)
        assert projected <= upper or impossible
        return target, {
            **details,
            'keep_current_lots': change == 0,
            'planned_share_delta': change,
            'profile_center_fraction': centre,
            'profile_lower_fraction': lower,
            'profile_upper_fraction': upper,
            'profile_projected_fraction': projected,
            'profile_lower_not_reached': projected < lower,
            'profile_clipped_original_target': original < lo or original > max_quote,
            'profile_guard_reduced_order': guard_adjusted,
            'profile_guard_no_admissible_order': impossible,
        }
    return choose

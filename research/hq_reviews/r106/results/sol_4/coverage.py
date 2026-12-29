"""Границы восстановления ценовых рядов по агрегатам одного сигнала."""

CURRENT_SESSIONS = 253


def _ceil_divide(numerator, denominator):
    return -(-numerator // denominator)


def _small_gap_bounds(count, total, cap, required_maximum, budget):
    """Границы числа рядов с 2..budget пропусками среди рядов с несколькими."""
    if count == 0 or budget >= cap:
        return count, count

    # u рядов имеют более budget пропусков. Нулевое u проверяется отдельно
    zero_feasible = (
        required_maximum <= budget
        and 2 * count + max(0, required_maximum - 2) <= total <= budget * count
    )
    min_positive = max(1, _ceil_divide(total - budget * count, cap - budget))
    extra = max(0, required_maximum - (budget + 1))
    max_positive = min(count, (total - 2 * count - extra) // (budget - 1))
    if min_positive <= max_positive:
        min_large = 0 if zero_feasible else min_positive
        return count - max_positive, count - min_large
    if zero_feasible:
        return count, count
    raise ValueError("STOP невозможное распределение пропущенных сессий")


def repair_bounds(days, p, x60, one_gap, many_gaps, gap_sessions, tail_min, tail_sum):
    """Вернуть точные границы для отдельного агрегированного месяца.

    Статус технического X60 при условии получения всех недостающих отметок.
    Перекрытия рядов между месяцами и идентичность выпусков неизвестны.
    """
    required = (days, p, x60, one_gap, many_gaps, gap_sessions, tail_sum)
    if any(value is None for value in required):
        raise ValueError("UNKNOWN обязательный счетчик ценового окна")
    if any(type(value) is not int or value < 0 for value in required) or days < CURRENT_SESSIONS:
        raise ValueError("STOP неверный счетчик или длина ценового окна")
    incomplete = one_gap + many_gaps
    if x60 + incomplete != p:
        raise ValueError("STOP P не равно сумме полных и неполных рядов")
    if p == 0:
        if tail_min is not None or any((gap_sessions, tail_sum)):
            raise ValueError("STOP метрики хвоста для пустого множества")
        cap = required_maximum = 0
    else:
        if tail_min is None:
            raise ValueError("UNKNOWN минимальная длина непрерывного участка")
        if type(tail_min) is not int or not CURRENT_SESSIONS <= tail_min <= days:
            raise ValueError("STOP длина непрерывного участка выходит за границы окна")
        cap = days - tail_min
        deficit_sum = p * days - tail_sum
        if not incomplete:
            if cap or deficit_sum or gap_sessions:
                raise ValueError("STOP у полностью покрытых рядов есть пропуски")
            required_maximum = 0
        else:
            if (not cap or not cap + incomplete - 1 <= deficit_sum <= incomplete * cap
                    or not one_gap + 2 * many_gaps <= gap_sessions <= one_gap + many_gaps * cap
                    or deficit_sum < gap_sessions):
                raise ValueError("STOP несовместимы сумма пропусков и непрерывные участки")
            required_maximum = max(1, cap - (deficit_sum - gap_sessions))
            feasible_maximum = min(cap, gap_sessions - one_gap - 2 * (many_gaps - 1)) if many_gaps else 1
            if required_maximum > feasible_maximum:
                raise ValueError("STOP минимум хвоста несовместим с числом пропусков")

    result = {
        "incomplete": incomplete, "current_tail_cap": days - CURRENT_SESSIONS,
        "max_gaps_from_tail": cap, "required_max_gaps_from_tail_sum": required_maximum,
        "recover_1": one_gap,
    }
    for budget in (2, 4, 5):
        lo, hi = _small_gap_bounds(many_gaps, gap_sessions - one_gap, cap, required_maximum, budget)
        result[f"recover_le{budget}_lower"] = one_gap + lo
        result[f"recover_le{budget}_upper"] = one_gap + hi
    result["recover_exact2_lower"] = result["recover_le2_lower"] - one_gap
    result["recover_exact2_upper"] = result["recover_le2_upper"] - one_gap
    result["recover_exact5_outer_lower"] = max(0, result["recover_le5_lower"] - result["recover_le4_upper"])
    result["recover_exact5_outer_upper"] = result["recover_le5_upper"] - result["recover_le4_lower"]
    return result

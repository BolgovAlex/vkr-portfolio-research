"""Точные разложения перехода full и границы для неизвестной корзины."""


FULL_FIELDS = ('full_kept', 'full_broken', 'full_absent', 'full_unknown', 'full_excluded',
               'full_no_positive', 'full_exit_positive')
PRICE_CELLS = ('kept_positive', 'broken_positive', 'off_positive', 'broken_no_positive',
               'off_row_no_positive', 'absent_no_positive')


def _natural(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if type(value) is not int or value < 0:
        raise ValueError(f'STOP INVALID_COUNT {label}')
    return value


def overlap_bounds(total, marked, held):
    """Точные границы пересечения двух подмножеств заданного конечного множества."""
    _natural(total, 'total')
    _natural(marked, 'marked')
    _natural(held, 'held')
    if marked > total:
        raise ValueError('STOP MARKED_EXCEEDS_TOTAL')
    if held > total:
        raise ValueError('UNKNOWN HELD_EXCEEDS_TOTAL')
    return max(0, held - (total - marked)), min(held, marked)


def classify_full(initial_full, transition):
    """Пересекает сохранение допуска full с положительным PRC на следующей дате."""
    _natural(initial_full, 'initial_full')
    if transition is None:
        raise ValueError('UNKNOWN transition')
    if not isinstance(transition, dict) or set(transition) != set(FULL_FIELDS):
        raise ValueError('STOP INVALID_FULL_TRANSITION_FIELDS')
    kept, broken, absent, unknown, excluded, no_positive, exit_positive = (
        _natural(transition[key], key) for key in FULL_FIELDS)
    if kept + broken + absent + unknown + excluded != initial_full:
        raise ValueError('STOP FULL_PARTITION_MISMATCH')
    if exit_positive > unknown + excluded:
        raise ValueError('STOP FULL_EXIT_POSITIVE_EXCEEDS_OBSERVED_ROWS')
    off_row_no_positive = unknown + excluded - exit_positive
    broken_no_positive = no_positive - absent - off_row_no_positive
    if not 0 <= broken_no_positive <= broken:
        raise ValueError('STOP FULL_NO_POSITIVE_MISMATCH')
    return {
        'kept_positive': kept, 'broken_positive': broken - broken_no_positive, 'off_positive': exit_positive,
        'broken_no_positive': broken_no_positive, 'off_row_no_positive': off_row_no_positive,
        'absent_no_positive': absent,
    }


def blank_bounds(cells, next_negative, next_zero, next_blank):
    """Границы пустого PRC отдельно в списке и среди строк вне него."""
    total = sum(_natural(value, name) for name, value in (
        ('next_negative', next_negative), ('next_zero', next_zero), ('next_blank', next_blank)))
    broken = _natural(cells['broken_no_positive'], 'broken_no_positive')
    outside = _natural(cells['off_row_no_positive'], 'off_row_no_positive')
    absent = _natural(cells['absent_no_positive'], 'absent_no_positive')
    if broken > total:
        raise ValueError('STOP BROKEN_NONPOSITIVE_EXCEEDS_NEXT_CANDIDATES')
    lo, hi = overlap_bounds(total, next_blank, broken)
    return {'broken_blank_lower': lo, 'broken_blank_upper': hi,
            'off_row_blank_lower': 0, 'off_row_blank_upper': outside,
            'no_row_or_blank_lower': absent + lo, 'no_row_or_blank_upper': absent + hi + outside}


def holdings_witness(cells, held, held_no_positive):
    """Достигать заданного числа удерживаемых без PRC можно выбором внутри шести классов."""
    sizes = {key: _natural(cells[key], key) for key in PRICE_CELLS}
    positive = sum(sizes[key] for key in PRICE_CELLS[:3])
    no_positive = sum(sizes[key] for key in PRICE_CELLS[3:])
    lo, hi = overlap_bounds(positive + no_positive, no_positive, held)
    _natural(held_no_positive, 'held_no_positive')
    if not lo <= held_no_positive <= hi:
        raise ValueError('STOP INFEASIBLE_HOLDINGS_WITNESS')
    result = {}
    for keys, remaining in ((PRICE_CELLS[:3], held - held_no_positive), (PRICE_CELLS[3:], held_no_positive)):
        for key in keys:
            selected = min(remaining, sizes[key])
            result[key] = selected
            remaining -= selected
    return result

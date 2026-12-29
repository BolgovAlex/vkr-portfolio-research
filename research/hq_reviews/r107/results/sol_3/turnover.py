"""Тождества для подсчета переходов и повторных входов по численностям."""


DEPTHS = (1, 12, 61, 62)


def _natural(value, label):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f'STOP INVALID_COUNT {label}')
    return value


def sum_known(*values):
    return None if None in values else sum(values)


def difference(a, b):
    return None if a is None or b is None else a - b


def _equal_if_known(actual, expected, label):
    if actual is not None and expected is not None and actual != expected:
        raise ValueError(f'STOP INCONSISTENT_PAIR {label}')


def _at_most_if_known(actual, upper, label):
    if actual is not None and upper is not None and actual > upper:
        raise ValueError(f'STOP INCONSISTENT_PAIR {label}')


def validate_pair(start, end, changes, next_first, next_back):
    """Проверяет численности по одной существующей соседней паре."""
    if not isinstance(start, dict) or set(start) != set(DEPTHS) or not isinstance(end, dict) or set(end) != set(DEPTHS):
        raise ValueError('STOP INVALID_DEPTH_COUNTS')
    fields = {'retained', 'arrivals', *(f'lost{k}' for k in DEPTHS)}
    if not isinstance(changes, dict) or set(changes) != fields:
        raise ValueError('STOP INVALID_CHANGE_COUNTS')
    for key in DEPTHS:
        _natural(start[key], f'start.n{key}')
        _natural(end[key], f'end.n{key}')
    for key, value in changes.items():
        _natural(value, key)
    _natural(next_first, 'next_first')
    _natural(next_back, 'next_back')
    for shallower, deeper in zip(DEPTHS, DEPTHS[1:]):
        _at_most_if_known(start[deeper], start[shallower], f'start.n{deeper}')
        _at_most_if_known(end[deeper], end[shallower], f'end.n{deeper}')
        _at_most_if_known(changes[f'lost{deeper}'], changes[f'lost{shallower}'], f'lost{deeper}')
    for depth in DEPTHS:
        loss = changes[f'lost{depth}']
        _at_most_if_known(loss, start[depth], f'lost{depth}>n{depth}')
        _at_most_if_known(difference(start[depth], loss), end[depth], f'continued.n{depth}')
    _equal_if_known(start[1], sum_known(changes['retained'], changes['lost1']), 'departure_partition')
    _equal_if_known(end[1], sum_known(changes['retained'], changes['arrivals']), 'arrival_partition')
    _equal_if_known(changes['arrivals'], sum_known(next_first, next_back), 'entrant_partition')
    _equal_if_known(end[62], difference(start[61], changes['lost61']), 'continuity_61_to_62')
    return 'UNKNOWN' if any(value is None for value in (
        *start.values(), *end.values(), *changes.values(), next_first, next_back)) else 'OK'


def entry_counts(first, arrivals, unique, first_seen_in_panel, returned_in_panel):
    """Разлагает входы внутри окна, исключая первое состояние из потока."""
    for label, value in (('first', first), ('arrivals', arrivals), ('unique', unique),
                         ('first_seen_in_panel', first_seen_in_panel), ('returned_in_panel', returned_in_panel)):
        _natural(value, label)
    counted_appearances = sum_known(first, arrivals)
    inside = difference(counted_appearances, unique)
    first_inside = difference(unique, first)
    from_before = difference(returned_in_panel, inside)
    if any(value is not None and value < 0 for value in (inside, first_inside, from_before)):
        raise ValueError('STOP INCONSISTENT_WINDOW_ENTRANTS')
    if arrivals is not None and sum_known(first_seen_in_panel, returned_in_panel) not in (None, arrivals):
        raise ValueError('STOP WINDOW_ARRIVALS_PARTITION')
    if first_inside is not None and sum_known(first_seen_in_panel, from_before) not in (None, first_inside):
        raise ValueError('STOP WINDOW_FIRST_APPEARANCE_PARTITION')
    return {'state_plus_arrivals': counted_appearances, 'first_inside_after_initial': first_inside,
            'returns_inside_window': inside, 'returns_after_prehistory': from_before}

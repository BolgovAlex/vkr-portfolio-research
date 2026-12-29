"""Точные границы потерь при неизвестном составе удерживаемых позиций."""


def _count(value, name):
    if value is None:
        raise ValueError(f'UNKNOWN {name}')
    if type(value) is not int or value < 0:
        raise ValueError(f'STOP INVALID_COUNT {name}')
    return value


def held_loss_bounds(population, departures, held):
    """Границы пересечения удерживаемых и выбывших внутри исходного множества."""
    _count(population, 'population')
    _count(departures, 'departures')
    _count(held, 'held')
    if departures > population:
        raise ValueError('STOP DEPARTURES_EXCEED_POPULATION')
    if held > population:
        raise ValueError('UNKNOWN HELD_EXCEEDS_X60')
    return max(0, held - (population - departures)), min(held, departures)


def arrangement(population, departures, held, held_departures):
    """Заполнение четырех ячеек для любого допустимого числа удерживаемых выходов."""
    lower, upper = held_loss_bounds(population, departures, held)
    _count(held_departures, 'held_departures')
    if not lower <= held_departures <= upper:
        raise ValueError('STOP INFEASIBLE_HOLDINGS_ARRANGEMENT')
    return {
        'held_departures': held_departures,
        'held_retained': held - held_departures,
        'unheld_departures': departures - held_departures,
        'unheld_retained': population - departures - (held - held_departures),
    }


def extra_cells(extra, prior_spell, one_source, both):
    """Разбиение новых к H60 строк по двум признакам из исходной таблицы."""
    _count(extra, 'extra')
    _count(prior_spell, 'prior_spell')
    _count(one_source, 'one_source')
    _count(both, 'both')
    if max(prior_spell, one_source) > extra:
        raise ValueError('STOP INCONSISTENT_EXTRA_MARGINS')
    lo, hi = held_loss_bounds(extra, prior_spell, one_source)
    if not lo <= both <= hi:
        raise ValueError('STOP INCONSISTENT_EXTRA_OVERLAP')
    return {
        'prior_one_source': both,
        'prior_not_one_source': prior_spell - both,
        'no_known_prior_one_source': one_source - both,
        'no_known_prior_not_one_source': extra - prior_spell - one_source + both,
    }

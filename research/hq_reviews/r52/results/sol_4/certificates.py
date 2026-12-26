"""Точные границы и минимальные наборы цен для одного строгого знака"""

from heapq import nlargest


def value_at(claim, values) -> int:
    """Значение формы в миллионных USD в одном общем векторе цен"""
    return claim['constant_micro'] + sum(
        coefficient * values[key] for key, coefficient in claim['coefficients'].items()
    )


def _saved_margin(claim, prices) -> int:
    return claim['sign'] * value_at(claim, {key: price['value'] for key, price in prices.items()})


def _worst_price(weight, price, mode) -> int | None:
    if mode == 'OPEN':
        return None if weight < 0 else 0
    return price['high'] if weight < 0 else price['low']


def _require_mode(mode):
    if mode not in ('OPEN', 'BAND20'):
        raise ValueError(f'неизвестный режим цен {mode}')


def _fixed_keys(fixed, prices):
    keys = set(fixed)
    if unknown := keys.difference(prices):
        raise ValueError(f'неизвестные закрепленные ключи {sorted(unknown)}')
    return keys


def adverse_losses(claim, prices, mode) -> dict[str, int | None]:
    """Потеря запаса от каждого свободного ключа, None означает бесконечность"""
    _require_mode(mode)
    sign = claim['sign']
    coefficients = claim['coefficients']
    losses = {}
    for key, price in prices.items():
        weight = sign * coefficients.get(key, 0)
        edge = _worst_price(weight, price, mode)
        losses[key] = None if edge is None else weight * (price['value'] - edge)
    return losses


def margin(claim, prices, mode, fixed) -> int | None:
    """Нижняя граница в направлении исходного знака, None означает минус бесконечность"""
    fixed_keys = _fixed_keys(fixed, prices)
    result = _saved_margin(claim, prices)
    for key, loss in adverse_losses(claim, prices, mode).items():
        if key in fixed_keys:
            continue
        if loss is None:
            return None
        result -= loss
    return result


def _minimum_profile(claim, prices, mode):
    losses = adverse_losses(claim, prices, mode)
    mandatory = {key for key, loss in losses.items() if loss is None}
    optional = {key: loss for key, loss in losses.items() if loss is not None}
    unfixed_margin = _saved_margin(claim, prices) - sum(optional.values())
    return mandatory, optional, unfixed_margin


def best_margin_at_count(claim, prices, mode, count) -> int | None:
    """Наибольший запас по всем наборам заданного размера"""
    if not 0 <= count <= len(prices):
        raise ValueError(f'размер набора вне сетки цен {count}')
    mandatory, optional, unfixed_margin = _minimum_profile(claim, prices, mode)
    slots = count - len(mandatory)
    if slots < 0:
        return None
    return unfixed_margin + sum(nlargest(slots, optional.values()))


def minimum_keys(claim, prices, mode) -> tuple[str, ...] | None:
    """Первый по ASCII набор среди всех наборов минимального размера"""
    if claim['sign'] == 0:
        return None
    mandatory, optional, unfixed_margin = _minimum_profile(claim, prices, mode)

    slots = 0
    best = unfixed_margin
    for loss in sorted(optional.values(), reverse=True):
        if best > 0:
            break
        best += loss
        slots += 1
    if best <= 0:
        raise ValueError('сохраненные значения не дают заявленного строгого знака')

    chosen = set(mandatory)
    optional_keys = sorted(optional)
    for index, key in enumerate(optional_keys):
        if slots == 0:
            break
        # Берем ранний ключ, если завершение нужного размера еще может дать строгий знак
        later = optional_keys[index + 1:]
        best_tail = sum(nlargest(slots - 1, (optional[k] for k in later)))
        with_key = unfixed_margin + optional[key]
        if len(later) >= slots - 1 and with_key + best_tail > 0:
            chosen.add(key)
            unfixed_margin = with_key
            slots -= 1
    return tuple(sorted(chosen))


def counterexample(claim, prices, mode, fixed) -> dict[str, int]:
    """Конечный допустимый вектор с неположительным ориентированным результатом"""
    _require_mode(mode)
    fixed_keys = _fixed_keys(fixed, prices)
    sign = claim['sign']
    coefficients = claim['coefficients']
    values = {}
    unbounded_keys = []
    for key in sorted(prices):
        price = prices[key]
        if key in fixed_keys:
            values[key] = price['value']
            continue
        edge = _worst_price(sign * coefficients.get(key, 0), price, mode)
        if edge is None:
            unbounded_keys.append(key)
            values[key] = 0
        else:
            values[key] = edge

    oriented_value = sign * value_at(claim, values)
    if oriented_value > 0:
        if not unbounded_keys:
            raise ValueError('для этого набора строгий знак гарантирован')
        # Первый свободный отрицательный вес доводит знак до границы целой ценой
        key = unbounded_keys[0]
        decrease = -sign * coefficients[key]
        values[key] = (oriented_value + decrease - 1) // decrease
    return values

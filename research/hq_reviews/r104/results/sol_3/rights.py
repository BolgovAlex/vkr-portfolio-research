"""Начисление и погашение требований на границе месяца R104."""

from re import fullmatch


def _amount(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if type(value) is not int or value < 0:
        raise ValueError(f'STOP INVALID_AMOUNT {label}')
    return value


def _pair(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if type(value) is not tuple or len(value) != 2:
        raise ValueError(f'STOP INVALID_VECTOR {label}')
    return tuple(_amount(item, f'{label}[{i}]') for i, item in enumerate(value))


def _month(value):
    if value is None:
        raise ValueError('UNKNOWN month')
    if (not isinstance(value, str) or not fullmatch(r'[0-9]{4}-(0[1-9]|1[0-2])', value)
            or value.startswith('0000-')):
        raise ValueError(f'STOP INVALID_MONTH {value!r}')
    return value


def _claim_key(value):
    if value is None:
        raise ValueError('UNKNOWN claim_key')
    if not isinstance(value, str):
        raise ValueError(f'STOP INVALID_CLAIM_KEY {value!r}')
    month, separator, kind = value.partition('/')
    if not separator or kind not in ('S', 'A', 'B'):
        raise ValueError(f'STOP INVALID_CLAIM_KEY {value!r}')
    _month(month)
    return value


def release(cash, claims, confirmed):
    """Возвращает деньги к открытию и отдельную копию непогашенных требований."""
    opening = _amount(cash, 'cash')
    if claims is None:
        raise ValueError('UNKNOWN claims')
    if not isinstance(claims, dict):
        raise ValueError('STOP INVALID_CLAIMS')
    if confirmed is None:
        raise ValueError('UNKNOWN confirmed')
    if type(confirmed) is not tuple:
        raise ValueError('STOP INVALID_CONFIRMATIONS')
    for key, amount in claims.items():
        _claim_key(key)
        if _amount(amount, f'claims[{key}]') == 0:
            raise ValueError(f'STOP ZERO_CLAIM {key}')
    pending = dict(claims)
    seen = set()
    for key in confirmed:
        _claim_key(key)
        if key in seen:
            raise ValueError(f'STOP DUPLICATE_CONFIRMATION {key}')
        if key not in pending:
            raise ValueError(f'STOP CLAIM_NOT_PENDING {key}')
        seen.add(key)
        opening += pending.pop(key)
    return opening, pending


def accrue(month, old, units, sale):
    """Создает требования текущего месяца по остаткам до исполнения."""
    _month(month)
    old_a, old_b = _pair(old, 'old')
    unit_a, unit_b = _pair(units, 'units')
    amounts = {'S': _amount(sale, 'sale'), 'A': old_a * unit_a, 'B': old_b * unit_b}
    return {f'{month}/{kind}': amount for kind, amount in amounts.items() if amount}

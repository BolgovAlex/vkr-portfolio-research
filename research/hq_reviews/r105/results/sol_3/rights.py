"""Учет новых и перенесенных требований для учебного счета R105."""

from re import fullmatch


def _amount(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if type(value) is not int or value < 0:
        raise ValueError(f'STOP INVALID_AMOUNT {label}')
    return value


def _step(value):
    if _amount(value, 'step') > 599:
        raise ValueError(f'STOP INVALID_STEP {value}')
    return value


def _mapping(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if not isinstance(value, dict):
        raise ValueError(f'STOP INVALID_MAPPING {label}')
    return value


def _security_mapping(value, label):
    mapping = _mapping(value, label)
    for key in mapping:
        if key is None:
            raise ValueError(f'UNKNOWN {label}.key')
        if not isinstance(key, str) or not fullmatch(r'T[0-5][0-9]{2}', key):
            raise ValueError(f'STOP INVALID_SECURITY_KEY {label} {key!r}')
    return mapping


def accrue(step, old, units, sales):
    """Начисляет права по количествам до исполнения и добавляет чистые продажи."""
    _step(step)
    old = _security_mapping(old, 'old')
    sales = _security_mapping(sales, 'sales')
    if units is not None or old:
        units = _security_mapping(units, 'units')
    result = {}
    for key in sorted(old):
        quantity = _amount(old[key], f'old[{key}]')
        if quantity == 0:
            raise ValueError(f'STOP ZERO_POSITION old[{key}]')
        amount = quantity * _amount(units.get(key), f'units[{key}]')
        if amount:
            result[f'{step:03d}/D/{key}'] = amount
    for key in sorted(sales):
        amount = _amount(sales[key], f'sales[{key}]')
        if amount:
            result[f'{step:03d}/S/{key}'] = amount
    return result


def _parse_claim(key):
    if key is None:
        raise ValueError('UNKNOWN claims.key')
    match = fullmatch(r'([0-5][0-9]{2})/([DS])/(T[0-5][0-9]{2})', key) if isinstance(key, str) else None
    if match is None:
        raise ValueError(f'STOP INVALID_CLAIM_KEY {key!r}')
    origin, kind, security = match.groups()
    return int(origin), kind, security


def release(step, cash, claims, mode):
    """Переносит в кассу требования, срок которых наступил к сигналу."""
    _step(step)
    opening = _amount(cash, 'cash')
    claims = _mapping(claims, 'claims')
    if mode is None:
        raise ValueError('UNKNOWN mode')
    if not isinstance(mode, str) or mode not in ('NEXT', 'EVEN'):
        raise ValueError(f'STOP INVALID_MODE {mode!r}')
    parsed = {key: _parse_claim(key) for key in claims}
    pending = {}
    for key in sorted(parsed):
        origin, kind, security = parsed[key]
        if origin >= step:
            raise ValueError(f'STOP CLAIM_FROM_CURRENT_OR_FUTURE_STEP {key} at {step}')
        amount = _amount(claims[key], f'claims[{key}]')
        if amount == 0:
            raise ValueError(f'STOP ZERO_CLAIM {key}')
        delay = 2 if mode == 'EVEN' and kind == 'D' and int(security[1:]) % 2 == 0 else 1
        if origin + delay <= step:
            opening += amount
        else:
            pending[key] = amount
    return opening, pending

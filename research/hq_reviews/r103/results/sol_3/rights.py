"""Учебные начисления и допуск поступлений к открытию по контракту R103."""

from datetime import date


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


def accrue(old, units):
    """Начисление по двум прежним количествам в миллионных USD."""
    return sum(quantity * rate for quantity, rate in zip(_pair(old, 'old'), _pair(units, 'units')))


def available(cash, sale, right):
    """Касса и только подтвержденные к текущему открытию поступления."""
    return _amount(cash, 'cash') + _amount(sale, 'sale') + _amount(right, 'right')


def _day(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if not isinstance(value, str):
        raise ValueError(f'STOP INVALID_DATE {label}')
    try:
        canonical = date.fromisoformat(value).isoformat()
    except ValueError as error:
        raise ValueError(f'STOP INVALID_DATE {label}') from error
    if canonical != value:
        raise ValueError(f'STOP INVALID_DATE {label}')
    return value


def _key(value, label):
    if value is None:
        raise ValueError(f'UNKNOWN {label}')
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f'STOP INVALID_KEY {label}')
    return value


_PHASES = {'ACCRUE': 0, 'CREDIT': 1, 'RELEASE': 2}
_FIELDS = {'id', 'claim', 'on', 'phase'}


def _events_through(events, opening):
    records = {}
    for row in events:
        if not isinstance(row, dict):
            raise ValueError('STOP INVALID_EVENT')
        on = _day(row.get('on'), 'event.on')
        if on > opening:
            continue
        event_id = _key(row.get('id'), 'event.id')
        _key(row.get('claim'), 'event.claim')
        phase = _key(row.get('phase'), 'event.phase')
        if phase not in _PHASES:
            raise ValueError(f'STOP INVALID_PHASE {event_id}')
        required = _FIELDS | {'kind', 'amount', 'planned_on'} if phase == 'ACCRUE' else _FIELDS
        if required - row.keys():
            raise ValueError(f'UNKNOWN EVENT_FIELDS {event_id}')
        if row.keys() - required:
            raise ValueError(f'STOP EXTRA_EVENT_FIELDS {event_id}')
        if phase == 'ACCRUE':
            _amount(row['amount'], 'event.amount')
            if _key(row['kind'], 'event.kind') not in ('SALE', 'RIGHT'):
                raise ValueError(f'STOP INVALID_RECEIPT_KIND {event_id}')
            if row['planned_on'] is not None and _day(row['planned_on'], 'event.planned_on') < on:
                raise ValueError(f'STOP PLAN_BEFORE_ACCRUAL {event_id}')
        if event_id in records and records[event_id] != row:
            raise ValueError(f'STOP CONFLICTING_EVENT_ID {event_id}')
        records[event_id] = row
    return sorted(records.values(), key=lambda row: (row['on'], _PHASES[row['phase']], row['id']))


def register(cash, opening, events):
    """Срез требований и денег на открытие, события датированы первым известным открытием."""
    cash = _amount(cash, 'cash')
    opening = _day(opening, 'opening')
    if events is None:
        raise ValueError('UNKNOWN events')
    try:
        rows = iter(events)
    except TypeError as error:
        raise ValueError('STOP INVALID_EVENTS') from error
    receipts = {}
    for event in _events_through(rows, opening):
        key, phase, on = event['claim'], event['phase'], event['on']
        receipt = receipts.get(key)
        if phase == 'ACCRUE':
            if receipt is not None:
                raise ValueError(f'STOP CLAIM_ALREADY_ACCRUED {key}')
            receipts[key] = {'claim': key, 'kind': event['kind'], 'amount': event['amount'],
                             'accrued_on': on, 'planned_on': event['planned_on'],
                             'credited_on': None, 'available_on': None}
        elif phase == 'CREDIT' and receipt is not None and receipt['credited_on'] is None:
            receipt['credited_on'] = on
        elif phase == 'RELEASE' and receipt is not None and receipt['credited_on'] and receipt['available_on'] is None:
            receipt['available_on'] = on
        else:
            raise ValueError(f'STOP INCONSISTENT_PHASE {key} {phase}')
    totals = {'open_right': 0, 'open_sale': 0, 'credited_blocked': 0, 'released_right': 0, 'released_sale': 0,
              'open_without_plan': 0}
    for receipt in receipts.values():
        amount, kind = receipt['amount'], receipt['kind'].lower()
        if receipt['available_on']:
            totals[f'released_{kind}'] += amount
            receipt['phase'] = 'AVAILABLE'
        elif receipt['credited_on']:
            totals['credited_blocked'] += amount
            receipt['phase'] = 'CREDITED_BLOCKED'
        else:
            totals[f'open_{kind}'] += amount
            if receipt['planned_on'] is None:
                totals['open_without_plan'] += amount
            receipt['phase'] = 'OPEN'
    unresolved = totals['open_right'] + totals['open_sale'] + totals['credited_blocked']
    return {'opening': opening, 'cash': cash, **totals,
            'available': available(cash, totals['released_sale'], totals['released_right']),
            'unreleased_status': 'UNKNOWN' if unresolved else 'OK',
            'receipts': [receipts[key] for key in sorted(receipts)]}

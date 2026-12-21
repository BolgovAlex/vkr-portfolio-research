"""Права до торгов и условные выплаты после торгов, без выбора позиций"""

import csv
import hashlib
import io
from copy import deepcopy
from datetime import date, timedelta
from decimal import Decimal, InvalidOperation
from fractions import Fraction
from types import MappingProxyType


MODELS = ('B', 'H', 'M')
FIRST = '2019-12-31'
LAST = '2020-12-30'
CALENDAR_SHA256 = 'ac418f9cb54e62f3a564afd55d7103c262cd6fbeb1862c35b2d7304f6420cdf4'


class Stop(ValueError):
    """Вход не позволяет безопасно продолжить зависимый учет"""


def day(value):
    if not isinstance(value, str):
        raise Stop('дата должна быть строкой ISO')
    try:
        if date.fromisoformat(value).isoformat() != value:
            raise ValueError(value)
    except ValueError as error:
        raise Stop(f'некорректная дата: {value}') from error
    return value


def money(value):
    if isinstance(value, (bool, float)) or not isinstance(value, (str, int, Decimal)):
        raise Stop('денежное значение требуется в точной десятичной записи')
    try:
        parsed = Decimal(value)
    except InvalidOperation as error:
        raise Stop('неверная денежная сумма') from error
    if not parsed.is_finite() or parsed < 0:
        raise Stop('денежная сумма должна быть конечной и неотрицательной')
    return Fraction(parsed)


def decimal_text(value):
    """Точная конечная десятичная запись Fraction, без округления"""
    value = Fraction(value)
    if value < 0:
        raise Stop('отрицательная сумма права')
    den, twos, fives = value.denominator, 0, 0
    while den % 2 == 0:
        twos += 1
        den //= 2
    while den % 5 == 0:
        fives += 1
        den //= 5
    if den != 1:
        raise Stop('сумма не имеет конечной десятичной записи')
    scale = max(twos, fives)
    digits = str(value.numerator * 2 ** (scale - twos) * 5 ** (scale - fives))
    if not scale:
        return digits
    digits = digits.zfill(scale + 1)
    text = digits[:-scale] + '.' + digits[-scale:]
    return text.rstrip('0').rstrip('.')


def shares(value):
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise Stop('количество до торгов должно быть известным целым неотрицательным')
    return value


class TradingCalendar:
    """Только допустимые даты из закрепленного календаря S04"""

    def __init__(self, path):
        payload = path.read_bytes()
        if hashlib.sha256(payload).hexdigest() != CALENDAR_SHA256:
            raise Stop('не совпал хеш календаря S04')
        days = {}
        with io.TextIOWrapper(io.BytesIO(payload), encoding='utf-8', newline='') as handle:
            for row in csv.DictReader(handle):
                current = row['date']
                if current < FIRST:
                    continue
                if current > LAST:
                    break
                day(current)
                if (current in days or row['xnys_trading_session'] not in ('0', '1')
                        or row['candidate_standard_equity_settlement_day'] not in ('0', '1')):
                    raise Stop('повтор или неизвестный признак календаря')
                days[current] = (row['xnys_trading_session'] == '1',
                                 row['candidate_standard_equity_settlement_day'] == '1')
        current = date.fromisoformat(FIRST)
        while current <= date.fromisoformat(LAST):
            if current.isoformat() not in days:
                raise Stop('календарь неполон в разрешенном окне')
            current += timedelta(days=1)
        self._days = MappingProxyType(days)
        self.sha256 = CALENDAR_SHA256

    def require_trading_session(self, session):
        session = day(session)
        if session not in self._days or not self._days[session][0]:
            raise Stop(f'неподтвержденная торговая сессия: {session}')

    def settlement_day(self, session):
        session = day(session)
        if session not in self._days:
            raise Stop(f'дата вне календарного окна: {session}')
        return self._days[session][1]


def _calendar(value):
    if not isinstance(value, TradingCalendar) or value.sha256 != CALENDAR_SHA256:
        raise Stop('нет проверенного календаря S04')
    return value


def _evidence(value):
    if not isinstance(value, str) or not value.strip() or value.strip().upper() in ('UNKNOWN', 'NONE', 'NULL', 'N/A'):
        raise Stop('нет ссылки на проверенную опись')
    return value


def new_state(initial_rights_complete, inventory_evidence_ref, calendar):
    if initial_rights_complete is not True:
        raise Stop('не доказана полнота начальной описи прав')
    _calendar(calendar)
    return {'rights': [], 'active_date': '', 'last_closed_date': FIRST, 'rights_complete': True,
            'inventory_evidence_ref': _evidence(inventory_evidence_ref), 'calendar_sha256': calendar.sha256}


def _validate_state(state, calendar):
    calendar = _calendar(calendar)
    if not isinstance(state, dict) or set(state) != {'rights', 'active_date', 'last_closed_date', 'rights_complete', 'inventory_evidence_ref', 'calendar_sha256'}:
        raise Stop('неполное состояние прав')
    if state['rights_complete'] is not True or state['calendar_sha256'] != CALENDAR_SHA256 or not isinstance(state['rights'], list):
        raise Stop('нет полной описи прав')
    _evidence(state['inventory_evidence_ref'])
    last = day(state['last_closed_date'])
    if not FIRST <= last <= LAST:
        raise Stop('дата состояния вне разрешенного окна')
    calendar.require_trading_session(last)
    if state['active_date']:
        if not last < day(state['active_date']) <= LAST:
            raise Stop('неверная активная дата состояния')
        calendar.require_trading_session(state['active_date'])
    seen = set()
    for r in state['rights']:
        required = {'model', 'security_id', 'origin', 'scheduled_date', 'per_share_usd', 'amount_usd',
                    'quantity_before', 'lots', 'source_signature', 'status', 'paid_date', 'actual_credit',
                    'cash_available', 'position_evidence_ref'}
        if not isinstance(r, dict) or set(r) != required:
            raise Stop('неполная запись требования')
        key = (r['model'], r['security_id'], day(r['origin']))
        if r['model'] not in MODELS or not isinstance(r['security_id'], str) or not r['security_id'] or key in seen:
            raise Stop('неверный или повторный ключ права')
        seen.add(key)
        latest = state['active_date'] or last
        if not FIRST < r['origin'] <= latest or day(r['scheduled_date']) < r['origin'] or r['status'] not in ('OPEN', 'PAID_CONDITIONAL'):
            raise Stop('неверный срок или статус права')
        calendar.require_trading_session(r['origin'])
        qty = shares(r['quantity_before'])
        _evidence(r['position_evidence_ref'])
        rate = money(r['per_share_usd'])
        if money(r['amount_usd']) != qty * rate or not isinstance(r['lots'], list) or not r['lots']:
            raise Stop('сумма или лоты права не сходятся')
        lot_qty, lot_amount = 0, Fraction(0)
        for lot in r['lots']:
            if not isinstance(lot, dict) or set(lot) != {'lot_ref', 'quantity', 'amount_usd'}:
                raise Stop('неполный исходный лот')
            if not isinstance(lot['lot_ref'], str) or not lot['lot_ref']:
                raise Stop('неизвестный лот должен быть явно обозначен UNKNOWN')
            n = shares(lot['quantity'])
            if money(lot['amount_usd']) != n * rate:
                raise Stop('сумма лота не сходится')
            lot_qty += n
            lot_amount += money(lot['amount_usd'])
        if lot_qty != qty or lot_amount != money(r['amount_usd']):
            raise Stop('лот и исходное количество не совпали')
        if not isinstance(r['source_signature'], list) or not r['source_signature']:
            raise Stop('нет признаков исходного события')
        try:
            signature = dict(r['source_signature'])
        except (TypeError, ValueError) as error:
            raise Stop('неверные признаки исходного события') from error
        if (len(signature) != len(r['source_signature']) or signature.get('security_id') != r['security_id']
                or signature.get('origin') != r['origin'] or signature.get('event_type') != 'dividends'
                or money(signature.get('per_share_usd')) != rate or signature.get('scheduled_date') != r['scheduled_date']
                or signature.get('unit') != 'USD_PER_SHARE' or signature.get('basis_failure') is not False
                or signature.get('cash_failure') is not False or r['actual_credit'] != 'UNKNOWN' or r['cash_available'] != 'UNKNOWN'):
            raise Stop('право не соответствует исходным условиям или статусу денег')
        if not ((signature.get('admission') == 'SOURCE_CONDITIONAL' and signature.get('source_status') == 'cash_amount_and_payable_supported')
                or (signature.get('admission') == 'SYNTHETIC' and signature.get('source_status') == 'SYNTHETIC')):
            raise Stop('право не имеет условного допуска источника')
        if signature.get('admission') == 'SOURCE_CONDITIONAL' and money(signature.get('raw_cash_usd')) != rate:
            raise Stop('сумма права расходится с исходной записью')
        if r['status'] == 'PAID_CONDITIONAL':
            if not r['paid_date'] or day(r['paid_date']) != r['scheduled_date'] or r['paid_date'] > last:
                raise Stop('неверная дата условной выплаты')
            calendar.require_trading_session(r['paid_date'])
        elif r['paid_date']:
            raise Stop('открытое право не может быть выплаченным')


def _position(value):
    if not isinstance(value, dict) or value.get('complete') is not True or 'quantity' not in value:
        raise Stop('не доказаны количество и полнота описи до торгов')
    _evidence(value.get('evidence_ref'))
    qty = shares(value['quantity'])
    allocations = value.get('lots')
    if allocations is None:
        allocations = [{'lot_ref': 'UNKNOWN', 'quantity': qty}]
    if not isinstance(allocations, list) or not allocations:
        raise Stop('нет лотов или явного UNKNOWN')
    normalized = []
    for lot in allocations:
        if not isinstance(lot, dict) or set(lot) != {'lot_ref', 'quantity'}:
            raise Stop('неполные сведения об исходном лоте')
        ref = lot['lot_ref']
        if not isinstance(ref, str) or not ref:
            raise Stop('неизвестный лот должен быть явно обозначен UNKNOWN')
        normalized.append({'lot_ref': ref, 'quantity': shares(lot['quantity'])})
    if sum(lot['quantity'] for lot in normalized) != qty:
        raise Stop('количество исходных лотов не сходится с позицией')
    return qty, normalized


def _signature(event):
    fields = ('security_id', 'origin', 'event_type', 'per_share_usd', 'scheduled_date', 'unit',
              'admission', 'source_status', 'basis_failure', 'cash_failure', 'source_symbol',
              'v1_security_id', 'source_evidence', 'source_grade', 'raw_cash_usd', 'raw_split_ratio')
    return [[key, event.get(key)] for key in fields]


def _eligible_events(session, events):
    groups = {}
    for event in events:
        if not isinstance(event, dict):
            raise Stop('неверная запись события')
        origin, signal, end = day(event.get('origin')), day(event.get('signal')), day(event.get('window_end'))
        if origin != session or not FIRST <= signal < origin or not signal < end <= LAST:
            raise Stop('событие подано не на дату права или раньше сигнала')
        sid = event.get('security_id')
        if not isinstance(sid, str) or not sid:
            raise Stop('не указан выпуск события')
        key = (sid, origin, event.get('event_type'))
        groups.setdefault(key, []).append(event)
    selected = []
    for key, group in groups.items():
        if len({r['signal'] for r in group}) != len(group):
            raise Stop(f'повтор события внутри среза: {key}')
        signatures = [_signature(r) for r in group]
        if any(s != signatures[0] for s in signatures[1:]):
            raise Stop(f'конфликт копий события: {key}')
        eligible = [r for r in group if r['origin'] <= r['window_end']]
        if len(eligible) != 1:
            raise Stop(f'нет единственной копии события в своем окне: {key}')
        selected.append(eligible[0])
    return sorted(selected, key=lambda r: (r['security_id'], r['origin'], r['event_type']))


def accrue_before_trades(state, session, models, positions_before, events, calendar):
    """Вернуть новое состояние и начисления, не исполняя торговлю"""
    _validate_state(state, calendar)
    session = day(session)
    _calendar(calendar).require_trading_session(session)
    if not FIRST < session <= LAST or state['active_date'] or (state['last_closed_date'] and session <= state['last_closed_date']):
        raise Stop('неверная последовательность или дата за пределом разрешенного окна')
    overdue = [r for r in state['rights'] if r['status'] == 'OPEN' and r['scheduled_date'] < session]
    if overdue:
        keys = [(r['model'], r['security_id'], r['origin'], r['scheduled_date']) for r in overdue]
        raise Stop(f'пропущен плановый срок до торгов, перенос не разрешен: {keys}')
    if not isinstance(models, (tuple, list)) or not models or len(set(models)) != len(models) or any(m not in MODELS for m in models):
        raise Stop('некорректная опись моделей')
    if not isinstance(positions_before, dict) or not isinstance(events, list):
        raise Stop('нет описи позиций или событий')
    out = deepcopy(state)
    rights = {(r['model'], r['security_id'], r['origin']): r for r in out['rights']}
    emitted = []
    for event in _eligible_events(session, events):
        event_key = (event['security_id'], session)
        if event.get('event_type') != 'dividends' or event.get('unit') != 'USD_PER_SHARE':
            raise Stop(f'{event_key}: неподтвержденный тип или единица события')
        if event.get('basis_failure') is not False or event.get('cash_failure') is not False:
            raise Stop(f'{event_key}: исходный флаг базы или денег не снят')
        if event.get('admission') == 'SOURCE_CONDITIONAL':
            if event.get('source_status') != 'cash_amount_and_payable_supported':
                raise Stop(f'{event_key}: исходное денежное событие не допущено')
        elif event.get('admission') != 'SYNTHETIC' or event.get('source_status') != 'SYNTHETIC':
            raise Stop(f'{event_key}: кандидат не допущен к учету')
        try:
            rate, due = money(event.get('per_share_usd')), day(event.get('scheduled_date'))
        except Stop as error:
            raise Stop(f'{event_key}: {error}') from error
        if event.get('admission') == 'SOURCE_CONDITIONAL':
            try:
                if money(event.get('raw_cash_usd')) != rate:
                    raise Stop('применяемая сумма расходится с исходной')
            except Stop as error:
                raise Stop(f'{event_key}: {error}') from error
        if due < session:
            raise Stop(f'{event_key}: плановый срок раньше возникновения права')
        signature = _signature(event)
        for model in sorted(models):
            key = (model, event['security_id'], session)
            old = rights.get(key)
            if old:
                if old['source_signature'] != signature:
                    raise Stop(f'изменились условия уже сохраненного права: {key}')
                continue
            if key[:2] not in positions_before:
                raise Stop(f'нет явного количества до торгов: {key[:2]}')
            try:
                qty, lots = _position(positions_before[key[:2]])
            except Stop as error:
                raise Stop(f'{key}: {error}') from error
            amount = rate * qty
            parts = [{'lot_ref': lot['lot_ref'], 'quantity': lot['quantity'],
                      'amount_usd': decimal_text(rate * lot['quantity'])} for lot in lots]
            right = dict(model=model, security_id=event['security_id'], origin=session, scheduled_date=due,
                         per_share_usd=decimal_text(rate), amount_usd=decimal_text(amount), quantity_before=qty,
                         lots=parts, source_signature=signature, status='OPEN', paid_date='',
                         actual_credit='UNKNOWN', cash_available='UNKNOWN',
                         position_evidence_ref=positions_before[key[:2]]['evidence_ref'])
            out['rights'].append(right)
            rights[key] = right
            emitted.append(dict(model=model, date=session, security_id=event['security_id'],
                                type='dividend_entitlement', origin=session, amount_usd=decimal_text(amount)))
    out['active_date'] = session
    return out, emitted


def pay_after_trades(state, session, trade_phase_complete, calendar):
    """Вернуть условные выплаты, не объявляя их расходуемой кассой"""
    _validate_state(state, calendar)
    session = day(session)
    _calendar(calendar).require_trading_session(session)
    if state['active_date'] != session or trade_phase_complete is not True:
        raise Stop('фаза торгов дня не подтверждена завершенной')
    overdue = [r for r in state['rights'] if r['status'] == 'OPEN' and r['scheduled_date'] < session]
    if overdue:
        keys = [(r['model'], r['security_id'], r['origin'], r['scheduled_date']) for r in overdue]
        raise Stop(f'пропущен плановый срок, перенос не разрешен: {keys}')
    out = deepcopy(state)
    payments = []
    for r in out['rights']:
        if r['status'] == 'OPEN' and r['scheduled_date'] == session:
            r['status'], r['paid_date'] = 'PAID_CONDITIONAL', session
            payments.append(dict(model=r['model'], date=session, security_id=r['security_id'],
                                 type='dividend_payment', origin=r['origin'], amount_usd=r['amount_usd']))
    out['last_closed_date'], out['active_date'] = session, ''
    return out, payments


def open_rights(state, calendar):
    _validate_state(state, calendar)
    fields = ('model', 'security_id', 'origin', 'scheduled_date', 'amount_usd')
    return [{k: r[k] for k in fields} for r in state['rights'] if r['status'] == 'OPEN']


def gate_ambiguous_basis(state, model, security_id, positions, related_ids, rights_complete, relation_complete, relation_evidence_ref, calendar):
    """Пропуск только при доказанном отсутствии затронутых активов и прав"""
    _validate_state(state, calendar)
    if (model not in MODELS or not isinstance(related_ids, (list, tuple)) or security_id not in related_ids
            or any(not isinstance(sid, str) or not sid for sid in related_ids) or len(set(related_ids)) != len(related_ids)):
        raise Stop('нет полной идентификации затронутого выпуска')
    if rights_complete is not True or relation_complete is not True:
        raise Stop('не доказана полнота связанных прав и их идентификации')
    _evidence(relation_evidence_ref)
    if not isinstance(positions, dict):
        raise Stop('нет описи затронутых позиций')
    for sid in related_ids:
        if (model, sid) not in positions:
            raise Stop('нет позиции затронутого выпуска')
        qty, _ = _position(positions[(model, sid)])
        if qty != 0:
            raise Stop('неизвестная база при положительной позиции')
    if any(r['model'] == model and r['security_id'] in related_ids and r['status'] == 'OPEN' for r in state['rights']):
        raise Stop('есть связанное открытое право, в том числе нулевое')
    return 'SKIP_CONDITIONAL_ON_PROOF'

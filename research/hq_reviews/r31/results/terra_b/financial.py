"""Условные денежные последствия исходных STOP для одной акции"""

import csv
import hashlib
import io
from decimal import Decimal, InvalidOperation
from pathlib import Path

HANDOFF = 'research/hq_reviews/r31/inputs/handoff.sha256'
HANDOFF_SHA = '73ca0e889c876fa0aef321aada6b7b651fa779b351fda84981caf149b4843bc9'
KIT = 'research/hq_reviews/r31/inputs/kit.csv'
EVENTS = 'research/hq_reviews/r31/inputs/events.csv'
SOURCE_EVENTS = 'research/hq_reviews/r25/results/terra_b/final/events.csv'
TERMS = 'research/hq_reviews/r26/results/terra_b/output/terms.csv'
WINDOWS = 'research/hq_reviews/r25/inputs/windows.csv'
OBSERVATION_END = '2020-12-30'
PFE = 'CUSIP.717081103'
T = 'CUSIP.00206R102'


class InputError(ValueError):
    """Вход не соответствует закрепленному контракту"""


class Inputs:
    """Проверить опись штаба и прочитать только явно закрепленные файлы"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.pins = {HANDOFF: HANDOFF_SHA}
        self.used = {}
        payload = self.read(HANDOFF).decode('utf-8')
        for line in payload.splitlines():
            digest, path = line.split('  ', 1)
            self._pin(path, digest)
        for row in self.csv(KIT):
            self._pin(row['path'], row['sha256'])

    def _pin(self, path, digest):
        if (not path or Path(path).is_absolute() or '..' in Path(path).parts
                or len(digest) != 64 or any(c not in '0123456789abcdef' for c in digest)):
            raise InputError('invalid_input_pin')
        if path in self.pins and self.pins[path] != digest:
            raise InputError('conflicting_input_pin:' + path)
        self.pins[path] = digest

    def read(self, path):
        if path not in self.pins:
            raise InputError('unlisted_input:' + path)
        try:
            payload = (self.root / path).read_bytes()
        except OSError as error:
            raise InputError('input_unavailable:' + path) from error
        digest = hashlib.sha256(payload).hexdigest()
        if digest != self.pins[path]:
            raise InputError('input_sha256_mismatch:' + path)
        self.used[path] = digest
        return payload

    def csv(self, path):
        try:
            with io.StringIO(self.read(path).decode('utf-8'), newline='') as stream:
                reader = csv.DictReader(stream)
                if not reader.fieldnames or len(set(reader.fieldnames)) != len(reader.fieldnames):
                    raise InputError('invalid_csv_header:' + path)
                rows = list(reader)
                if any(None in row or None in row.values() for row in rows):
                    raise InputError('invalid_csv_row:' + path)
                return rows
        except UnicodeError as error:
            raise InputError('invalid_utf8:' + path) from error


def _index(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[name] for name in fields)
        if key in result:
            raise InputError('duplicate_' + label + ':' + '|'.join(key))
        result[key] = row
    return result


def _decimal(value):
    try:
        amount = Decimal(value)
    except (InvalidOperation, ValueError, TypeError) as error:
        raise InputError('invalid_candidate_amount') from error
    if not amount.is_finite() or amount < 0:
        raise InputError('invalid_candidate_amount')
    return amount


def _build(inp):
    events = inp.csv(EVENTS)
    sources = inp.csv(SOURCE_EVENTS)
    terms = inp.csv(TERMS)
    windows = inp.csv(WINDOWS)
    event_fields = ('signal', 'date', 'security_id')
    event_index = _index(events, event_fields, 'r31_event')
    source_index = _index(sources, (*event_fields, 'event_type'), 'source_event')
    terms_index = _index(terms, event_fields, 'cash_terms')
    window_index = _index(windows, ('signal',), 'window')
    stops = {(r['signal'], r['date'], r['security_id'], r['event_type'])
             for r in sources if r['usability'] == 'STOP'}
    if len(events) != 14 or len(event_index) != 14 or len(stops) != 14 or len(terms) != 13:
        raise InputError('source_stop_inventory_mismatch')
    expected = {(r['signal'], r['date'], r['security_id'],
                 'splits' if r['security_id'] == PFE else 'dividends') for r in events}
    if expected != stops:
        raise InputError('source_stop_keys_mismatch')

    rows = []
    for row in sorted(events, key=lambda x: (x['date'], x['signal'], x['security_id'])):
        signal, day, sid = (row[name] for name in event_fields)
        kind = 'splits' if sid == PFE else 'dividends'
        source = source_index[(signal, day, sid, kind)]
        window = window_index.get((signal,))
        if (not window or not signal < day <= window['end'] <= OBSERVATION_END
                or row['source_event'] != 'STOP' or row['authorization'] != 'NONE'
                or source['usability'] != 'STOP' or source['actual_payment'] != 'UNKNOWN'
                or source['cash_available'] != 'UNKNOWN'):
            raise InputError('invalid_source_or_window:' + '|'.join((signal, day, sid)))
        end = window['end']
        last_window = end == OBSERVATION_END
        base = dict(signal=signal, date=day, security_id=sid, symbol=row['symbol'], event_type=kind,
                    origin=day, source_status='STOP', source_detail=source['source_status'],
                    baseline='STOP', authorization='NOT_GRANTED', scope='TEST_ONLY_PER_SHARE',
                    window_end=end, boundary_kind='OBSERVATION_END' if last_window else 'NEXT_SIGNAL',
                    quantity_asof_event='UNKNOWN', rate_unit='', date_candidate=day, alternative_date='',
                    date_status='', date_evidence='', rate_per_share_candidate='', rate_status='',
                    rate_evidence_grade='', planned_date_candidate='', planned_status='',
                    evidence_table='', evidence_table_sha256='', source_reference='',
                    candidate_known_by_event='UNKNOWN',
                    hypothetical_quantity_at_all_possible_dates='1', new_right_per_share_candidate='',
                    new_right_at_boundary_candidate='', planned_new_payment_by_boundary_candidate='',
                    planned_payment_per_share_candidate='', planned_after_observation='UNKNOWN',
                    old_right_origin='', old_right_per_prior_share='', old_right_planned='',
                    intermediate_effect='', boundary_effect='', available_cash_effect='',
                    full_nav='UNKNOWN', actual_credit='UNKNOWN', available_cash='UNKNOWN')
        if kind == 'dividends':
            term = terms_index.get((signal, day, sid))
            if (not term or source['cash_failure'] != 'True' or source['basis_failure'] != 'False'
                    or term['symbol'] != row['symbol'] or term['candidate_date'] != day
                    or term['alternative_date'] != row['alternative'] or term['amount_usd'] != row['amount_candidate']
                    or term['scheduled_date'] != row['planned'] or term['unit'] != 'USD_PER_SHARE_AT_EX'
                    or term['original_status'] != 'STOP' or term['book_admission'] != 'STOP_PENDING_ADMISSION'
                    or term['account_credit'] != 'UNKNOWN' or term['cash_available'] != 'UNKNOWN'):
                raise InputError('cash_term_mismatch:' + '|'.join((signal, day, sid)))
            rate, due = _decimal(term['amount_usd']), term['scheduled_date']
            if not rate > 0 or due <= end:
                raise InputError('invalid_candidate_amount_or_plan:' + '|'.join((signal, day, sid)))
            base.update(rate_unit=term['unit'], alternative_date=term['alternative_date'],
                        date_status=term['date_status'], date_evidence=term['date_evidence'],
                        rate_per_share_candidate=term['amount_usd'], rate_status=term['amount_status'],
                        rate_evidence_grade=term['source_grade'], planned_date_candidate=due,
                        planned_status=term['scheduled_status'],
                        evidence_table=TERMS, evidence_table_sha256=inp.used[TERMS],
                        source_reference=term['source_evidence'],
                        new_right_per_share_candidate=term['amount_usd'],
                        new_right_at_boundary_candidate=term['amount_usd'],
                        planned_new_payment_by_boundary_candidate='0',
                        planned_payment_per_share_candidate=term['amount_usd'],
                        planned_after_observation='1' if due > OBSERVATION_END else '0',
                        intermediate_effect='кандидат нового требования, полная оценка счета неизвестна',
                        boundary_effect='при одной акции на каждой возможной дате условное требование еще открыто',
                        available_cash_effect='план позже границы окна, фактическое зачисление и расходуемость неизвестны')
            if term['alternative_date']:
                if (sid != T or day != '2020-10-08' or term['alternative_date'] != '2020-10-09'
                        or term['date_status'] != 'UNKNOWN_CONFLICT'):
                    raise InputError('unexpected_alternative_date')
                base.update(intermediate_effect='08.10 требование возможно при одной дате и отсутствует при другой',
                            boundary_effect='одинаково при неизменной одной акции, при неизвестной позиции 09.10 неизвестно')
        else:
            old_key = ('2020-10-30', '2020-11-05', PFE, 'dividends')
            old = source_index.get(old_key)
            if (signal != '2020-10-30' or day != '2020-11-17' or source['basis_failure'] != 'True'
                    or source['cash_failure'] != 'False' or not old or old['usability'] != 'CONDITIONAL'
                    or old['cash_per_share_usd'] != row['old_right_per_share']
                    or old['scheduled_date'] != row['old_right_planned'] or old['actual_payment'] != 'UNKNOWN'
                    or old['cash_available'] != 'UNKNOWN'):
                raise InputError('pfe_old_right_or_basis_mismatch')
            _decimal(old['cash_per_share_usd'])
            base.update(date_status='SOURCE_FLAG_BASIS_UNRESOLVED', rate_status='UNKNOWN_BASIS_EVENT',
                        evidence_table=SOURCE_EVENTS, evidence_table_sha256=inp.used[SOURCE_EVENTS],
                        hypothetical_quantity_at_all_possible_dates='UNKNOWN',
                        new_right_per_share_candidate='UNKNOWN', new_right_at_boundary_candidate='UNKNOWN',
                        planned_new_payment_by_boundary_candidate='UNKNOWN',
                        planned_payment_per_share_candidate='UNKNOWN', old_right_origin=old['date'],
                        old_right_per_prior_share=old['cash_per_share_usd'],
                        old_right_planned=old['scheduled_date'],
                        intermediate_effect='событие базы не является новым денежным начислением',
                        boundary_effect='старое право зависит от количества 05.11 и не исчезает при нуле 17.11',
                        available_cash_effect='план старого права 01.12, фактическое зачисление и расходуемость неизвестны')
        rows.append(base)

    tkey = ('2020-09-30', '2020-10-08', T)
    trow, term = event_index[tkey], terms_index[tkey]
    rate = _decimal(term['amount_usd'])
    if rate != Decimal('0.52') or term['scheduled_date'] != '2020-11-02':
        raise InputError('t_candidate_terms_mismatch')
    t_rows = []
    for case, q08, q09 in (('UNCHANGED_ONE', 1, 1), ('ILLUSTRATIVE_CHANGE', 1, 0), ('NO_INVARIANCE_PROOF', 1, None)):
        for ex in (trow['date'], trow['alternative']):
            quantity = q08 if ex == trow['date'] else q09
            accrued = 'UNKNOWN' if quantity is None else format(rate * quantity, 'f')
            on08 = accrued if ex == trow['date'] else '0'
            t_rows.append(dict(case=case, scope='TEST_ONLY', authorization='NOT_GRANTED',
                               signal=trow['signal'], event_date=trow['date'], assumed_ex_date=ex,
                               candidate_date_status=term['date_status'], quantity_08=str(q08),
                               candidate_known_by_event='UNKNOWN',
                               quantity_09='UNKNOWN' if q09 is None else str(q09),
                               quantity_09_assumption='UNKNOWN' if q09 is None else 'HYPOTHETICAL_ONLY',
                               candidate_per_share=term['amount_usd'], candidate_plan=term['scheduled_date'],
                               new_right_component_08=on08, new_right_component_09=accrued,
                               new_right_component_at_2020_10_30=accrued,
                               planned_new_payment_by_2020_10_30='0',
                               planned_new_payment_on_2020_11_02=accrued,
                               source_status='STOP', account_admission='STOP', full_nav='UNKNOWN',
                               actual_credit='UNKNOWN', available_cash='UNKNOWN'))
    return rows, t_rows


def build(root):
    """Вернуть зависимости, отдельные случаи T и SHA фактически прочитанных входов"""
    inp = Inputs(root)
    rows, t_rows = _build(inp)
    return dict(dependencies=rows, t_cases=t_rows, input_versions=dict(sorted(inp.used.items())))


def dependencies(root):
    """Вернуть 14 исходных ключей без допуска к продолжению"""
    return build(root)['dependencies']


def t_cases(root):
    """Вернуть только искусственную арифметику двух возможных дат T"""
    return build(root)['t_cases']

#!/usr/bin/env python3
"""Календарь требований и доступности дивидендов для R47"""

import csv
import hashlib
import io
import re
import sys
from dataclasses import dataclass, replace
from datetime import date
from fractions import Fraction
from itertools import product
from pathlib import Path


KIT = 'research/hq_reviews/r47/inputs/kit.csv'
FRAMES = 'research/hq_reviews/r47/inputs/frames.csv'
ORDERS = 'research/hq_reviews/r20/prefix/archive_orders.csv'
FILLS = 'research/hq_reviews/r21/results/terra_a/fills.csv'
POSTINGS = 'research/hq_reviews/r21/all_events.csv'
EVENTS = tuple(f'research/hq_reviews/r21/market/{signal}/events.csv' for signal in ('2019-12-31', '2020-01-31'))
PRIOR = 'research/hq_reviews/r34/results/terra_b/output/prior.csv'
RIGHTS = 'research/hq_reviews/r45/results/sol_3/output/rights.csv'
PINS = {
    KIT: '99fbc4116a79d9ad66f3ec60e74fb55e20cf77c828868dc4f09cb75c0cbe369b',
    FRAMES: 'f34e003ab9b342f22250903c0d47b8e7cab4cbb4e5f18c0dc973cd3cf514e70b',
    ORDERS: 'adbc807c624d0ec8b1f82e09156c3c197a8bb997bcd2adcb5afc1e7f8d06c287',
    FILLS: 'b3585babdacf788d3a7da9d0e3e908ad49e52b6c0df63e94d107c9c713c8ca48',
    POSTINGS: 'eec6b048f9637fb028915e7d9a6a9076d3c970cdb52f7f4f75b1f9323bb7e009',
    EVENTS[0]: '3c95c4c23a46157a6124630d20fa9e67c4bcac77cf67c4d2c3fe27ae5e80128a',
    EVENTS[1]: '7d60b6f542b7ff44fefb7c7b278418723f7f0037a954092ba310b159092a3d24',
    PRIOR: 'caaa166d629aab38b652b79a4255a151a4687a1454656d55db41b9bb2ad72c08',
    RIGHTS: 'bb2bacc5788ecaabcf86daf5b2569f467e5acf8d67b4f293318c29490033cbc1',
}
MODELS = ('H', 'B', 'M')
ARCHIVE = 'ARCHIVE_R21'
PREPARATION = 'PREPARATION_ONLY'
FE = ('CUSIP.337932107', '2020-02-06')
RIGHT_KEY = ('model', 'security_id', 'origin')
FILL_KEY = ('model', 'signal', 'execution', 'security_id')
RECEIPTS = ('model', 'payout', 'date', 'accrued_usd', 'paid_usd', 'open_usd', 'available_next_usd', 'scope')
PAYOUTS = ('model', 'payout', 'delay_mask', 'second_signal', 'available_for_second_reserve_usd', 'second_execution',
           'available_at_second_open_usd', 'available_after_archive_next_open_usd', 'open_count', 'open_usd', 'scope')
OPEN_END = ('model', 'payout', 'security_id', 'origin', 'planned_date', 'quantity_at_ex', 'amount_usd', 'status', 'scope')
EFFECTS = ('model', 'security_id', 'origin', 'planned_date', 'payout', 'second_reserve_loss_usd',
           'archive_next_open_loss_usd', 'extra_open_usd', 'scope')
CALENDAR = ('model', 'policy', 'security_id', 'origin', 'planned_date', 'amount_usd', 'action', 'conditional_close',
            'conditional_next_open', 'modeled_credit_usd', 'modeled_available_next_usd', 'open_after_usd',
            'actual_credit', 'actual_available', 'transition', 'scope')
FE_SUMMARY = ('model', 'policy', 'security_id', 'origin', 'action', 'conditional_close', 'conditional_next_open',
              'open_before_count', 'open_after_count', 'open_before_usd', 'open_after_usd', 'modeled_credit_usd',
              'modeled_inside_session_usd', 'modeled_available_next_usd', 'actual_credit', 'actual_available',
              'transition', 'scope')


class Refusal(ValueError):
    """Статус отказа до формирования результата"""

    def __init__(self, status, reason):
        super().__init__(f'{status}: {reason}')
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal('STOP', reason)


def iso_day(text):
    parsed = date.fromisoformat(text)
    require(parsed.isoformat() == text, 'invalid_iso_date')
    return text


def usd(value):
    """Точная конечная десятичная запись без округления"""
    value = Fraction(value)
    remaining = value.denominator
    twos = fives = 0
    while remaining % 2 == 0:
        twos += 1
        remaining //= 2
    while remaining % 5 == 0:
        fives += 1
        remaining //= 5
    require(remaining == 1, 'nondecimal_usd')
    places = max(twos, fives)
    scale = 10 ** places
    units, tail = divmod(abs(value.numerator) * scale // value.denominator, scale)
    sign = '-' if value < 0 else ''
    return f'{sign}{units}.{tail:0{places}d}'.rstrip('0').rstrip('.') if places else f'{sign}{units}'


def optional_due(text):
    return None if text in ('', 'UNKNOWN') else iso_day(text)


def integer(value):
    require(isinstance(value, str) and re.fullmatch(r'-?(0|[1-9][0-9]*)', value), 'invalid_integer_quantity')
    return int(value)


@dataclass(frozen=True, slots=True)
class SessionCalendar:
    sessions: tuple[str, ...]
    covered_from: str
    covered_through: str

    def __post_init__(self):
        require(iso_day(self.covered_from) <= iso_day(self.covered_through), 'calendar:bounds')
        require(tuple(sorted(set(self.sessions))) == self.sessions and all(
            self.covered_from <= iso_day(day) <= self.covered_through for day in self.sessions), 'calendar:sessions')

    def first_close(self, planned):
        if planned is None or not self.covered_from <= planned <= self.covered_through:
            return None
        return next((day for day in self.sessions if day >= planned), None)

    def next_open(self, close):
        return next((day for day in self.sessions if day > close), None) if close in self.sessions else None


@dataclass(frozen=True, slots=True)
class Event:
    issue: str
    origin: str
    planned: str | None
    per_share: Fraction


@dataclass(frozen=True, slots=True)
class Right:
    model: str
    issue: str
    origin: str
    planned: str | None
    quantity: int
    amount: Fraction

    @property
    def key(self):
        return self.model, self.issue, self.origin


@dataclass(frozen=True, slots=True)
class Payment:
    right: Right
    close: str
    next_open: str | None
    evidence_ref: str


@dataclass(frozen=True, slots=True)
class ReceiptProof:
    key: tuple[str, str, str]
    amount: Fraction
    credited_on: str
    spendable_on: str | None
    account_evidence_ref: str


@dataclass(frozen=True, slots=True)
class DividendState:
    model: str
    basis: str
    open_rights: tuple[Right, ...] = ()
    payments: tuple[Payment, ...] = ()

    def __post_init__(self):
        keys = [right.key for right in self.open_rights] + [payment.right.key for payment in self.payments]
        require(self.basis in ('MODEL', 'CONFIRMED') and len(keys) == len(set(keys))
                and all(key[0] == self.model for key in keys), 'state:duplicate_or_foreign_right')


def accrue_before_trades(state, day, pre_trade_positions, events):
    """Создать право даже при нулевом количестве на дату ex"""
    iso_day(day)
    new = []
    for event in events:
        quantity = pre_trade_positions.get(event.issue, 0)
        require(event.origin == day and type(quantity) is int and quantity >= 0 and event.per_share >= 0,
                'entitlement:date_quantity_or_rate')
        require(event.planned is None or iso_day(event.planned) >= day, 'entitlement:plan_before_origin')
        new.append(Right(state.model, event.issue, day, event.planned, quantity, quantity * event.per_share))
    return replace(state, open_rights=state.open_rights + tuple(new)), tuple(new)


def close_modeled(state, day, calendar, approved):
    """Применить только разрешенные для копии платежи в первое допустимое закрытие"""
    require(state.basis == 'MODEL', 'payment:model_basis_required')
    if calendar is None or day not in calendar.sessions:
        return state, ()
    new = tuple(Payment(right, day, calendar.next_open(day), 'MODEL_ONLY') for right in state.open_rights
                if right.key in approved and calendar.first_close(right.planned) == day)
    keys = {payment.right.key for payment in new}
    return replace(state, open_rights=tuple(r for r in state.open_rights if r.key not in keys),
                   payments=state.payments + new), new


def confirm_receipt(state, calendar, proof):
    """Принять проверенное извне свидетельство счета и даты расходуемости"""
    require(state.basis == 'CONFIRMED', 'payment:confirmed_basis_required')
    right = next((r for r in state.open_rights if r.key == proof.key), None)
    if right is None:
        raise Refusal('STOP', 'payment:closed_or_unknown_right')
    if calendar is None or right.planned is None or not proof.account_evidence_ref.strip() or proof.spendable_on is None:
        return state
    first = calendar.first_close(right.planned)
    next_open = calendar.next_open(proof.credited_on)
    if first is None or next_open is None or proof.spendable_on not in calendar.sessions:
        return state
    require(proof.amount == right.amount and first <= proof.credited_on and next_open <= proof.spendable_on,
            'payment:conflicting_amount_or_phase')
    payment = Payment(right, proof.credited_on, proof.spendable_on, proof.account_evidence_ref)
    return replace(state, open_rights=tuple(r for r in state.open_rights if r.key != proof.key),
                   payments=state.payments + (payment,))


def available_at_open(state, day, calendar):
    """Накопленные поступления своего режима на известном открытии"""
    if calendar is None or day not in calendar.sessions:
        return Fraction()
    return sum((p.right.amount for p in state.payments if p.next_open is not None and p.next_open <= day), Fraction())


def modeled_available_next(state):
    require(state.basis == 'MODEL', 'payment:modeled_next_only')
    return sum((p.right.amount for p in state.payments), Fraction())


def read_pinned(root):
    files = {}
    for path, digest in PINS.items():
        try:
            raw = (root / path).read_bytes()
        except OSError as error:
            raise Refusal('UNKNOWN', f'input_unavailable:{path}') from error
        require(hashlib.sha256(raw).hexdigest() == digest, f'input_hash_mismatch:{path}')
        files[path] = raw
    return files


def read_csv(raw, label):
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8'), newline=''), strict=True)
    header = reader.fieldnames
    require(header and len(header) == len(set(header)), f'{label}:invalid_header')
    rows = list(reader)
    require(all(None not in row and None not in row.values() for row in rows), f'{label}:invalid_row')
    return rows


def keyed(rows, fields, label):
    result = {}
    for row in rows:
        key = tuple(row[field] for field in fields)
        require(all(isinstance(value, str) and value for value in key), f'{label}:invalid_key')
        require(key not in result, f'{label}:duplicate_key:{"/".join(key)}')
        result[key] = row
    return result


def load_archive(files, frames):
    dates = tuple(sorted(d for scope, d in frames if scope == ARCHIVE))
    first_signal = frames[(ARCHIVE, dates[0])]['signal']
    second_signal = frames[(ARCHIVE, dates[-1])]['signal']
    require(len(dates) == 22 and (dates[0], dates[-1], first_signal, second_signal) ==
            ('2020-01-02', '2020-02-03', '2019-12-31', '2020-01-31'), 'archive:frames')
    calendar = SessionCalendar(dates, dates[0], dates[-1])
    orders = keyed(read_csv(files[ORDERS], 'orders'), FILL_KEY, 'orders')
    fills = keyed(read_csv(files[FILLS], 'fills'), FILL_KEY, 'fills')
    require(len(orders) == 67 and orders.keys() == fills.keys(), 'archive:fixed_packet_keys')
    quantities = {}
    for (model, signal, day, issue), row in fills.items():
        require(model in MODELS and day in dates and frames[(ARCHIVE, day)]['signal'] == signal,
                'archive:fill_outside_scope')
        order = integer(orders[(model, signal, day, issue)]['signed_order'])
        signed = integer(row['archived_fill'])
        require(order * signed >= 0 and abs(signed) <= abs(order), 'archive:fill_exceeds_order')
        quantities[(model, day, issue)] = signed
    raw_events = keyed([row for path in EVENTS for row in read_csv(files[path], 'terms')], ('security_id', 'date'), 'terms')
    events = {(issue, ex): Event(issue, ex, optional_due(r['scheduled_date']),
                                Fraction(r['per_share_usd'])) for (issue, ex), r in raw_events.items()}
    require(len(events) == 5 and all(ex in dates for _, ex in events), 'archive:ex_scope')
    posted = keyed([r for r in read_csv(files[POSTINGS], 'postings') if r['type'] == 'dividend_payment'],
                   RIGHT_KEY, 'modeled_postings')
    reached = {(issue, ex): calendar.first_close(event.planned) for (issue, ex), event in events.items()
               if calendar.first_close(event.planned) is not None}
    require(len(reached) == 3 and posted.keys() == {(model, *key) for model in MODELS for key in reached},
            'archive:modeled_payment_keys')
    approved = frozenset(key for key, row in posted.items() if row['date'] == reached[key[1:]])
    require(len(approved) == len(posted), 'archive:modeled_payment_dates')
    return calendar, first_signal, second_signal, quantities, events, reached, approved


def archive_outputs(files, frames):
    calendar, first_signal, second_signal, quantities, events, reached, approved = load_archive(files, frames)
    order = sorted(reached, key=lambda key: (reached[key], key))
    combinations = {}
    for bits in product('01', repeat=3):
        mask = ''.join(bits)
        name = 'PLAN' if mask == '000' else 'DELAY_ALL' if mask == '111' else f'DELAY_{mask}'
        combinations[name] = (mask, {key for key, bit in zip(order, bits) if bit == '1'})
    receipts, payouts, remaining, effects = [], [], [], []
    summary = {}
    for model in MODELS:
        for name, (mask, delay) in combinations.items():
            state = DividendState(model, 'MODEL')
            positions = {}
            allowed = frozenset(row for row in approved if row[1:3] not in delay)
            common = {'model': model, 'payout': name, 'scope': ARCHIVE}
            receipts.append({**common, 'date': first_signal, 'accrued_usd': '0', 'paid_usd': '0',
                             'open_usd': '0', 'available_next_usd': '0'})
            before_reserve = at_second_open = Fraction()
            for day in calendar.sessions:
                if day == calendar.sessions[-1]:
                    at_second_open = available_at_open(state, day, calendar)
                due_ex = [event for event in events.values() if event.origin == day]
                state, new = accrue_before_trades(state, day, positions, due_ex)
                for (m, fill_day, issue), signed in quantities.items():
                    if (m, fill_day) == (model, day):
                        positions[issue] = positions.get(issue, 0) + signed
                        require(positions[issue] >= 0, 'archive:negative_position')
                state, paid = close_modeled(state, day, calendar, allowed)
                next_total = modeled_available_next(state)
                if day == second_signal:
                    before_reserve = next_total
                receipts.append({**common, 'date': day,
                                 'accrued_usd': usd(sum((r.amount for r in new), Fraction())),
                                 'paid_usd': usd(sum((p.right.amount for p in paid), Fraction())),
                                 'open_usd': usd(sum((r.amount for r in state.open_rights), Fraction())),
                                 'available_next_usd': usd(next_total)})
            final_available = modeled_available_next(state)
            open_total = sum((r.amount for r in state.open_rights), Fraction())
            summary[(model, name)] = before_reserve, final_available, open_total
            payouts.append({**common, 'delay_mask': mask, 'second_signal': second_signal,
                            'available_for_second_reserve_usd': usd(before_reserve), 'second_execution': calendar.sessions[-1],
                            'available_at_second_open_usd': usd(at_second_open),
                            'available_after_archive_next_open_usd': usd(final_available),
                            'open_count': str(len(state.open_rights)), 'open_usd': usd(open_total)})
            for right in sorted(state.open_rights, key=lambda r: (r.origin, r.issue)):
                remaining.append({**common, 'security_id': right.issue, 'origin': right.origin,
                                  'planned_date': right.planned or 'UNKNOWN', 'quantity_at_ex': str(right.quantity),
                                  'amount_usd': usd(right.amount), 'status': 'DELAYED' if right.key[1:] in delay else 'PLAN_OUTSIDE_FRAME'})
    for model in MODELS:
        baseline = summary[(model, 'PLAN')]
        for i, (issue, origin) in enumerate(order):
            name = 'DELAY_' + ''.join('1' if j == i else '0' for j in range(len(order)))
            changed = summary[(model, name)]
            effects.append({'model': model, 'security_id': issue, 'origin': origin, 'planned_date': events[(issue, origin)].planned,
                            'payout': name, 'second_reserve_loss_usd': usd(baseline[0] - changed[0]),
                            'archive_next_open_loss_usd': usd(baseline[1] - changed[1]),
                            'extra_open_usd': usd(changed[2] - baseline[2]), 'scope': ARCHIVE})
    return {'receipts.csv': (RECEIPTS, receipts), 'payout_cases.csv': (PAYOUTS, payouts),
            'open_end.csv': (OPEN_END, remaining), 'delay_effects.csv': (EFFECTS, effects)}


def preparation_outputs(files, frames):
    prior = keyed(read_csv(files[PRIOR], 'prior'), RIGHT_KEY, 'prior')
    rights = keyed(read_csv(files[RIGHTS], 'rights'), RIGHT_KEY, 'rights')
    labels = [day for scope, day in frames if scope == PREPARATION]
    require(labels == ['2020-03-02'] and frames[(PREPARATION, labels[0])]['signal'] == '2020-02-28', 'preparation:boundary')
    day = labels[0]
    require(prior.keys() == rights.keys() and len(prior) == 18, 'preparation:rights_keys')
    rows, summary = [], []
    for model in MODELS:
        originals = []
        for (_, issue, origin), row in sorted((key, row) for key, row in prior.items() if key[0] == model):
            bound = rights[(model, issue, origin)]
            require(bound['signal'] == '2020-02-28' and row['status_at_2020_02_28'] == 'OPEN'
                    and old_unknown(row, bound) and row['planned_date'] == bound['planned_date']
                    and Fraction(row['amount_usd']) == Fraction(bound['amount_usd'])
                    and bound['blocks_transition'] == ('YES' if (issue, origin) == FE else 'NO'), 'preparation:rights_binding')
            originals.append(Right(model, issue, origin, optional_due(row['planned_date']),
                                   integer(row['quantity_before']), Fraction(row['amount_usd'])))
        require(len(originals) == 6 and sum((right.issue, right.origin) == FE for right in originals) == 1,
                'preparation:book_coverage')
        initial = DividendState(model, 'MODEL', tuple(originals))
        fe = next(right for right in originals if right.key[1:] == FE)
        require(fe.planned == '2020-03-01' and prior[fe.key]['planned_session'] == 'NO', 'preparation:fe_plan')
        trial_calendar = SessionCalendar((day,), fe.planned, day)
        for policy in ('STRICT', 'NEXT_CLOSE'):
            is_trial = policy == 'NEXT_CLOSE'
            after, payments = close_modeled(initial, day, trial_calendar, frozenset({fe.key})) if is_trial else (initial, ())
            available = modeled_available_next(after)
            open_after = {r.key: r.amount for r in after.open_rights}
            common = {'model': model, 'policy': policy, 'actual_credit': 'UNKNOWN', 'actual_available': 'UNKNOWN',
                      'transition': 'STOP', 'scope': PREPARATION}
            paid = {payment.right.key: payment for payment in payments}
            after_phase = f'NEXT_OPEN_AFTER_{day}' if is_trial else 'UNKNOWN'
            for right in originals:
                is_fe = right.key == fe.key
                action = 'CLOSE_CONDITIONAL' if right.key in paid else 'STOP' if is_fe else 'PLAN_ONLY'
                rows.append({**common, 'security_id': right.issue, 'origin': right.origin, 'planned_date': right.planned or 'UNKNOWN',
                             'amount_usd': usd(right.amount), 'action': action,
                             'conditional_close': day if right.key in paid else 'UNKNOWN',
                             'conditional_next_open': after_phase if right.key in paid else 'UNKNOWN',
                             'modeled_credit_usd': usd(right.amount) if right.key in paid else 'UNKNOWN',
                             'modeled_available_next_usd': usd(right.amount) if right.key in paid else 'UNKNOWN',
                             'open_after_usd': usd(open_after.get(right.key, Fraction()))})
            summary.append({**common, 'security_id': fe.issue, 'origin': fe.origin, 'action': 'CLOSE_CONDITIONAL' if is_trial else 'STOP',
                            'conditional_close': day if is_trial else 'UNKNOWN', 'conditional_next_open': after_phase,
                            'open_before_count': str(len(originals)), 'open_after_count': str(len(after.open_rights)),
                            'open_before_usd': usd(sum((r.amount for r in originals), Fraction())),
                            'open_after_usd': usd(sum(open_after.values(), Fraction())),
                            'modeled_credit_usd': usd(available) if is_trial else 'UNKNOWN', 'modeled_inside_session_usd': '0',
                            'modeled_available_next_usd': usd(available) if is_trial else 'UNKNOWN'})
    return {'calendar.csv': (CALENDAR, rows), 'fe_transition.csv': (FE_SUMMARY, summary)}


def old_unknown(prior, bound):
    fields = ('payment_date', 'actual_credit', 'cash_available_date', 'cash_available_amount')
    return all(prior[field] == 'UNKNOWN' for field in fields) and (bound['actual_credit'], bound['actual_available']) == ('UNKNOWN', 'UNKNOWN')


def prepare(files):
    try:
        kit = keyed(read_csv(files[KIT], 'kit'), ('path',), 'kit')
        require(len(kit) == 15 and all(kit[(path,)]['sha256'] == sha for path, sha in PINS.items() if path not in (KIT, FRAMES)), 'kit:role_pins')
        frames = keyed(read_csv(files[FRAMES], 'frames'), ('scope', 'date'), 'frames')
        require(len(frames) == 23 and {scope for scope, _ in frames} == {ARCHIVE, PREPARATION}, 'frames:coverage')
        return archive_outputs(files, frames) | preparation_outputs(files, frames)
    except Refusal:
        raise
    except (ValueError, KeyError, TypeError, ArithmeticError, csv.Error, IndexError) as error:
        raise Refusal('STOP', 'invalid_or_contradictory_calendar_input') from error


def write_csv(path, fields, rows):
    with path.open('w', encoding='utf-8', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def build(root, output):
    tables = prepare(read_pinned(root))
    output.mkdir(parents=True, exist_ok=False)
    for name, (fields, rows) in tables.items():
        write_csv(output / name, fields, rows)
    write_csv(output / 'input_versions.csv', ('path', 'sha256'),
              ({'path': path, 'sha256': sha} for path, sha in sorted(PINS.items())))
    names = sorted((*tables, 'input_versions.csv'))
    hashes = [f'{hashlib.sha256((output / name).read_bytes()).hexdigest()}  {name}\n' for name in names]
    (output / 'output.sha256').write_text(''.join(hashes), encoding='utf-8')


def main(argv):
    if len(argv) != 3:
        raise SystemExit('использование: run.py ROOT OUTPUT')
    try:
        build(Path(argv[1]).resolve(), Path(argv[2]).resolve())
    except Refusal as error:
        raise SystemExit(str(error)) from error


if __name__ == '__main__':
    main(sys.argv)

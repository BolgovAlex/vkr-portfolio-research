"""Изолированный журнал учебных прав и расчетов, суммы в миллионных долях USD."""

from copy import deepcopy
from dataclasses import dataclass, field, replace
from json import dumps
from re import fullmatch

from exit_registry import iso_date


@dataclass(frozen=True)
class Claim:
    issue: str
    kind: str
    amount_micro: int
    accrued_on: str
    planned_on: str | None
    credited_on: str | None = None
    available_on: str | None = None


@dataclass
class Ledger:
    positions: dict[str, int]
    aliases: dict[str, str]
    claims: dict[str, Claim] = field(default_factory=dict)
    applied: dict[str, str] = field(default_factory=dict)
    out_of_index: set[str] = field(default_factory=set)
    unresolved_exit: set[str] = field(default_factory=set)
    last_event_on: str = ''

    @classmethod
    def opening(cls, positions):
        for issue, shares in positions.items():
            teaching_code(issue)
            integer(shares, allow_zero=True)
        return cls(dict(positions), {issue: issue for issue in positions})


@dataclass(frozen=True)
class Transition:
    state: Ledger
    status: str
    reason: str = ''


FIELDS = {
    'DIVIDEND': ('issue', 'rate_micro', 'planned_on'),
    'SALE': ('issue', 'shares', 'price_micro', 'fee_bp', 'planned_on'),
    'SPLIT': ('issue', 'numerator', 'denominator'),
    'INDEX_EXIT': ('issue',),
    'DELIST_UNKNOWN': ('issue',),
    'RENAME': ('issue', 'old_alias', 'new_alias'),
    'REUSE_ALIAS': ('issue', 'alias'),
    'RESCHEDULE': ('claim_id', 'planned_on'),
    'CREDIT': ('claim_id',),
    'RELEASE': ('claim_id',),
}


def teaching_code(value):
    if not isinstance(value, str) or not fullmatch(r'TEST_[A-Z0-9_]+', value):
        raise ValueError(f'INVALID_TEACHING_CODE {value!r}')


def integer(value, *, allow_zero=False):
    if type(value) is not int or value < int(not allow_zero):
        raise ValueError(f'INVALID_INTEGER {value!r}')
    return value


def add_claim(state, event_id, issue, kind, amount, on, planned):
    if planned is not None and iso_date(planned) < on:
        raise ValueError('PLAN_PRECEDES_ACCRUAL')
    if amount:
        state.claims[event_id] = Claim(issue, kind, amount, on, planned)


def update_claim(state, kind, claim_id, on, event):
    if claim_id not in state.claims:
        raise ValueError(f'UNKNOWN_CLAIM_KEY {claim_id}')
    claim = state.claims[claim_id]
    if kind == 'RESCHEDULE':
        planned = event['planned_on']
        if claim.credited_on or (planned is not None and iso_date(planned) < on):
            raise ValueError('INVALID_RESCHEDULE')
        state.claims[claim_id] = replace(claim, planned_on=planned)
    elif kind == 'CREDIT':
        if claim.credited_on:
            raise ValueError('CLAIM_ALREADY_CREDITED')
        state.claims[claim_id] = replace(claim, credited_on=on)
    elif not claim.credited_on or claim.available_on:
        raise ValueError('INVALID_RELEASE_WITHOUT_NEW_CREDIT')
    else:
        state.claims[claim_id] = replace(claim, available_on=on)


def update_issue(state, kind, issue, on, event):
    teaching_code(issue)
    if kind == 'REUSE_ALIAS':
        alias = event['alias']
        teaching_code(alias)
        if alias in state.aliases or issue in state.positions:
            raise ValueError('ALIAS_OR_NEW_ISSUE_ALREADY_USED')
        state.aliases[alias] = issue
        state.positions[issue] = 0
        return None
    if issue not in state.positions:
        raise ValueError(f'UNKNOWN_TEACHING_ISSUE {issue}')
    shares = state.positions[issue]
    if kind == 'DIVIDEND':
        rate = integer(event['rate_micro'], allow_zero=True)
        add_claim(state, event['id'], issue, kind, shares * rate, on, event['planned_on'])
    elif kind == 'SALE':
        quantity, price, fee_bp = (integer(event[key], allow_zero=(key == 'fee_bp'))
                                   for key in ('shares', 'price_micro', 'fee_bp'))
        if issue in state.unresolved_exit or quantity > shares or fee_bp >= 10_000:
            raise ValueError('SALE_WITH_UNRESOLVED_EXIT_OR_INVALID_TERMS')
        gross = quantity * price
        fee, remainder = divmod(gross * fee_bp, 10_000)
        if remainder:
            raise ValueError('FEE_FRACTIONAL_MICRO_USD')
        add_claim(state, event['id'], issue, kind, gross - fee, on, event['planned_on'])
        state.positions[issue] -= quantity
    elif kind == 'SPLIT':
        new_quantity, remainder = divmod(shares * integer(event['numerator']), integer(event['denominator']))
        if remainder:
            return 'FRACTIONAL_SHARE_TERMS_UNKNOWN'
        state.positions[issue] = new_quantity
    elif kind == 'RENAME':
        old, new = event['old_alias'], event['new_alias']
        teaching_code(old)
        teaching_code(new)
        if state.aliases.get(old) != issue or new in state.aliases:
            raise ValueError('RENAME_WITHOUT_CONTINUOUS_IDENTITY')
        del state.aliases[old]
        state.aliases[new] = issue
    elif kind == 'INDEX_EXIT':
        state.out_of_index.add(issue)
    elif kind == 'DELIST_UNKNOWN':
        state.unresolved_exit.add(issue)
        return 'DELIST_TERMS_UNKNOWN'
    return None


def apply_event(state, event):
    """Принимает датированную учебную запись и возвращает новое состояние или STOP."""
    try:
        event_id, kind, on = event['id'], event['kind'], iso_date(event['on'])
        if not isinstance(event_id, str) or not event_id or kind not in FIELDS:
            raise ValueError('INVALID_EVENT_HEADER')
        if set(event) != {'id', 'kind', 'on', *FIELDS[kind]}:
            raise ValueError(f'INVALID_EVENT_FIELDS {event_id}')
        signature = dumps(event, sort_keys=True)
        if event_id in state.applied:
            if state.applied[event_id] != signature:
                raise ValueError(f'CONFLICTING_EVENT_ID {event_id}')
            return Transition(state, 'DUPLICATE')
        if on < state.last_event_on:
            raise ValueError('EVENT_BEFORE_LEDGER_CUTOFF')
        updated = deepcopy(state)
        reason = None
        if 'claim_id' in event:
            update_claim(updated, kind, event['claim_id'], on, event)
        else:
            reason = update_issue(updated, kind, event['issue'], on, event)
        if reason == 'FRACTIONAL_SHARE_TERMS_UNKNOWN':
            return Transition(state, 'UNKNOWN', reason)
        updated.applied[event_id] = signature
        updated.last_event_on = on
        return Transition(updated, 'UNKNOWN' if reason else 'OK', reason or '')
    except (ValueError, KeyError, TypeError) as error:
        return Transition(state, 'STOP', str(error))


def cash_snapshot(state, as_of):
    """Остатки до даты включительно после событий этой даты, без кредитования по плану."""
    iso_date(as_of)
    if as_of < state.last_event_on:
        raise ValueError('SNAPSHOT_BEFORE_LEDGER_CUTOFF')
    return {
        'rights_open_micro': sum(c.amount_micro for c in state.claims.values()
                                 if c.kind == 'DIVIDEND' and not c.credited_on),
        'sales_open_micro': sum(c.amount_micro for c in state.claims.values()
                                if c.kind == 'SALE' and not c.credited_on),
        'credited_blocked_micro': sum(c.amount_micro for c in state.claims.values()
                                       if c.credited_on and not c.available_on),
        'available_micro': sum(c.amount_micro for c in state.claims.values() if c.available_on),
        'open_without_plan_micro': sum(c.amount_micro for c in state.claims.values()
                                        if not c.credited_on and not c.planned_on),
        'open_past_plan_micro': sum(c.amount_micro for c in state.claims.values()
                                     if not c.credited_on and c.planned_on and c.planned_on < as_of),
        'availability_status': 'UNKNOWN' if any(not c.available_on for c in state.claims.values()) else 'OK',
        'unresolved_exits': '|'.join(sorted(state.unresolved_exit)),
    }

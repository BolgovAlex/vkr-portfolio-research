"""Допуск по ключам с рыночными, клиентскими и расчетными свидетельствами."""

from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from functools import lru_cache
import json
from zoneinfo import ZoneInfo

import exchange_calendars as xcals


PRIMARY = {'cta_primary_raw', 'cta_primary_path_receipt', 'cta_primary_cell_receipt', 'nocp_primary_dated'}
UNKNOWN = 'unverified'
NEW_YORK = ZoneInfo('America/New_York')
BOOK_FIELDS = {
    'opening_ref': 'opening_book_unverified',
    'closing_ref': 'closing_book_unverified',
    'pending_ref': 'pending_orders_unverified',
    'reconciliation_ref': 'book_reconciliation_unverified',
}


def require(condition, message):
    if not condition:
        raise ValueError(message)


def keyed(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        require(key not in result, f'Повтор ключа {fields}: {key}')
        result[key] = row
    return result


def timestamp(value):
    if not isinstance(value, str) or 'T' not in value:
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp if stamp.utcoffset() is not None else None


def iso_day(value):
    try:
        day = date.fromisoformat(value)
    except (ValueError, TypeError):
        return ''
    return value if day.isoformat() == value else ''


@dataclass(frozen=True)
class Window:
    signal: str
    sessions: tuple
    issues: tuple
    terminal: bool = False
    closing_at: str = ''

    def __post_init__(self):
        require(len(self.sessions) >= 2 and list(self.sessions) == sorted(set(self.sessions))
                and self.signal < self.sessions[0], f'Некорректный календарь {self.signal}')
        require(len(self.issues) == len(set(self.issues)), f'Повтор выпуска {self.signal}')


@dataclass
class Evidence:
    prices: dict
    markets: dict
    events: dict = field(default_factory=dict)
    event_links: dict = field(default_factory=dict)
    settlements: dict = field(default_factory=dict)
    account_event_links: dict = field(default_factory=dict)
    books: dict = field(default_factory=dict)
    coverage: dict = field(default_factory=dict)
    orders: dict = field(default_factory=dict)
    order_plans: dict = field(default_factory=dict)
    actions: dict = field(default_factory=dict)

    @classmethod
    def from_json(cls, path):
        return cls.from_mapping(json.loads(path.read_bytes()))

    @classmethod
    def from_mapping(cls, data):
        windows = [Window(row['signal'], tuple(row['sessions']), tuple(row['issues']),
                          row.get('terminal', False), row.get('closing_at', ''))
                   for row in data.get('windows', [])]
        require(len({window.signal for window in windows}) == len(windows), 'Повтор сигнала')
        evidence = cls(
            prices=keyed(data.get('prices', []), 'signal', 'issue', 'session'),
            markets=keyed(data.get('markets', []), 'signal', 'issue', 'session'),
            events={key[0]: row for key, row in keyed(data.get('events', []), 'event_id').items()},
            event_links={key: row['event_ids'] for key, row in keyed(data.get('links', []), 'signal', 'issue').items()},
            settlements={key[0]: row for key, row in keyed(data.get('settlements', []), 'session').items()},
            account_event_links={key[0]: row['event_ids'] for key, row in keyed(
                data.get('account_event_links', []), 'signal').items()},
            books={key[0]: row for key, row in keyed(data.get('books', []), 'signal').items()},
            coverage=keyed(data.get('coverage', []), 'signal', 'issue', 'account'),
            orders=keyed(data.get('orders', []), 'account', 'order_id'),
            order_plans=keyed(data.get('order_plans', []), 'account', 'issue', 'session'),
            actions=keyed(data.get('actions', []), 'account', 'event_id'),
        )
        linked_orders = set()
        for (account, issue, day), plan in evidence.order_plans.items():
            refs = plan.get('order_ids', [])
            require(plan.get('kind') in {'none', 'registered'}
                    and (not refs if plan['kind'] == 'none' else bool(refs)),
                    'План и ссылки на зарегистрированные поручения противоречат')
            require(len(refs) == len(set(refs)), 'Повтор поручения в плане')
            for ref in refs:
                key = (account, ref)
                row = evidence.orders.get(key, {})
                require(key not in linked_orders and (row.get('issue'), row.get('session')) == (issue, day),
                        f'Поручение {ref} не привязано к одному плану этого счета, выпуска и даты')
                linked_orders.add(key)
        require(linked_orders == evidence.orders.keys(), 'Есть зарегистрированное поручение без плана')
        return windows, evidence


@lru_cache(maxsize=4096)
def first_xnys_open_after(settled_day):
    calendar = xcals.get_calendar('XNYS')
    next_day = (date.fromisoformat(settled_day) + timedelta(days=1)).isoformat()
    if not calendar.first_session.date().isoformat() <= next_day <= calendar.last_session.date().isoformat():
        return None
    return calendar.session_open(calendar.date_to_session(next_day, direction='next')).to_pydatetime()


def cash_facts(record, posting_field, reference_field, *, first_open=None, sale=False):
    """Проводка и готовность денег подтверждаются отдельными записями."""
    posted_time = timestamp(record.get(posting_field))
    available_time = timestamp(record.get('available_at'))
    posting = bool(record.get(reference_field) and posted_time is not None)
    if available_time is None or not posting or available_time < posted_time:
        return posting, False
    if sale:
        next_open = first_xnys_open_after(posted_time.astimezone(NEW_YORK).date().isoformat())
        if next_open is None or available_time < next_open:
            return posting, False
    if first_open:
        planned = datetime.combine(date.fromisoformat(first_open), time(9, 30), tzinfo=NEW_YORK)
        if available_time < planned:
            return posting, False
    return posting, bool(record.get('availability_ref'))


def order_facts(order, expectation, *, terminal):
    outcome = order.get('outcome', 'unknown')
    require(outcome in {'unknown', 'filled', 'partial', 'rejected', 'cancelled'}, 'Неизвестный код исхода')
    admissibility = order.get('admissibility', 'unknown') if order.get('admissibility_ref') else 'unknown'
    reasons = []
    registered = bool(order.get('registration_ref'))
    if not registered:
        reasons.append('order_registration_unverified')
    if admissibility not in {'approved', 'rejected'}:
        reasons.append('order_admissibility_unverified')
    observed = outcome if order.get('outcome_ref') else 'unknown'
    if observed == 'unknown':
        reasons.append('order_outcome_unverified')
    origin = iso_day(order.get('origin_session'))
    if terminal and not (order.get('deferred_ref') and origin and origin < order['session']):
        reasons.append('terminal_deferred_policy_unverified')

    settling = UNKNOWN
    spendable = 'not_applicable'
    if observed in {'filled', 'partial'}:
        total, filled = order.get('lots'), order.get('filled_lots')
        valid = (isinstance(total, int) and not isinstance(total, bool) and isinstance(filled, int)
                 and not isinstance(filled, bool) and total >= filled > 0
                 and ((observed == 'filled' and total == filled) or (observed == 'partial' and total > filled)))
        if not valid or admissibility != 'approved':
            reasons.append('filled_lots_or_admissibility_unverified')
        if observed == 'partial' and not order.get('remainder_resolution_ref'):
            reasons.append('order_remainder_unverified')
        side = order.get('side')
        if side not in {'buy', 'sell'}:
            reasons.append('order_side_unverified')
        settled, available = cash_facts(order, 'settled_at', 'settlement_ref', sale=side == 'sell',
                                        first_open=expectation.get('first_open') if side == 'sell' else None)
        if settled:
            settled_day = timestamp(order['settled_at']).astimezone(NEW_YORK).date().isoformat()
            standard = expectation.get('settlement')
            chronology = settled_day >= order['session'] and (
                bool(order.get('settlement_exception_ref')) or standard and settled_day >= standard
            )
            if not chronology:
                settled = available = False
                reasons.append('trade_settlement_chronology_invalid')
        if not settled:
            reasons.append('trade_settlement_unverified')
        if side == 'sell' and not (settled and available):
            reasons.append('sale_cash_availability_unverified')
        settling = 'confirmed' if settled else UNKNOWN
        spendable = ('confirmed' if available else UNKNOWN) if side == 'sell' else 'not_applicable'
    elif observed in {'rejected', 'cancelled'}:
        if order.get('filled_lots') != 0:
            reasons.append('unfilled_lots_unverified')
        settling = 'not_applicable'
    return observed, admissibility, settling, spendable, registered, reasons


def action_state(event, proof, exit_day, closing_at=""):
    """Статусы по тому же счету и время доступности для проверяемой границы."""
    needs_stock, needs_cash = event['needs_stock'], event['needs_cash']
    close = timestamp(closing_at) if closing_at else datetime.combine(
        date.fromisoformat(exit_day), time(16), tzinfo=NEW_YORK
    )
    require(close is not None and close.astimezone(NEW_YORK).date().isoformat() == exit_day,
            'Отсечка закрытия вне даты окна')
    state = {
        'right': UNKNOWN,
        'stock_delivery': UNKNOWN if needs_stock else 'not_applicable',
        'cash_posting': UNKNOWN if needs_cash else 'not_applicable',
        'cash_availability': UNKNOWN if needs_cash else 'not_applicable',
        'cash_by_exit': UNKNOWN if needs_cash else 'not_applicable',
    }
    reasons = ['corporate_action_type_unverified'] if event.get('type_unverified') else []
    if not proof.get('right_ref') or proof.get('right') not in {'entitled', 'not_entitled'}:
        reasons.append('right_unverified')
        if event.get('contingent_payout'):
            reasons.append('contingent_disposition_unverified')
        if needs_stock:
            reasons.append('stock_delivery_unverified')
        if needs_cash:
            reasons.extend(('cash_posting_unverified', 'cash_availability_unverified'))
        return state, reasons
    state['right'] = proof['right']
    if proof['right'] == 'not_entitled':
        return dict.fromkeys(state, 'not_applicable') | {'right': 'not_entitled'}, reasons
    if event['kind'] == 'listing_continuity' and not proof.get('position_continuity_ref'):
        reasons.append('position_continuity_unverified')
    if event.get('contingent_payout'):
        terminated = timestamp(proof.get('terminated_at'))
        final = timestamp(proof.get('conditional_final_at'))
        if proof.get('terminated_without_payment_ref') and terminated and terminated <= close:
            for field_name in ('cash_posting', 'cash_availability', 'cash_by_exit'):
                state[field_name] = 'not_applicable'
            return state, reasons
        if not (proof.get('conditional_final_amount_ref') and final and final <= close):
            state['cash_posting'] = 'contingent_open'
            reasons.append('contingent_disposition_unverified')
            return state, reasons

    if needs_stock:
        delivered = timestamp(proof.get('delivered_at'))
        stock_confirmed = delivered is not None and proof.get('stock_delivery_ref')
        if stock_confirmed and delivered <= close:
            state['stock_delivery'] = 'confirmed'
        elif (proof.get('stock_claim_ref') and iso_day(proof.get('stock_due_date')) > exit_day
              and proof.get('followup_ref')):
            state['stock_delivery'] = 'verified_carried'
        else:
            reasons.append('stock_delivery_unverified')

    if needs_cash and not (event.get('cash_conditional') and proof.get('no_fraction_ref')):
        posting, available = cash_facts(proof, 'posted_at', 'posting_ref')
        due = iso_day(event.get('scheduled_pay')) or iso_day(proof.get('cash_due_date'))
        carried = due > exit_day and proof.get('cash_claim_ref') and proof.get('followup_ref')
        posted_on_time = posting and timestamp(proof['posted_at']) <= close
        available_on_time = available and timestamp(proof['available_at']) <= close
        if posting:
            state['cash_posting'] = 'confirmed' if posted_on_time else 'confirmed_later'
        if available:
            state['cash_availability'] = 'confirmed' if available_on_time else 'confirmed_later'
            state['cash_by_exit'] = 'confirmed' if available_on_time else 'not_available_at_exit'
        if not posted_on_time:
            if carried:
                state['cash_by_exit'] = 'not_available_at_exit'
                if not posting:
                    state['cash_posting'] = 'verified_carried'
            else:
                reasons.append('cash_posting_unverified')
        if not available and not carried:
            reasons.append('cash_availability_unverified')
    elif needs_cash:
        for field_name in ('cash_posting', 'cash_availability', 'cash_by_exit'):
            state[field_name] = 'not_applicable'
    return state, reasons


def book_action_reasons(window, evidence):
    book = evidence.books.get(window.signal, {})
    account = book.get('account')
    events = [(evidence.events[event_id]['effective'], reason, event_id)
              for event_id in evidence.account_event_links.get(window.signal, ())
              for reason in action_state(evidence.events[event_id], evidence.actions.get((account, event_id), {}),
                                         window.sessions[-1], window.closing_at)[1]]
    issues, days = set(window.issues), set(window.sessions)
    outside = {(order['session'], 'out_of_pool_order_unresolved', '')
               for (owner, _), order in evidence.orders.items()
               if owner == account and order['session'] in days and order['issue'] not in issues}
    outside.update((window.signal, 'out_of_pool_position_unresolved', '')
                   for issue in book.get('active_issues', ()) if issue not in issues)
    return events + sorted(outside)


def evaluate_issue(window, issue, evidence):
    signal, days = window.signal, window.sessions
    book = evidence.books.get(signal, {})
    account = book.get('account')
    book_reasons = [reason for field_name, reason in BOOK_FIELDS.items() if not (account and book.get(field_name))]
    if issue in book.get('active_issues', ()) and not book.get('active_positions_ref'):
        book_reasons.append('active_positions_unverified')
    action_coverage = evidence.coverage.get((signal, issue, account), {})
    coverage_ok = bool(account and action_coverage.get('complete_ref'))
    event_ids = evidence.event_links.get((signal, issue), ())
    require(len(event_ids) == len(set(event_ids)), 'Повтор ссылки на корпоративное право')
    results = []
    if not coverage_ok:
        results.append((signal, 'action_coverage_unverified', ''))
    for event_id in event_ids:
        event = evidence.events[event_id]
        proof = evidence.actions.get((account, event_id), {}) if account else {}
        _, reasons = action_state(event, proof, days[-1], window.closing_at)
        results.extend((event['effective'], reason, event_id) for reason in reasons)
    results.extend((signal, reason, '') for reason in book_reasons)

    daily = []
    registered_orders = set()
    for index, day in enumerate(days):
        key = (signal, issue, day)
        mark, market = evidence.prices.get(key, {}), evidence.markets.get(key, {})
        price, identity = mark.get('price', UNKNOWN), mark.get('identity', UNKNOWN)
        print_token = market.get('print_ref')
        market_source = market.get('source', '')
        product = market_source.partition(':')[0].lower().replace('_', '').replace('-', '')
        volume_only = 'crossstats' in product or 'crossvolume' in product
        print_status = ('observed' if isinstance(print_token, str) and print_token.strip()
                        and product and not volume_only else UNKNOWN)
        trade_status = market.get('trade_status', UNKNOWN)
        correction = market.get('correction_chain', UNKNOWN)
        listing = market.get('listing', UNKNOWN)
        reasons = []
        if price not in PRIMARY:
            reasons.append('primary_daily_price_unverified')
        if identity != 'dated':
            reasons.append('dated_issue_identity_unverified')

        terminal = window.terminal and index == len(days) - 1
        scheduled_boundary = index == 0 or index == len(days) - 1 and not terminal
        plan = evidence.order_plans.get((account, issue, day), {}) if account else {}
        if terminal:
            order_status = 'not_scheduled' if account and book.get('pending_ref') else 'unknown'
        else:
            order_status = 'not_boundary'
        admissibility = settling = spendable = UNKNOWN if order_status == 'unknown' else 'not_applicable'
        order_ids = plan.get('order_ids', ())
        if scheduled_boundary or order_ids:
            if listing != 'dated':
                reasons.append('primary_listing_unverified')
            if print_status != 'observed':
                reasons.append('market_print_unverified')
            if trade_status not in {'not_halted', 'halted'}:
                reasons.append('trade_status_unverified')
            if correction != 'confirmed':
                reasons.append('correction_chain_unverified')
            if not (plan.get('coverage_ref') and (order_ids or plan.get('kind') == 'none')):
                reasons.extend(('order_plan_unverified', 'order_outcome_unverified'))
                order_status = 'unknown'
                admissibility = settling = spendable = UNKNOWN
            elif plan.get('kind') == 'none':
                order_status = 'not_scheduled'
            else:
                orders = [evidence.orders[(account, order_id)] for order_id in order_ids]
                facts = [order_facts(order, evidence.settlements.get(day, {}), terminal=terminal) for order in orders]
                for order, (observed, _, _, _, registered, failures) in zip(orders, facts, strict=True):
                    if registered:
                        registered_orders.add((account, order['order_id']))
                    if observed in {'filled', 'partial'} and trade_status == 'halted':
                        failures.append('execution_conflicts_with_halt')
                    reasons.extend(failures)
                order_status, admissibility, settling, spendable = (
                    '|'.join(sorted({fact[field] for fact in facts})) for field in range(4)
                )

        daily.append({
            'session': day, 'phase': 'entry' if index == 0 else 'terminal' if terminal
            else 'exit' if index == len(days) - 1 else 'hold',
            'daily_price': price, 'identity': identity, 'price_source': mark.get('source', ''),
            'listing': listing, 'market_print': print_status, 'trade_status': trade_status,
            'corrections': correction, 'market_source': market.get('source', ''),
            'correction_source': market.get('correction_source', ''),
            'correction_for_close_observed': market.get('closing_cxe_change', False),
            'crossstats': market.get('crossstats', False),
            'calendar_order': 'required_scope' if scheduled_boundary else 'not_scheduled',
            'order_outcome': order_status,
            'order_admissibility': admissibility, 'trade_settlement': settling, 'sale_cash_availability': spendable,
            'reasons': tuple(dict.fromkeys(reasons)),
        })
        results.extend((day, reason, '') for reason in daily[-1]['reasons'])

    return daily, results, registered_orders


def summarize_window(window, evidence, *, width):
    """Используется в регулярном расчете и сквозном тесте загрузки."""
    issues = {}
    counts = Counter()
    book = evidence.books.get(window.signal, {})
    order_refs = set()
    for issue in window.issues:
        days, reasons, orders = evaluate_issue(window, issue, evidence)
        order_refs.update(orders)
        counts['primary_price_paths'] += all(day['daily_price'] in PRIMARY for day in days)
        entry, exit_ = days[0], days[-1]
        entry_seen = entry['market_print'] == 'observed' and entry['trade_status'] == 'not_halted'
        exit_seen = exit_['market_print'] == 'observed' and exit_['trade_status'] == 'not_halted'
        counts['entry_print_status'] += entry_seen
        counts['exit_print_status'] += exit_seen
        counts['both_print_status'] += entry_seen and exit_seen
        counts['strict_paths'] += not reasons
        issues[issue] = (days, reasons)

    # Доказательство завершения привязано к реально затронутым позициям и зарегистрированным заявкам.
    active = set(book.get('active_issues', ()))
    registered_issues = {evidence.orders[key]['issue'] for key in order_refs}
    required = active | registered_issues
    complete = bool(book.get('active_positions_ref') and order_refs and required <= issues.keys()
                    and not book_action_reasons(window, evidence) and all(not issues[issue][1] for issue in required))
    enough = counts['strict_paths'] >= width
    admitted = enough and complete and not window.terminal
    verdict = ('diagnostic_terminal_ready' if enough and complete else 'diagnostic_terminal_blocked'
               ) if window.terminal else 'admitted' if admitted else 'not_admitted'
    return issues, {**counts, 'width_pass': enough, 'account_complete': complete, 'admitted': admitted,
                    'registered_orders': len(order_refs), 'verdict': verdict}

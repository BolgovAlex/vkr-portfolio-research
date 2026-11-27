"""Extend original next-close paths with separately valued, locked spin-off rights."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from csv import DictReader, writer
from datetime import date
from decimal import Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as prior
from tools.data_foundation import s04_r4_cash_series as cash
from tools.data_foundation import s04_r4_early_cash as early
from tools.data_foundation import s04_r4_extended_exits as exits
from tools.data_foundation import s04_replay_r3 as overlay
from tools.data_foundation.s04_r5_quotes import OUT, PROTOCOL
from tools.s04_final.terminal import TerminalCashConfirmation, TerminalConversion, TerminalLedger
from tools.stage_close.s03 import file_info, load_json, save_json


L = prior.ledger
MARKS = OUT / 'nominal_quotes.csv'
CHILD_ACTIONS = OUT / 'child_actions.csv'
RESULT = OUT / 'replay.json'
DAILY = OUT / 'paired_daily.csv'
THREE_BPS = OUT.parent / 's04_long_3bp/result.json'
TOLERANCE = D('1e-22')


class FractionMarkLedger(L.Ledger):
    """Attach a contemporaneous reference to a CIL claim with no proved payment."""

    def _value(self, state, *, at=None):
        with localcontext() as context:
            if any(isinstance(claim.underlying_quantity, Fraction) for claim in state.receivables.values()):
                context.prec = 50
                context.rounding = ROUND_HALF_EVEN
            valuation = super()._value(state, at=at)
            moment = at or state.last_moment
            residual = []
            value = valuation.known_subtotal
            for component in valuation.unknown_components:
                prefix, _, key = component.partition(':')
                claim = state.receivables.get(key) if prefix == 'claim' else None
                mark = state.marks.get(claim.underlying_id) if claim and claim.kind == 'cash_in_lieu' else None
                if mark is None or moment is None or mark.observed_at.day != moment.day:
                    residual.append(component)
                else:
                    quantity = claim.underlying_quantity
                    if isinstance(quantity, Fraction):
                        marked_fraction = quantity * Fraction(mark.value)
                        value += D(marked_fraction.numerator) / D(marked_fraction.denominator)
                    else:
                        value += quantity * mark.value
            return L.Valuation(None if residual else value, value, tuple(residual))


class FractionTerminalLedger(FractionMarkLedger, TerminalLedger):
    pass


def fraction_terms(event, held):
    numerator, denominator = event['ratio']
    assert held == int(held)
    whole, remainder = divmod(int(held) * numerator, denominator)
    with localcontext() as context:
        context.prec = 80
        ratio = D(numerator) / D(denominator)
    return D(whole), D(remainder) / D(denominator), ratio


def stop(day, key, reason, state):
    return {'day': str(day), 'key': key, 'reason': reason,
            'held_units': str(state.positions.get(key, 0))}


def current_quotes(marks, day):
    stamp = pd.Timestamp(day)
    daily = marks.loc[stamp] if stamp in marks.index.levels[0] else None
    return daily, {} if daily is None else daily.nominal_close_candidate_usd.dropna().to_dict()


def run(plan, inputs, actions, references, child_rules, *, start, policy, bps, mode,
        terminal_rules=None, terminal_lag=None, sell_only_keys=frozenset()):
    marks, archived_events, decisions, clocks, releases, _, halts, day_trade_keys, universe, _ = inputs
    end, last_signal = (date.fromisoformat(plan[key]) for key in ('last_session', 'last_signal'))
    fee_rate = D(bps) / 10000
    parents = {event['parent_id'] for event in actions.values()}
    children = {event['child_id']: event for event in actions.values()}
    base_ids = {instrument.instrument_id for instrument in universe}
    extra = [L.Instrument(key, event['child']) for key, event in children.items() if key not in base_ids]
    if terminal_rules:
        ledger_type = FractionTerminalLedger if mode == 'locked_estimate' else TerminalLedger
    else:
        ledger_type = FractionMarkLedger if mode == 'locked_estimate' else L.Ledger
    book = ledger_type([*universe, *extra], selection_universe=base_ids - children.keys(),
                       cash=plan['initial_capital_usd'], data_mode=L.DataMode.SYNTHETIC)
    cash = D(plan['initial_capital_usd'])
    pending_sales, holdings = defaultdict(D), defaultdict(D)
    payments, payable_audit, claims, acquisitions = {}, {}, {}, []
    admitted_parent_basis, child_cash_log = set(), []
    term_log, unpaid_terminal = [], {}
    decisions_log, daily_log, fills = [], [], []
    refusals = Counter()
    orders, scheduled_day, blocked = [], None, None
    nav_checks = 0

    sessions = [day for day in clocks if start <= day <= end]
    assert sessions == sorted(sessions)
    for day_index, day in enumerate(sessions):
        if orders:
            assert day == scheduled_day
        pending_sales.pop(day, None)
        original = archived_events.get(day, {})
        event = actions.get(day)
        event_applies = event is not None and holdings[event['parent_id']] > 0
        posted = original
        if event_applies:
            parent = event['parent_id']
            assert original[parent].basis_failure and original[parent].source_symbol == event['parent']
            posted = {key: row for key, row in original.items() if key != parent}
        cash_events = terminal_rules.get(day, {}) if terminal_rules else {}
        if cash_events:
            posted = {key: row for key, row in posted.items() if key not in cash_events}
        blocked = prior.post_events(book, day, posted, payments, holdings, payable_audit)
        if blocked:
            blocked['held_units'] = str(holdings[blocked['key']])
            break
        if event_applies:
            child = event['child_id']
            held = holdings[parent]
            whole, fraction, ratio = fraction_terms(event, held)
            when = L.Moment(day, L.Phase.BEFORE_OPEN, len(posted))
            claim_id = f'{parent}:{day}:cash-in-lieu'
            evidence = L.Evidence(L.EvidenceStatus.VERIFIED, event['terms'], when)
            entry = book.apply(L.SpinOff(event_id=f'{parent}:{day}:spin-off', when=when, evidence=evidence,
                                         parent_id=parent, child_id=child, ratio=ratio, ex_date=day,
                                         fraction_claim_id=claim_id,
                                         legal_distribution_date=date.fromisoformat(event['distribution'])))
            assert entry.cash_delta == 0 and book.state.sellable.get(child, 0) == 0
            admitted_parent_basis.add(parent)
            holdings[child] += whole
            acquisitions.append({'event': f"{event['parent']}/{event['child']}", 'date': str(day),
                                 'parent_units': str(held), 'child_units': str(whole),
                                 'fraction': str(fraction), 'fraction_numerator': int(held) * event['ratio'][0] % event['ratio'][1],
                                 'fraction_denominator': event['ratio'][1], 'child_sellable': '0',
                                 'cash_delta_usd': '0', 'broker_delivery_date': None})
            if fraction:
                claim = book.state.receivables[claim_id]
                assert claim.amount is None and claim.pay_date is None
                assert abs(claim.underlying_quantity - fraction) < TOLERANCE
                claims[claim_id] = (child, fraction)
                if mode == 'locked_strict':
                    blocked = stop(day, child, 'cash_in_lieu_amount_and_availability_unconfirmed', book.state)
                    break

        before_open_index = len(posted) + 1
        for key, rule in sorted(cash_events.items()):
            if not holdings[key]:
                continue
            when = L.Moment(day, L.Phase.BEFORE_OPEN, before_open_index)
            before_open_index += 1
            evidence = L.Evidence(L.EvidenceStatus.VERIFIED, rule['terms'], when)
            event_id = f'{key}:{day}:fixed-cash-terminal'
            quantity = holdings.pop(key)
            rate = D(rule['amount_per_share'])
            posting = book.apply(TerminalConversion(event_id=event_id, when=when, evidence=evidence,
                                 old_id=key, effective_date=day, cash_per_old_share=rate,
                                 allow_locked_cash_only=rule['allow_locked_cash_only']))
            assert posting.cash_delta == 0 and key not in book.state.positions
            claim_id = event_id + ':merger_cash'
            payable_audit[claim_id] = quantity * rate
            due_index = day_index + terminal_lag if terminal_lag is not None else len(sessions)
            due = sessions[due_index] if due_index < len(sessions) else None
            unpaid_terminal[claim_id] = due
            term_log.append({'claim': claim_id, 'date': str(day), 'quantity': str(quantity),
                             'amount_usd': str(payable_audit[claim_id]), 'curve_cash_before': str(cash),
                             'modeled_credit': str(due) if due else None,
                             'observed_credit': rule['broker_credit'], 'source': rule['terms']})
        for claim_id, due in sorted(unpaid_terminal.items()):
            if due != day:
                continue
            when = L.Moment(day, L.Phase.BEFORE_OPEN, before_open_index)
            before_open_index += 1
            evidence = L.Evidence(L.EvidenceStatus.SYNTHETIC, 'scenario cash credit after modeled lag', when)
            book.apply(TerminalCashConfirmation(event_id=claim_id, when=when, evidence=evidence,
                       claim_id=claim_id, credited_amount=payable_audit[claim_id], credit_date=day))
            payments[claim_id] = day
        for index, (child, rule) in enumerate(sorted(child_rules.get(day, {}).items()), before_open_index):
            if not holdings[child]:
                continue
            if not rule['pay_date']:
                blocked = stop(day, child, rule['status'], book.state)
                break
            stamp = L.Moment(day, L.Phase.BEFORE_OPEN, index)
            evidence = L.Evidence(L.EvidenceStatus.VERIFIED, rule['source'], stamp)
            identifier = f'{child}:{day}:dividend'
            payable = date.fromisoformat(rule['pay_date'])
            amount = D(rule['amount_usd'])
            book.apply(L.DividendEntitlement(event_id=identifier, when=stamp, evidence=evidence,
                       instrument_id=child, claim_id=identifier, ex_date=day, pay_date=payable,
                       amount_per_nominal_share=amount))
            payments[identifier] = payable
            payable_audit[identifier] = holdings[child] * amount
            child_cash_log.append({'claim': identifier, 'ex_date': str(day), 'entitled_units': str(holdings[child]),
                                   'amount_usd': str(payable_audit[identifier]), 'issuer_pay_date': str(payable),
                                   'modeled_pay_date': None})
        if blocked:
            break

        daily, prices = current_quotes(marks, day)
        required = {key for key, units in holdings.items() if units}
        required.update(child for child, _ in claims.values())
        source = {}
        for key in required & (parents | children.keys()):
            replaced_parent = event_applies and key == parent
            post_spinoff_basis_gap = (key in admitted_parent_basis and key not in prices and
                                       (daily is None or key not in daily.index or
                                        daily.at[key, 'quote_status'] == 'unresolved_price_basis'))
            if (day, key) in references and (key in children or replaced_parent or post_spinoff_basis_gap):
                reference = references[day, key]
                prices[key] = reference['price']
                source[key] = reference['source']
            elif replaced_parent:
                prices.pop(key, None)
        missing = required - prices.keys()
        if missing:
            key = min(missing)
            if key in children or event_applies and key == parent:
                reason = 'missing_admitted_nominal_spinoff_close'
            else:
                reason = (daily.at[key, 'quote_status'] if daily is not None and key in daily.index
                          else 'missing_fresh_close')
            blocked = stop(day, key, reason, book.state)
            blocked['affected_positions'] = sorted(missing)
            break

        is_signal = day in decisions and day <= last_signal
        marks_needed = required | (prices.keys() & {key for key, _, _ in orders})
        book_marked = bool(orders or is_signal or event_applies or cash_events)
        if book_marked:
            phase = L.Phase.OPEN if orders else L.Phase.CLOSE
            for index, key in enumerate(sorted(marks_needed)):
                price = prior.quote(prices[key], day, phase, source.get(key, 'conditional nominal archive close'))
                book.apply(L.SetMark(event_id=f'close-mark:{day}:{key}', when=L.Moment(day, phase, index),
                           evidence=price.evidence, instrument_id=key, price=price))
        for sequence, (key, amount, limit) in enumerate(orders, start=len(marks_needed)):
            assert key not in children
            if terminal_rules and book.canceled(key):
                refusals['terminal_security_inactive'] += 1
                continue
            item = original.get(key)
            if (day, key) in halts:
                refusals['source_halt_at_close'] += 1
                continue
            if amount > 0 and (day, key) in sell_only_keys:
                refusals['reference_only_admitted_for_sale'] += 1
                continue
            if (day, key) not in day_trade_keys:
                refusals['no_independent_positive_volume_on_session'] += 1
                continue
            if key not in prices or (item is not None and (item.basis_failure or item.cash_failure or item.split_ratio != 1)):
                refusals['unknown_price_or_event'] += 1
                continue
            raw = prior.quote(prices[key], day, L.Phase.TRADE, source.get(key, 'conditional nominal archive close'), fill=True)
            if (amount > 0 and raw.value > limit) or (amount < 0 and raw.value < limit):
                refusals['outside_presubmitted_limit'] += 1
                continue
            fee = abs(amount) * raw.value * fee_rate
            if amount > 0 and amount * raw.value + fee > cash - sum(pending_sales.values()):
                refusals['insufficient_settled_cash'] += 1
                continue
            book.apply(L.Trade(event_id=f'close-trade:{key}:{day}', when=L.Moment(day, L.Phase.TRADE, sequence),
                               evidence=raw.evidence, instrument_id=key, quantity=amount, price=raw, fee=fee))
            holdings[key] += amount
            cash -= amount * raw.value + fee
            if amount < 0:
                pending_sales[releases[day]] += -amount * raw.value - fee
            fills.append((day, key, amount, raw.value, fee))
        orders = []
        for index, claim_id in enumerate(sorted(claim for claim, due in payments.items() if due <= day)):
            moment = L.Moment(day, L.Phase.PAYMENT, index)
            evidence = L.Evidence(L.EvidenceStatus.SYNTHETIC, 'modeled payable-date cash', moment)
            book.apply(L.PayClaim(event_id=f'pay:{claim_id}', when=moment, evidence=evidence, claim_id=claim_id))
            cash += payable_audit.pop(claim_id)
            del payments[claim_id]
            unpaid_terminal.pop(claim_id, None)
            for row in child_cash_log:
                if row['claim'] == claim_id:
                    row['modeled_pay_date'] = str(day)
        state = book.state
        positions = {key: units for key, units in state.positions.items() if units}
        assert positions == {key: units for key, units in holdings.items() if units}
        assert state.cash == cash and cash >= sum(pending_sales.values())
        assert {key: claim.amount for key, claim in state.receivables.items() if claim.amount is not None} == payable_audit
        assert {key for key, claim in state.receivables.items() if claim.amount is None} == claims.keys()
        assert all(state.sellable.get(key, 0) == 0 for key in children)
        expected = (cash + sum(payable_audit.values()) + sum(units * D(str(prices[key])) for key, units in positions.items())
                    + sum(units * D(str(prices[key])) for key, units in claims.values()))
        if book_marked:
            assert abs(book.valuation().total - expected) < TOLERANCE
            nav_checks += 1
        daily_log.append((day, expected, len(positions), len(state.receivables)))
        if is_signal:
            signal = decisions[day]
            scheduled, = signal.next_scheduled_session.unique()
            scheduled_day = pd.Timestamp(scheduled).date()
            assert signal.signal_at_utc.max() < clocks[scheduled_day]
            orders = prior.order_batch(state, signal, expected, cash - sum(pending_sales.values()),
                                       policy, plan, fee_rate, round_limits=True)
            orders = [order for order in orders if order[0] not in children]
            decisions_log.append((day, len(signal), tuple(orders)))

    if blocked:
        state = book.state
        blocked['state_at_stop'] = {'cash_including_unsettled_usd': str(state.cash), 'nav': None,
            'unsettled_sales_usd': {str(day): str(value) for day, value in pending_sales.items()},
            'positions': {key: str(value) for key, value in state.positions.items() if value},
            'other_known_claims_usd': {key: str(value) for key, value in payable_audit.items()},
            'unconfirmed_claims': {key: {'child_id': child, 'quantity': str(qty), 'amount_usd': None, 'pay_date': None}
                                   for key, (child, qty) in claims.items()}}
    final_day, final_nav, _, _ = daily_log[-1]
    result = {'start': str(start), 'policy': policy, 'cost_bps': bps, 'mode': mode,
              'last_completed_session': str(final_day), 'final_completed_nav_usd': str(final_nav),
              'daily_marks': len(daily_log), 'independent_nav_checks': nav_checks, 'decisions': len(decisions_log),
              'fills': len(fills), 'refusals': dict(refusals), 'total_fees_usd': str(sum(row[-1] for row in fills)),
              'unknown': blocked, 'acquisitions': acquisitions, 'new_child_cash_claims': child_cash_log}
    if terminal_rules:
        result['terminal_claims'] = term_log
        result['pending_terminal_claims'] = {claim: str(payable_audit[claim]) for claim in unpaid_terminal}
    return result, decisions_log, fills, daily_log


def inputs_and_baseline():
    inputs = exits.load_r4_inputs()
    archived = inputs[1]
    for path in (early.TERMS, cash.TERMS, cash.ALTRIA, cash.AGILENT):
        assert overlay.apply_cash(archived, path)['added'] > 0
    r4 = load_json(exits.BASELINE)['runs']
    cashier = load_json(cash.OUT / 'replay.json')
    progressed = {row['issuer_cash_series']['start']: 'issuer_cash_series' for row in cashier['paired_controls']}
    del progressed['2014-03-31']
    updated_cash = [row['updated'] for row in cashier['agilent_followup']['paired_controls']]
    updated_cash.extend(row['issuer_cash_series'] for row in cashier['paired_controls']
                        if row['issuer_cash_series']['start'] in progressed)
    event_codes = {(row['ex_date'], row['parent_id']) for row in load_json(PROTOCOL)['events']}
    legacy = [row for row in [*r4, *updated_cash] if row['unknown'] and
               (row['unknown']['day'], row['unknown']['key']) in event_codes]
    assert len(legacy) == 10
    current = [{key: value for key, value in row.items()
                if key not in ('common_end', 'complete', 'common', 'aph_sales')}
               for row in load_json(THREE_BPS)['runs'] if row['unknown'] and
               (row['unknown']['day'], row['unknown']['key']) in event_codes]
    assert len(current) == 5
    return inputs, [*legacy, *current]


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    protocol = load_json(PROTOCOL)
    plan = load_json(prior.PROTOCOL)
    inputs, stalled = inputs_and_baseline()
    actions = {date.fromisoformat(event['ex_date']): event for event in protocol['events']}
    with MARKS.open(newline='', encoding='utf-8') as stream:
        rows = list(DictReader(stream))
    marks = {(date.fromisoformat(row['date']), row['security_id']):
             {'price': D(row['close_usd']), 'source': row['source']} for row in rows if row['close_usd']}
    assert len(marks) == sum(bool(row['close_usd']) for row in rows)
    child_rules = defaultdict(dict)
    with CHILD_ACTIONS.open(newline='', encoding='utf-8') as stream:
        for row in DictReader(stream):
            child_rules[date.fromisoformat(row['date'])][row['security_id']] = row
    pairs = []
    audit_rows = []
    with localcontext() as context:
        context.prec = 40
        for old in stalled:
            args_run = {'start': date.fromisoformat(old['start']), 'policy': old['policy'], 'bps': old['cost_bps']}
            original, *baseline = prior.replay(plan, inputs, **args_run)
            assert original == old, (original, old)
            day = date.fromisoformat(old['unknown']['day'])
            entry = {'baseline': old, 'unchanged_prefix': [len(trace) for trace in baseline]}
            _, fraction, _ = fraction_terms(actions[day], D(old['unknown']['held_units']))
            modes = ('locked_strict', 'locked_estimate') if fraction else ('locked_strict',)
            for mode in modes:
                result, *traces = run(plan, inputs, actions, marks, child_rules, **args_run, mode=mode)
                for observed, replayed in zip(baseline, traces, strict=True):
                    assert observed == [row for row in replayed if row[0] < day]
                assert result['acquisitions'][0]['date'] == str(day)
                print(old['start'], old['cost_bps'], mode, old['daily_marks'], result['daily_marks'],
                      result['last_completed_session'], result['unknown'] and result['unknown']['reason'], flush=True)
                entry[mode] = result
                audit_rows.extend((old['start'], old['policy'], old['cost_bps'], mode, *record)
                                  for record in traces[2])
            pairs.append(entry)
    if args.check:
        with DAILY.open(encoding='utf-8', newline='') as stream:
            rows = list(DictReader(stream))
        assert [tuple(row.values()) for row in rows] == [tuple(map(str, row)) for row in audit_rows]
    else:
        with DAILY.open('w', newline='', encoding='utf-8') as stream:
            table = writer(stream, lineterminator='\n')
            table.writerow(('start', 'policy', 'cost_bps', 'mode', 'date', 'nav_usd', 'positions', 'claims'))
            table.writerows(audit_rows)
    report = {'protocol': protocol['id'], 'controls': pairs, 'broker_delivery_certified': False,
              'strict_auction_execution_certified': False, 'reserved_outcomes_read': False,
              'inputs': [file_info(path) for path in (PROTOCOL, prior.PROTOCOL, MARKS, CHILD_ACTIONS, exits.BASELINE,
                                                     THREE_BPS, cash.OUT / 'replay.json', early.TERMS, cash.TERMS, cash.ALTRIA,
                                                     cash.AGILENT, *inputs[-1])],
              'output': file_info(DAILY),
              'code': [file_info(Path(name)) for name in (__file__, prior.__file__, L.__file__, overlay.__file__,
                                                         exits.__file__, cash.__file__, early.__file__)]}
    if args.check:
        assert report == load_json(RESULT)
    else:
        save_json(RESULT, report)


if __name__ == '__main__':
    main()

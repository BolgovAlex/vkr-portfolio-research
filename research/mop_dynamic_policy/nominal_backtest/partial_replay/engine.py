"""Experimental quantity-capped replay, preserving the frozen S04 engine.

The state transition follows S04 replay at 9ecb0bc. The experimental step
is confined to the quantity after the price and trading checks.
"""

from collections import Counter, defaultdict
from datetime import date

import pandas as pd

from tools.data_foundation import s04_close_replay as legacy


D = legacy.D
ledger = legacy.ledger


def replay(plan, inputs, *, start, policy, bps, use_cta=False, mutation=None, execution_caps=None):
    marks, actions, decisions, clocks, releases, tape, halts, day_trade_keys, universe, _ = inputs
    end = date.fromisoformat(plan['last_session'])
    last_signal = date.fromisoformat(plan['last_signal'])
    fee_rate = D(bps) / 10000
    book = ledger.Ledger(universe, cash=plan['initial_capital_usd'], data_mode=ledger.DataMode.SYNTHETIC)
    remaining_caps = {key: D(value) for key, value in (execution_caps or {}).items()}
    pending_sales = defaultdict(D)
    share_audit = defaultdict(D)
    claim_audit = {}
    cash_audit = D(plan['initial_capital_usd'])
    payments = {}
    orders = []
    scheduled_day = None
    decisions_log, daily_log, fills = [], [], []
    fill_order_numbers = []
    refused = Counter()
    blocked = None
    nav_checks = 0
    cta_used = 0
    def cash_available():
        return book.state.cash - sum(pending_sales.values())

    for day in (day for day in clocks if start <= day <= end):
        if orders:
            assert day == scheduled_day
        pending_sales.pop(day, None)
        posted_events = actions.get(day, {})
        blocked = legacy.post_events(book, day, posted_events, payments, share_audit, claim_audit)
        if blocked:
            blocked['held_units'] = str(book.state.positions[blocked['key']])
            break
        held = {key for key, units in book.state.positions.items() if units}
        daily = marks.loc[pd.Timestamp(day)] if pd.Timestamp(day) in marks.index.levels[0] else None
        prices = {} if daily is None else daily.nominal_close_candidate_usd.dropna().to_dict()
        sources = {}
        if use_cta:
            for key in prices.keys() & (held | {x[0] for x in orders}):
                if (day, key) in tape:
                    prices[key] = tape[day, key]
                    sources[key] = 'CTA end-of-day close sensitivity'
        if mutation and day == mutation[0] and mutation[1] in prices:
            prices[mutation[1]] *= 1.2
        missing = held - prices.keys()
        if missing:
            key = min(missing)
            reason = 'missing_fresh_close'
            if daily is not None and key in daily.index:
                reason = daily.at[key, 'quote_status']
            blocked = {'day': day.isoformat(), 'key': key, 'reason': reason,
                       'affected_positions': sorted(missing), 'held_units': str(book.state.positions[key])}
            break
        is_signal = day in decisions and day <= last_signal
        marks_needed = held | (prices.keys() & {key for key, _, _ in orders})
        book_marked_today = bool(orders or is_signal)
        if book_marked_today:
            # OPEN is the ledger's pre-trade slot. Both quote maps here use closing data.
            phase = ledger.Phase.OPEN if orders else ledger.Phase.CLOSE
            for index, key in enumerate(sorted(marks_needed)):
                price = legacy.quote(prices[key], day, phase, sources.get(key, 'conditional nominal archive close'))
                book.apply(ledger.SetMark(event_id=f'close-mark:{day}:{key}', when=ledger.Moment(day, phase, index),
                           evidence=price.evidence, instrument_id=key, price=price))
        for order_number, (key, amount, limit) in enumerate(orders, start=1):
            sequence = len(marks_needed) + order_number - 1
            item = posted_events.get(key)
            if (day, key) in halts:
                refused['source_halt_at_close'] += 1
                continue
            if day_trade_keys is not None and (day, key) not in day_trade_keys:
                refused['no_independent_positive_volume_on_session'] += 1
                continue
            if key not in prices or (item is not None and (item.basis_failure or item.cash_failure
                                                           or item.split_ratio != 1)):
                refused['unknown_price_or_event'] += 1
                continue
            raw = legacy.quote(prices[key], day, ledger.Phase.TRADE, sources.get(key, 'conditional nominal archive close'),
                        fill=True)
            if (amount > 0 and raw.value > limit) or (amount < 0 and raw.value < limit):
                refused['outside_presubmitted_limit'] += 1
                continue
            cap_key = (day, key)
            if cap_key in remaining_caps:
                shares = min(abs(amount), remaining_caps[cap_key])
                if shares == 0:
                    refused['auction_capacity_exhausted'] += 1
                    continue
                amount = shares.copy_sign(amount)
            fee = abs(amount) * raw.value * fee_rate
            if amount > 0 and amount * raw.value + fee > cash_available():
                refused['insufficient_settled_cash'] += 1
                continue
            book.apply(ledger.Trade(event_id=f'close-trade:{key}:{day}:{order_number}',
                        when=ledger.Moment(day, ledger.Phase.TRADE, sequence),
                        evidence=raw.evidence, instrument_id=key, quantity=amount, price=raw, fee=fee))
            if cap_key in remaining_caps:
                remaining_caps[cap_key] -= abs(amount)
            share_audit[key] += amount
            cash_audit -= amount * raw.value + fee
            if amount < 0:
                pending_sales[releases[day]] += -amount * raw.value - fee
            cta_used += int(key in sources)
            fills.append((day, key, amount, raw.value, fee))
            fill_order_numbers.append(order_number)
        orders = []
        for index, claim_id in enumerate(sorted(claim for claim, due in payments.items() if due <= day)):
            moment = ledger.Moment(day, ledger.Phase.PAYMENT, index)
            evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'modeled payable-date cash', moment)
            book.apply(ledger.PayClaim(event_id=f'pay:{claim_id}', when=moment, evidence=evidence, claim_id=claim_id))
            cash_audit += claim_audit.pop(claim_id)
            del payments[claim_id]
        state = book.state
        positions = {key: units for key, units in state.positions.items() if units}
        assert positions == {key: units for key, units in share_audit.items() if units}
        assert state.cash == cash_audit
        assert {key: claim.amount for key, claim in state.receivables.items()} == claim_audit
        expected = (cash_available() + sum(pending_sales.values())
                    + sum(claim.amount for claim in state.receivables.values())
                    + sum(units * D(str(prices[key])) for key, units in positions.items()))
        if book_marked_today:
            assert abs(book.valuation().total - expected) < D('1e-22')
            nav_checks += 1
        assert cash_available() >= 0
        daily_log.append((day, expected, len(positions), len(state.receivables)))
        if not is_signal:
            continue
        signal = decisions[day]
        scheduled = signal.next_scheduled_session.unique()
        assert len(scheduled) == 1 and signal.signal_at_utc.max() < clocks[pd.Timestamp(scheduled[0]).date()]
        scheduled_day = pd.Timestamp(scheduled[0]).date()
        orders = legacy.order_batch(state, signal, expected, cash_available(), policy, plan, fee_rate,
                             round_limits=day_trade_keys is not None)
        assert sum(qty * limit * (1 + fee_rate) for _, qty, limit in orders if qty > 0) <= cash_available()
        decisions_log.append((day, len(signal), tuple(orders)))
    if blocked:
        state = book.state
        blocked['state_at_stop'] = {'cash_including_unsettled_usd': str(state.cash),
            'unsettled_sales_usd': {day.isoformat(): str(value) for day, value in pending_sales.items()},
            'other_known_claims_usd': {key: str(value) for key, value in claim_audit.items()},
            'positions': {key: str(qty) for key, qty in state.positions.items() if qty}, 'nav': None}
    result = {'start': start.isoformat(), 'last_completed_session': daily_log[-1][0].isoformat(),
              'daily_marks': len(daily_log), 'independent_nav_checks': nav_checks,
              'policy': policy, 'cost_bps': bps, 'cta_sensitivity': use_cta, 'cta_fills': cta_used,
              'decisions': len(decisions_log), 'fills': len(fills), 'refusals': dict(refused),
              'fill_order_numbers': fill_order_numbers,
              'unknown': blocked, 'total_fees_usd': str(sum(fill[-1] for fill in fills)),
              'max_positions': max(row[2] for row in daily_log), 'marks_used_for_nav': sum(row[2] for row in daily_log)}
    return result, decisions_log, fills, daily_log

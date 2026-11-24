"""Optional S04 mark-only accounting for undelivered stock and fractional rights."""

from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, field
from decimal import ROUND_FLOOR
from unittest.mock import patch

import pandas as pd

from integration import corporate_events_i1 as ledger
from tools.s09 import wide_2020_risk_gate as gate


D = gate.D
ENGINE = gate.replay.ENGINE
VERIFIER = gate.replay.VERIFIER
MARK = gate.replay.joint.MARK


@dataclass(frozen=True)
class SpinOff:
    child: str
    numerator: int
    denominator: int

    def __post_init__(self):
        if not self.child or self.numerator <= 0 or self.denominator <= 0:
            raise ValueError('A positive stock distribution ratio and child are required')


@dataclass(frozen=True)
class RightsTape:
    spin_offs: dict = field(default_factory=dict)
    valuation_only: frozenset = frozenset()
    split_fractions: dict = field(default_factory=dict)

    @property
    def locked_ids(self):
        return {right.child for right in self.spin_offs.values()} | set(self.split_fractions.values())

    def prepare(self, tape):
        """Register economic instruments and publish split-fraction marks, without new fills."""
        marks, events, signals, clocks, releases, cta, halts, trade, instruments, files = tape
        instruments = {item.instrument_id: item for item in instruments}
        for (day, parent), right in self.spin_offs.items():
            if parent == right.child or parent not in instruments or parent in events.get(day, {}):
                raise ValueError(f'Conflicting stock distribution {parent} on {day}')
        registrations = {key: ledger.Instrument(key, key) for key in self.locked_ids - instruments.keys()}
        instruments.update(registrations)
        valuation = []
        for (day, parent), child in self.split_fractions.items():
            if parent not in instruments or child == parent or events[day][parent].split_ratio == 1:
                raise ValueError(f'Expected an effective split for {parent} on {day}')
            parent_marks = marks.xs(parent, level='security_id').loc[pd.Timestamp(day):].copy()
            parent_marks.index = pd.MultiIndex.from_arrays(
                [parent_marks.index, [child] * len(parent_marks)], names=marks.index.names)
            valuation.append(parent_marks)
        if valuation:
            marks = pd.concat([marks, *valuation], verify_integrity=True).sort_index()
        boundary = self.spin_offs.keys() | self.split_fractions.keys()
        tradable = {(day, key) for day, key in trade
                    if (day, key) not in self.valuation_only and (day, key) not in boundary
                    and key not in self.locked_ids}
        return (marks, events, signals, clocks, releases, cta, halts, tradable, list(instruments.values()), files)

    def on_day(self, day):
        return {parent: item for (stamp, parent), item in self.spin_offs.items() if stamp == day}

    @contextmanager
    def adapt(self):
        """Run the unmodified S04 event/execution loop with economic positions enabled."""
        locked = self.locked_ids
        base_ledger = ledger.Ledger
        post_standard = ENGINE.post_events
        original_orders = gate.replay.nominal_orders
        audited_orders = gate.replay.independent_orders
        audited_positions = {}

        class EconomicLedger(base_ledger):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs, fractional_nominal=True)

            def _validate_state(book, state):
                super()._validate_state(state)
                for key, amount in state.positions.items():
                    if key not in locked and amount != amount.to_integral_value():
                        raise ledger.NonIntegralNominalQuantity(f'Active nominal position {key} must be whole')
                    if key in locked and state.sellable.get(key, D(0)):
                        raise ledger.UnavailableSale(f'Economic position {key} cannot be sold')

            def _trade(book, state, action):
                if action.instrument_id in locked or action.quantity != action.quantity.to_integral_value():
                    raise ledger.UnavailableSale('Only whole tradable positions can be executed')
                super()._trade(state, action)

            def _spin_off(book, state, action):
                allowed = self.spin_offs.get((action.ex_date, action.parent_id))
                if allowed is None or allowed.child != action.child_id or action.delivered:
                    raise ledger.ValidationError('Only the registered mark-only distribution is supported')
                entitlement = state.positions[action.parent_id] * D(allowed.numerator) / D(allowed.denominator)
                book._detach_right(state, action.parent_id, action.event_id, action.when)
                state.marks.pop(action.parent_id, None)
                state.positions[action.child_id] = state.positions.get(action.child_id, D(0)) + entitlement
                state.sellable[action.child_id] = D(0)

            def _dispatch(book, state, action):
                super()._dispatch(state, action)
                if isinstance(action, ledger.Split):
                    key = action.instrument_id
                    child = self.split_fractions.get((action.when.day, key))
                    if child is None:
                        return
                    amount = state.positions[key]
                    whole = amount.to_integral_value(rounding=ROUND_FLOOR)
                    if amount > whole:
                        state.positions[child] = state.positions.get(child, D(0)) + amount - whole
                        state.sellable[child] = D(0)
                    state.positions[key] = whole
                    state.sellable[key] = whole

        def post(book, day, events, payments, shares, claims):
            blocked = locked.intersection(events).intersection(key for key, qty in shares.items() if qty)
            if blocked:
                key = min(blocked)
                return {'day': str(day), 'key': key, 'reason': 'event_on_locked_economic_position'}
            stop = post_standard(book, day, events, payments, shares, claims)
            if stop:
                return stop
            for key in sorted(events.keys() & shares.keys()):
                child = self.split_fractions.get((day, key))
                if child is not None and shares[key]:
                    whole = shares[key].to_integral_value(rounding=ROUND_FLOOR)
                    shares[child] += shares[key] - whole
                    shares[key] = whole
            for parent, item in sorted(self.on_day(day).items()):
                if not shares[parent]:
                    continue
                stamp = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, len(events) + len(locked) + 1)
                # Each parent is a separate event; any existing action has a lower sequence.
                sequence = book.state.last_moment
                if sequence is not None and sequence.day == day and sequence >= stamp:
                    stamp = ledger.Moment(day, ledger.Phase.BEFORE_OPEN, sequence.sequence + 1)
                evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'dated mark-only entitlement', stamp)
                book.apply(ledger.SpinOff(event_id=f'locked:{parent}:{day}', when=stamp, evidence=evidence,
                                         parent_id=parent, child_id=item.child, ex_date=day,
                                         ratio=D(item.numerator) / D(item.denominator)))
                shares[item.child] += shares[parent] * D(item.numerator) / D(item.denominator)
            return None

        def order_filter(operation):
            def filtered(targets, references, held, nav, cash, fee, band):
                active = {key: qty for key, qty in held.items() if key not in locked}
                desired = None if targets is None else {key: weight for key, weight in targets.items() if key not in locked}
                return operation(desired, references, active, nav, cash, fee, band)
            return filtered

        def verify(case, plan, inputs, trace, fund_ids, *, mutation=None):
            audited_positions.clear()
            return self.reconcile(case, plan, inputs, trace, fund_ids, audited_positions, mutation=mutation)

        def positions(inputs, trace, opportunities):
            for day, nav, count, _ in trace[3]:
                quantities, marks = audited_positions[day]
                assert len(quantities) == count
                if day in opportunities:
                    yield day, {'weights': {key: float(qty * marks[key] / nav) for key, qty in quantities.items()},
                                'positions': {key: str(qty) for key, qty in sorted(quantities.items())},
                                'nav_usd': str(nav)}

        with (patch.object(ledger, 'Ledger', EconomicLedger), patch.object(ENGINE, 'post_events', post),
              patch.object(VERIFIER, 'reconcile', verify), patch.object(gate, 'positions_after_fills', positions),
              patch.object(gate.replay, 'nominal_orders', order_filter(original_orders)),
              patch.object(gate.replay, 'independent_orders', order_filter(audited_orders))):
            yield

    def reconcile(self, case, plan, inputs, trace, fund_ids, audited_positions, *, mutation=None):
        """Independently replay the dated rights, fills, settlement and daily NAV in USD."""
        summary, expected_orders, expected_fills, expected_daily = trace
        marks, actions, signals, clocks, releases, _, halts, trading, _, _ = inputs
        locked = self.locked_ids
        initial = D(plan['initial_capital_usd'])
        fee = D(plan['commission_bps_per_side']) / 10_000
        cash = initial
        peak, drawdown, error = initial, D(0), D(0)
        peak_day = date_of(plan['first_session'])
        peak_trough = (peak_day, peak_day)
        sales, claims, held = defaultdict(D), {}, {}
        orders, fills, daily = [], [], []
        outstanding = ()
        refused = Counter()
        paid_total, fees, turnover = D(0), D(0), D(0)
        paid_claims = 0
        stop = None
        for day in clocks:
            sales.pop(day, None)
            events = actions.get(day, {})
            current_events = sorted(held.keys() & events.keys())
            locked_events = sorted(set(current_events) & locked)
            bad_events = [key for key in current_events if events[key].basis_failure or events[key].cash_failure]
            if locked_events or bad_events:
                key = (locked_events or bad_events)[0]
                reason = 'event_on_locked_economic_position' if locked_events else events[key].event_status
                stop = (str(day), key, reason)
                break
            for key in current_events:
                event = events[key]
                assert event.split_ratio == 1 or not event.cash_usd
                quantity = held[key] * D(str(event.split_ratio))
                if (day, key) in self.split_fractions:
                    whole, fraction = divmod(quantity, D(1))
                    if fraction:
                        alias = self.split_fractions[day, key]
                        held[alias] = held.get(alias, D(0)) + fraction
                    quantity = whole
                if quantity:
                    held[key] = quantity
                else:
                    held.pop(key)
                if event.cash_usd:
                    claims[key, day] = (event.payable_on.date(), quantity * D(str(event.cash_usd)))
            for parent, grant in self.on_day(day).items():
                if parent in held:
                    held[grant.child] = held.get(grant.child, D(0)) + held[parent] * grant.numerator / grant.denominator
            timestamp = pd.Timestamp(day)
            try:
                source = marks.loc[timestamp]
                prices = source[MARK].dropna().to_dict()
            except KeyError:
                source, prices = None, {}
            if mutation and day == mutation[0] and mutation[1] in prices:
                prices[mutation[1]] *= 1.2
            prices = {key: D(str(value)) for key, value in prices.items()}
            missing = held.keys() - prices.keys()
            if missing:
                key = min(missing)
                reason = source.at[key, 'quote_status'] if source is not None and key in source.index else 'missing_fresh_close'
                stop = (str(day), key, reason)
                break
            for key, size, limit in outstanding:
                event = events.get(key)
                price = prices.get(key)
                if (day, key) in halts:
                    refused['source_halt_at_close'] += 1
                    continue
                if (day, key) not in trading:
                    refused['no_independent_positive_volume_on_session'] += 1
                    continue
                if price is None or (event and (event.basis_failure or event.cash_failure or event.split_ratio != 1)):
                    refused['unknown_price_or_event'] += 1
                    continue
                assert key not in locked and size == int(size) and price > 0
                if (size > 0 and price > limit) or (size < 0 and price < limit):
                    refused['outside_presubmitted_limit'] += 1
                    continue
                notional = size * price
                commission = abs(notional) * fee
                if size > 0 and notional + commission > cash - sum(sales.values(), D(0)):
                    refused['insufficient_settled_cash'] += 1
                    continue
                quantity = held.get(key, D(0)) + size
                assert quantity >= 0
                if quantity:
                    held[key] = quantity
                else:
                    held.pop(key)
                cash -= notional + commission
                if size < 0:
                    assert releases[day] > day
                    sales[releases[day]] += -notional - commission
                turnover += abs(notional)
                fees += commission
                fills.append((day, key, size, price, commission))
            outstanding = ()
            for item in [key for key, (pay, _) in claims.items() if pay <= day]:
                _, amount = claims.pop(item)
                cash += amount
                paid_total += amount
                paid_claims += 1
            dividends = sum((amount for _, amount in claims.values()), D(0))
            unsettled = sum(sales.values(), D(0))
            positions = sum((quantity * prices[key] for key, quantity in held.items()), D(0))
            economic = {key: quantity for key, quantity in held.items() if key in locked}
            locked_value = sum((quantity * prices[key] for key, quantity in economic.items()), D(0))
            settled = cash - unsettled
            nav = cash + dividends + positions
            reported_day, reported_nav, reported_count, reported_claims = expected_daily[len(daily)]
            error = max(error, abs(reported_nav - nav))
            assert (day, len(held), len(claims)) == (reported_day, reported_count, reported_claims)
            assert nav > 0 and settled >= 0 and error < D('1e-22')
            assert all(key not in locked or quantity > 0 for key, quantity in held.items())
            if nav > peak:
                peak, peak_day = nav, day
            current_drawdown = 1 - nav / peak
            if current_drawdown > drawdown:
                drawdown, peak_trough = current_drawdown, (peak_day, day)
            record = {'date': day, 'nav_usd': nav, 'settled_cash_usd': settled,
                      'unsettled_sales_usd': unsettled, 'dividend_receivables_usd': dividends,
                      'marked_positions_usd': positions, 'position_count': len(held),
                      'receivable_count': len(claims), 'drawdown': current_drawdown}
            if economic:
                record.update(locked_economic_value_usd=locked_value,
                              locked_economic_units={key: str(qty) for key, qty in sorted(economic.items())},
                              locked_whole_units={key: str(int(qty)) for key, qty in sorted(economic.items())},
                              locked_fractional_units={key: str(qty % 1) for key, qty in sorted(economic.items())})
            daily.append(record)
            audited_positions[day] = (held.copy(), prices)
            if day in signals:
                signal = signals[day]
                outstanding = VERIFIER.recalculate_orders(case, plan, signal, held, prices, nav, settled, fund_ids, fee)
                orders.append((day, len(signal), outstanding))
        assert len(daily) == len(expected_daily) == summary['daily_marks']
        assert orders == expected_orders and fills == expected_fills and dict(refused) == summary['refusals']
        assert fees == D(summary['total_fees_usd'])
        if stop:
            assert stop == tuple(summary['unknown'][key] for key in ('day', 'key', 'reason'))
        else:
            assert summary['unknown'] is None and not outstanding
        return ({'independent_daily_nav_marks': len(daily), 'independent_signal_batches': len(orders),
                 'independent_fills': len(fills), 'maximum_nav_error_usd': str(error),
                 'terminal_nav_usd': str(nav), 'net_return': str(nav / initial - 1),
                 'maximum_drawdown': str(drawdown), 'drawdown_peak_date': str(peak_trough[0]),
                 'drawdown_trough_date': str(peak_trough[1]), 'traded_notional_usd': str(turnover),
                 'fees_usd': str(fees), 'released_dividend_claims': paid_claims,
                 'gross_distributions_usd': str(paid_total), 'ending_receivables_usd': str(dividends),
                 'ending_unsettled_sales_usd': str(unsettled)}, daily)


def date_of(value):
    return pd.Timestamp(value).date()

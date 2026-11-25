"""Один номинальный счет SPY с одинаковым правилом сделки для сравнений."""

from collections import defaultdict
import csv
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal as D, ROUND_HALF_UP
from hashlib import sha256


from fifo import Fifo
from tools.s09.conditional_path_2020 import independent_orders, nominal_orders


ZERO = D(0)
FEE, BAND = D('.001'), D('.05')
WITHHOLDING, CAPITAL_TAX = D('.15'), D('.13')
INITIAL, DEPOSIT, GOAL = D(100000), D(1000), D(150000)


def csv_rows(path):
    with path.open(newline='') as stream:
        return list(csv.DictReader(stream))


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def cents(value):
    return value.quantize(D('.01'), rounding=ROUND_HALF_UP)


@dataclass(frozen=True)
class Tape:
    market: dict
    dividends: dict
    signals: tuple
    known_cpi: dict
    actual_cpi: dict
    receipts: dict


@dataclass(frozen=True)
class Signal:
    date: str
    month: int
    nav: D
    equity: D
    settled: D
    price: D
    prior_price: D | None
    cpi_factor: D
    prior_misses: int
    watermark_ratio: D = D(1)


def make_chooser(game, actions, budget):
    quantum = D(game.quantum)
    exposure_usd = quantum * game.collateral

    def choose(signal: Signal):
        wealth = signal.nav / signal.cpi_factor
        equity = signal.equity / signal.cpi_factor
        unbounded_units = int((equity / exposure_usd).to_integral_value(rounding=ROUND_HALF_UP))
        units = min(unbounded_units, game.levels - 1, int(wealth / exposure_usd))
        table = actions[signal.month]
        point = min(int(wealth / quantum), table.shape[-1] - 1)
        used = min(signal.prior_misses, budget)
        regime = int(signal.prior_price is not None and signal.price <= signal.prior_price * D('.95'))
        target = int(table[regime, budget - used, units, point])
        keep = target == units
        return (signal.equity if keep else target * exposure_usd * signal.cpi_factor), {
            'synthetic_regime': regime, 'budget_left': budget - used, 'prior_model_exposure_usd': units * exposure_usd,
            'wealth_index_usd': point * quantum, 'target_real_usd': target * exposure_usd,
            'projected_wealth_clipped': point != int(wealth / quantum), 'notional_clipped': unbounded_units != units,
            'outside_synthetic_failure_budget': signal.prior_misses > budget,
            'keep_current_lots': keep,
        }
    return choose


def calendar_settlement(day):
    if day < '1995-06-07':
        return 5
    return 3 if day < '2017-09-05' else 2


def stock_order(target, mark, units, valuation, available, fee_rate):
    weights = {'SPY': min(target, valuation) / valuation}
    args = (weights, {'SPY': mark}, {'SPY': units}, valuation, available, fee_rate, BAND)
    suggestion = nominal_orders(*args)
    assert tuple(suggestion) == independent_orders(*args)
    return suggestion


def simulate(tape, choose, *, share_of_funding=None, fee_rate=FEE, unavailable_sessions=frozenset(), goal=GOAL, evaluate_real=True):
    """Результат открытой книги и отдельный условный выход на отсечке."""
    fifo = Fifo()
    cash = INITIAL
    credit = liabilities = ZERO
    reserve = cents(INITIAL * (1 - share_of_funding)) if share_of_funding is not None else ZERO
    sales, realized = defaultdict(lambda: ZERO), defaultdict(lambda: ZERO)
    rights, dividends, fills, orders, taxes, daily = {}, [], [], [], [], []
    pending = None
    misses = 0
    previous_signal_price = None
    base_cpi = tape.known_cpi[tape.signals[0]]
    base_actual = tape.actual_cpi[tape.signals[0][:7]] if evaluate_real else None
    signal_indices = {day: month for month, day in enumerate(tape.signals)}
    chronology = list(tape.market)
    final = chronology[-1]
    previous_nav, index, peak, drawdown = INITIAL, D(1), D(1), ZERO
    real_deposits = fees = ZERO

    for i, (day, quote) in enumerate(tape.market.items()):
        p = D(quote['close_usd'])
        assert p > 0
        cash += sales.pop(i, ZERO)
        if liabilities:
            paid = min(cash - reserve, liabilities)
            cash -= paid
            liabilities -= paid
        units = fifo.holdings().get('SPY', ZERO)
        event = tape.dividends.get(day)
        if event and units:
            gross = units * D(event['gross_dividend_per_share'])
            rights[day] = {'ex': day, 'payable': event['pay_date'], 'units': units,
                           'tax': gross * WITHHOLDING, 'net': gross * (1 - WITHHOLDING)}

        # Выходные выплаты доступны к новому закрытию, выплаты текущей даты идут после сделок
        def collect(include_today):
            for key in [key for key, right in rights.items() if right['payable'] < day
                        or (include_today and right['payable'] == day)]:
                right = rights.pop(key)
                dividends.append({**right, 'booked': day})
                yield right['net']

        cash += sum(collect(False), ZERO)
        if pending:
            assert pending['execution'] == day
            quantity, limit = pending['shares'], pending['limit_usd']
            fee = abs(quantity) * p * fee_rate
            if day in unavailable_sessions:
                status = 'scenario_no_execution'
            elif int(quote['provider_volume']) <= 0:
                status = 'no_positive_session_volume'
            elif (quantity > 0 and p > limit) or (quantity < 0 and p < limit):
                status = 'close_outside_limit'
            elif quantity > 0 and cash - reserve - liabilities < quantity * p + fee:
                status = 'insufficient_settled_cash'
            else:
                assert isinstance(quantity, D) and quantity == int(quantity)
                gain = fifo.fill('SPY', quantity, p, fee)
                realized[day[:4]] += gain
                fees += fee
                notional = -quantity * p - fee
                due_index = None
                if quantity > 0:
                    cash += notional
                else:
                    due_index = i + calendar_settlement(day)
                    sales[due_index] += notional
                fills.append({'date': day, 'shares': quantity, 'price': p, 'fee': fee, 'fifo_gain': gain,
                              'settlement_date': chronology[due_index] if due_index is not None and due_index < len(chronology) else None,
                              'settlement_sessions': calendar_settlement(day) if quantity < 0 else None})
                status = 'conditional_fill'
            pending.update(status=status, execution_close_usd=p)
            misses += int(status != 'conditional_fill')
            pending = None
        cash += sum(collect(True), ZERO)

        month = signal_indices.get(day)
        contribution = ZERO if month is None or month == 0 else cents(DEPOSIT * tape.known_cpi[day] / base_cpi)
        cash += contribution
        if share_of_funding is not None:
            reserve += contribution - cents(contribution * share_of_funding)
        if contribution and evaluate_real:
            real_deposits += contribution * base_actual / tape.actual_cpi[day[:7]]
        if month and day[5:7] == '12':
            gain = realized[day[:4]]
            levy = max(ZERO, gain) * CAPITAL_TAX
            liabilities += levy
            taxes.append({'date': day, 'fifo_realized_gain': gain, 'capital_gain_tax': levy})
        if liabilities:
            paid = min(cash - reserve, liabilities)
            cash -= paid
            liabilities -= paid
        assert cash >= reserve >= 0 and liabilities >= 0
        credit = sum(sales.values(), ZERO)
        units = fifo.holdings().get('SPY', ZERO)
        equity = units * p
        dividends_due = sum((right['net'] for right in rights.values()), ZERO)
        nav = cash + credit + equity + dividends_due - liabilities
        assert nav > 0
        index *= (nav - contribution) / previous_nav
        peak = max(peak, index)
        drawdown = max(drawdown, 1 - index / peak)

        if month is not None and day != final:
            assert datetime.fromisoformat(quote['known_close_at_utc']).date().isoformat() == day
            state = Signal(day, month, nav, equity, max(ZERO, cash - reserve - liabilities), p,
                           previous_signal_price, tape.known_cpi[day] / base_cpi, misses, index / peak)
            if share_of_funding is not None:
                target_value, decision = nav - reserve, {'funding_fraction': share_of_funding}
                allocation_nav = target_value
            else:
                target_value, decision = choose(state)
                allocation_nav = nav
            suggested = [] if decision.get('keep_current_lots') else stock_order(
                target_value, p, units, allocation_nav, state.settled, fee_rate)
            entry = {'signal': day, 'execution': chronology[i + 1], 'signal_price': p, 'deposited': contribution,
                     'available_before_order_usd': state.settled, 'nav_at_signal': nav, 'equity_at_signal': equity,
                     'target_notional_usd': target_value, 'prior_misses': misses, **decision}
            if suggested:
                ((_, qty, limit),) = suggested
                entry.update(shares=qty, limit_usd=limit, status='placed')
                pending = entry
            else:
                entry.update(shares=ZERO, status='no_executable_order')
            orders.append(entry)
            previous_signal_price = p
        daily.append({'date': day, 'deposit': contribution, 'nav_usd': nav, 'equity_usd': equity, 'shares': units,
                      'cash': cash, 'sales_receivable': credit, 'dividend_receivable': dividends_due,
                      'tax_payable': liabilities, 'unit_index': index})
        previous_nav = nav

    worth_real = nav * base_actual / tape.actual_cpi[final[:7]] if evaluate_real else None
    last_basis = fifo.open_basis()
    # Условная заявка на ликвидацию выставлена на предыдущем закрытии для отсечки
    prior_close = D(tape.market[chronology[-2]]['close_usd'])
    liquidation_limit = (prior_close * (1 - BAND)).quantize(D('.01'), rounding='ROUND_CEILING')
    liquidation = None
    if evaluate_real and (units == 0 or (final not in unavailable_sessions and p >= liquidation_limit
                                          and int(quote['provider_volume']) > 0)):
        sell_fee = units * p * fee_rate
        proceeds = units * p - sell_fee
        extra_gain = proceeds - last_basis
        reported = realized[final[:4]]
        added_tax = (max(ZERO, reported + extra_gain) - max(ZERO, reported)) * CAPITAL_TAX
        liquidation = {'limit_usd': liquidation_limit, 'shares': units, 'sale_credit': proceeds,
                       'fee': sell_fee, 'change_in_annual_tax': added_tax,
                       'real_net_nav_usd': (nav - sell_fee - added_tax) * base_actual / tape.actual_cpi[final[:7]]}
    assert pending is None and len(orders) == len(tape.signals) - 1 and len(daily) == len(tape.market)
    return {'terminal_usd': nav, 'terminal_real_usd': worth_real, 'real_deposits_usd': real_deposits,
            'real_net_profit_usd': worth_real - INITIAL - real_deposits if evaluate_real else None,
            'goal_met': worth_real >= goal if evaluate_real else None,
            'flow_neutral_drawdown': drawdown, 'flow_neutral_return': index - 1,
            'mean_equity_fraction': sum(row['equity_usd'] / row['nav_usd'] for row in daily[1:]) / (len(daily) - 1),
            'settled_cash_usd': cash, 'broker_fees_usd': fees, 'remaining_tax_payable': liabilities,
            'fifo_open_basis_usd': last_basis, 'nominal_contributions': sum(row['deposit'] for row in daily),
            'execution_failures': misses, 'hypothetical_exit': liquidation, 'orders': orders,
            'fills': fills, 'received_dividends': dividends, 'taxes': taxes, 'days': daily}

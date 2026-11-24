"""Verify that locked whole-share dividends add NAV, never cash or equity risk."""

from dataclasses import replace
from decimal import localcontext
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from tools.s09 import s04_economic_rights as economic
from tools.s09 import s04_economic_rights_checks as fixture
from tools.s09 import s04_locked_dividends as dividends
from tools.s09 import wide_2020_risk_gate as gate


D = gate.D


def main():
    original, tape, names = fixture.fixture()
    term = dividends.LockedDividend(fixture.REBALANCE, 'VNT', fixture.EXIT, D('.175'),
                                    'https://example.com/verified-fixture')
    try:
        dividends.LockedDividendTape(original, (term,))
    except ValueError as exc:
        assert 'Cannot prove whole locked shares' in str(exc)
    else:
        raise AssertionError('A fractional cash-in-lieu position was eligible for stock dividends')

    whole = replace(original, spin_offs={**original.spin_offs,
                                         (fixture.VNT_EVENT, 'FTV'): economic.SpinOff('VNT', 1, 1)},
                    split_fractions={})
    tape = (*tape[:3], {day: clock for day, clock in tape[3].items() if day <= fixture.SETTLEMENT}, *tape[4:])
    baseline = whole.prepare(tape)
    extension = dividends.LockedDividendTape(whole, (term,))
    published = SimpleNamespace(basis_failure=False, cash_failure=False, split_ratio=1,
                                event_type='dividends', cash_usd=.175, payable_on=pd.Timestamp(term.pay_date))
    dated = {**tape[1], term.ex_date: {**tape[1][term.ex_date], term.child: published}}
    updated = extension.prepare((tape[0], dated, *tape[2:]))
    assert term.child not in updated[1][term.ex_date]
    settings = {'initial_capital_usd': '10000', 'commission_bps_per_side': 3, 'limit_band': '.05',
                'first_session': str(fixture.ORIGIN), 'last_signal': str(fixture.REBALANCE),
                'last_session': str(fixture.SETTLEMENT)}
    config = {'block_sessions': 21, 'sessions_per_year': 252, 'evaluation_paths': 512,
              'max_name_fraction': .1, 'max_equity_fraction': .8}
    profile = {'var_confidence': .95, 'annual_loss_limit': .25, 'drawdown_limit': .25,
               'drawdown_breach_budget': .05, 'annual_volatility_limit': .20}
    context = (names, np.ones((253, 3)), np.zeros((232, 3)), np.zeros((3, 3)),
               {'equal': np.array([.03001, .03601, .03361])}, np.zeros((8, 252, 3)), 'fixture')
    engine = gate.replay.ENGINE.replay

    def trial(module, tape, mutation=None):
        with module.adapt():
            verifier = gate.replay.VERIFIER.reconcile
            with (patch.object(gate.replay.ENGINE, 'replay', lambda *a, **kw: engine(*a, **kw, mutation=mutation)),
                  patch.object(gate.replay.VERIFIER, 'reconcile', lambda *a, **kw: verifier(*a, **kw, mutation=mutation))):
                return gate.ledger_case('equal', tape, settings, lambda _: context, lambda _: 77, [1., 0.], config, profile)

    with localcontext() as money:
        money.prec = 40
        book, accounting, daily, decisions = trial(extension, updated)
        prior, prior_accounting, prior_daily, _ = trial(whole, baseline)
        altered, altered_accounting, altered_daily, _ = trial(extension, updated, (fixture.FIRST_FILL, 'FTV'))
    assert book[1] == prior[1] and book[2] == prior[2], 'An unpaid claim must not create an order or fill'
    assert D(accounting['traded_notional_usd']) == D(prior_accounting['traded_notional_usd'])
    for current, before in zip(daily, prior_daily, strict=True):
        day = current['date']
        if day < term.ex_date:
            assert current == before
        else:
            assert current['nav_usd'] - before['nav_usd'] == D('.525')
            assert current['locked_economic_units'][term.alias] == '3'
            assert current['settled_cash_usd'] == before['settled_cash_usd']
            assert current['dividend_receivables_usd'] == before['dividend_receivables_usd']
    assert decisions[fixture.REBALANCE][1]['status'] == 'no_supported_order_batch_reduce_only'
    assert decisions[fixture.REBALANCE][1]['before_trade_risk']['missing_held_history'] == ['VNT', 'VTRS']
    assert decisions[fixture.REBALANCE][1]['signal_positions'][term.alias] == '3'
    assert book[1][0] == altered[1][0] and daily[0] == altered_daily[0]
    assert not any(fill[:2] == (fixture.FIRST_FILL, 'FTV') for fill in altered[2])
    assert all(term.alias not in row.get('locked_economic_units', {}) for row in altered_daily)
    assert all(D(audit['maximum_nav_error_usd']) == 0 for audit in (accounting, prior_accounting, altered_accounting))
    print('PASS: whole-share claim only, fixed USD valuation, no broker cash, independent NAV and future shock')


if __name__ == '__main__':
    main()

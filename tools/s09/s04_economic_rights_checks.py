"""Exercise locked stock rights through the native S04 execution and live risk gate."""

from datetime import date
from decimal import localcontext
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np
import pandas as pd

from integration.corporate_events_i1 import Instrument
from tools.s09 import s04_economic_rights as rights_module
from tools.s09 import wide_2020_risk_gate as gate


D = gate.D
ORIGIN = gate.ORIGIN
FIRST_FILL = date(2020, 1, 2)
VNT_EVENT = date(2020, 10, 9)
VTRS_EVENT = date(2020, 11, 17)
REBALANCE = date(2020, 11, 18)
EXIT = date(2020, 11, 19)
SETTLEMENT = date(2020, 11, 23)
SPLIT = date(2020, 12, 11)
END = date(2020, 12, 31)


def fixture():
    dates = (ORIGIN, FIRST_FILL, VNT_EVENT, VTRS_EVENT, REBALANCE, EXIT, SETTLEMENT, SPLIT, END)
    names = ('FTV', 'PFE', 'ROL')
    prices = {}
    for day in dates:
        prices.update({(pd.Timestamp(day), 'FTV'): 80 if day >= VNT_EVENT else 100,
                       (pd.Timestamp(day), 'PFE'): 36 if day >= VTRS_EVENT else 40,
                       (pd.Timestamp(day), 'ROL'): 32 if day >= SPLIT else 48})
        if day >= VNT_EVENT:
            prices[pd.Timestamp(day), 'VNT'] = 50
        if day >= VTRS_EVENT:
            prices[pd.Timestamp(day), 'VTRS'] = 16
    marks = pd.Series(prices, name=rights_module.MARK).to_frame().sort_index()
    marks.index.names = ['date', 'security_id']
    marks['quote_status'] = 'observed'
    clocks = {day: pd.Timestamp(day, tz='UTC') + pd.Timedelta(hours=21) for day in dates}
    signals = {day: pd.DataFrame({'signal_date': pd.Timestamp(day), 'security_id': names,
                                  'signal_at_utc': clocks[day] + pd.Timedelta(hours=2),
                                  'next_scheduled_session': pd.Timestamp(when),
                                  'close_nominal_candidate_usd': [prices[pd.Timestamp(day), name] for name in names]})
               for day, when in ((ORIGIN, FIRST_FILL), (REBALANCE, EXIT))}
    event = {'basis_failure': False, 'cash_failure': False, 'event_evidence': 'fixture'}
    actions = {REBALANCE: {'PFE': SimpleNamespace(**event, security_id='PFE', split_ratio=1, cash_usd=.23, payable_on=pd.Timestamp(EXIT))},
               SPLIT: {'ROL': SimpleNamespace(**event, security_id='ROL', split_ratio=1.5, cash_usd=0)}}
    rights = rights_module.RightsTape(
        spin_offs={(VNT_EVENT, 'FTV'): rights_module.SpinOff('VNT', 2, 5),
                   (VTRS_EVENT, 'PFE'): rights_module.SpinOff('VTRS', 124079, 1000000)},
        valuation_only=frozenset({(EXIT, 'FTV')}), split_fractions={(SPLIT, 'ROL'): 'ROL-CIL'})
    volume = {(FIRST_FILL, key) for key in names} | {(EXIT, 'PFE'), (EXIT, 'FTV'), (EXIT, 'VNT')}
    inputs = rights.prepare((marks, actions, signals, clocks, {EXIT: SETTLEMENT}, {}, {(EXIT, 'ROL')}, volume,
                             [Instrument(key, key) for key in names], []))
    assert (EXIT, 'FTV') not in inputs[7] and (EXIT, 'VNT') not in inputs[7]
    return rights, inputs, names


def main():
    rights, inputs, names = fixture()
    settings = {'initial_capital_usd': '10000', 'commission_bps_per_side': 3, 'limit_band': '.05',
                'first_session': str(ORIGIN), 'last_signal': str(REBALANCE), 'last_session': str(END)}
    config = {'block_sessions': 21, 'sessions_per_year': 252, 'evaluation_paths': 512,
              'max_name_fraction': .1, 'max_equity_fraction': .8}
    profile = {'var_confidence': .95, 'annual_loss_limit': .25, 'drawdown_limit': .25,
               'drawdown_breach_budget': .05, 'annual_volatility_limit': .20}
    context = (names, np.ones((253, 3)), np.zeros((232, 3)), np.zeros((3, 3)),
               {'equal': np.array([.03001, .03601, .03361])}, np.zeros((8, 252, 3)), 'fixture')
    engine = gate.replay.ENGINE.replay

    def trial(mutation=None, market=inputs):
        with rights.adapt():
            verifier = gate.replay.VERIFIER.reconcile
            with (patch.object(gate.replay.ENGINE, 'replay', lambda *a, **kw: engine(*a, **kw, mutation=mutation)),
                  patch.object(gate.replay.VERIFIER, 'reconcile', lambda *a, **kw: verifier(*a, **kw, mutation=mutation))):
                return gate.ledger_case('equal', market, settings, lambda _: context, lambda _: 77, [1., 0.], config, profile)

    with localcontext() as money:
        money.prec = 40
        trace, audit, daily, decisions = trial()
        changed, altered_audit, altered_daily, _ = trial((FIRST_FILL, 'PFE'))
        missing_marks = inputs[0].drop((pd.Timestamp(VTRS_EVENT), 'VTRS'))
        stopped, _, _, _ = trial(market=(missing_marks, *inputs[1:]))
    rows = {row['date']: row for row in daily}
    assert stopped[0]['unknown']['day'] == str(VTRS_EVENT) and stopped[0]['unknown']['key'] == 'VTRS'
    assert rows[VNT_EVENT]['locked_economic_units'] == {'VNT': '1.2'}
    assert rows[VNT_EVENT]['nav_usd'] == rows[FIRST_FILL]['nav_usd']
    assert rows[VTRS_EVENT]['locked_economic_units'] == {'VNT': '1.2', 'VTRS': '1.116711'}
    assert rows[VTRS_EVENT]['settled_cash_usd'] == rows[FIRST_FILL]['settled_cash_usd']
    assert rows[REBALANCE]['dividend_receivables_usd'] == D('2.07')
    assert rows[EXIT]['settled_cash_usd'] - rows[REBALANCE]['settled_cash_usd'] == D('2.07')
    assert rows[EXIT]['unsettled_sales_usd'] == D('323.9028') and rows[SETTLEMENT]['unsettled_sales_usd'] == 0
    assert rows[SPLIT]['locked_economic_units']['ROL-CIL'] == '0.5'
    assert rows[SPLIT]['locked_whole_units']['VTRS'] == '1'
    assert rows[SPLIT]['locked_fractional_units']['VTRS'] == '0.116711'
    assert rows[SPLIT]['nav_usd'] == rows[SETTLEMENT]['nav_usd']
    assert decisions[REBALANCE][1]['status'] == 'no_supported_order_batch_reduce_only'
    assert decisions[REBALANCE][1]['after_trade']['independent_risk']['missing_held_history'] == ['VNT', 'VTRS']
    assert all(fill[1] not in rights.locked_ids for fill in trace[2])
    assert gate.D(audit['traded_notional_usd']) == 1320
    assert trace[0]['refusals'] == {'no_independent_positive_volume_on_session': 1, 'source_halt_at_close': 1}
    assert trace[1][0] == changed[1][0] and daily[0] == altered_daily[0]
    assert not any(fill[:2] == (FIRST_FILL, 'PFE') for fill in changed[2])
    assert all('VTRS' not in row.get('locked_economic_units', {}) for row in altered_daily)
    assert D(audit['maximum_nav_error_usd']) == D(altered_audit['maximum_nav_error_usd']) == 0
    print('PASS: native S04, locked entitlements and fractions, proceeds and fees, risk fallback, and causal shock')


if __name__ == '__main__':
    main()

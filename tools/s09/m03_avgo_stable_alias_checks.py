"""Verify the AVGO legal-label bridge against independent native S04 arithmetic."""

from datetime import date
from decimal import ROUND_FLOOR, localcontext
from unittest.mock import patch

import pandas as pd

from tools.s09 import m03_avgo_identity as avgo
from tools.s09 import wide_2020_risk_gate as gate


def main():
    D = avgo.D
    start = date(2018, 3, 29)
    first_fill = date(2018, 4, 2)
    end = avgo.DIVIDEND_PAY
    size = D(100)
    settings, tape = avgo.entry.stage_inputs()
    legal, evidence = avgo.rekey_tape(tape)
    legal_reference = avgo.scoped_native_probe(tape, legal, settings)
    marks, events, signals, clocks, *rest = tape
    clocks = {day: timestamp for day, timestamp in clocks.items() if start <= day <= end}
    marks = marks.loc[marks.index.get_level_values('security_id') == avgo.OLD].copy()
    marks.at[(pd.Timestamp(avgo.DIVIDEND_EX), avgo.OLD), 'cash_failure'] = False
    signals = {start: signals[start].loc[signals[start].security_id.eq(avgo.OLD)]}
    old_event = events[avgo.DIVIDEND_EX][avgo.OLD]
    fixed = avgo.cash_release(old_event._replace(security_id=avgo.NEW))._replace(security_id=avgo.OLD)
    events = {day: {key: event for key, event in events.get(day, {}).items() if key == avgo.OLD} for day in clocks}
    events[avgo.DIVIDEND_EX][avgo.OLD] = fixed
    stable = marks, events, signals, clocks, *rest
    plan = {**settings, 'first_session': str(start), 'last_signal': str(start), 'last_session': str(end),
            'commission_bps_per_side': '3'}


    def order(_state, signal, _nav, _cash, _policy, setting, _fee, *, round_limits):
        row, = signal.itertuples(index=False)
        assert round_limits and row.security_id == avgo.OLD
        limit = (D(str(row.close_nominal_candidate_usd)) * (1 + D(setting['limit_band']))).quantize(D('.01'), rounding=ROUND_FLOOR)
        return [(avgo.OLD, size, limit)]


    def verify(case, setting, signal, held, quotes, nav, cash, fund_ids, fee):
        assert not held
        return tuple(order(None, signal, nav, cash, None, setting, fee, round_limits=True))


    with localcontext() as context, patch.object(gate.replay.ENGINE, 'order_batch', order), \
            patch.object(gate.replay.VERIFIER, 'recalculate_orders', verify):
        context.prec = 40
        baseline = gate.replay.ENGINE.replay(plan, stable, start=start, policy='avgo_stable_alias', bps='3')
        account, daily = gate.replay.VERIFIER.reconcile({}, plan, stable, baseline, {})
        mutation = first_fill, avgo.OLD
        shocked = gate.replay.ENGINE.replay(plan, stable, start=start, policy='avgo_stable_alias', bps='3', mutation=mutation)
        shock_account, shock_daily = gate.replay.VERIFIER.reconcile({}, plan, stable, shocked, {}, mutation=mutation)

    assert len(daily) == legal_reference['exact_native_nav_checks'] == 65
    assert baseline[0]['unknown'] is None and account['maximum_nav_error_usd'] == '0'
    assert D(account['gross_distributions_usd']) == D('175')
    assert account['independent_fills'] == 1 and D(account['traded_notional_usd']) == D('22768')
    assert baseline[1] == shocked[1] and daily[0] == shock_daily[0] and not shocked[2]
    assert D(shock_account['gross_distributions_usd']) == 0
    assert D(shock_account['maximum_nav_error_usd']) == 0
    by_day = {str(row['date']): row for row in daily}
    for witness in legal_reference['dated_states']:
        row = by_day[witness['date']]
        assert row['settled_cash_usd'] == D(witness['cash_usd'])
        assert row['dividend_receivables_usd'] == D(witness['unpaid_dividend_usd'])
        assert row['nav_usd'] == D(witness['nav_usd'])
        assert witness['held_legal_id'] == avgo.legal_sid(row['date'], avgo.OLD)
    assert all(D(str(marks.at[(pd.Timestamp(day), avgo.OLD), avgo.MARK])) ==
               D(str(legal[0].at[(pd.Timestamp(day), avgo.legal_sid(day, avgo.OLD)), avgo.MARK]))
               for day in clocks if day >= first_fill)
    print('PASS AVGO internal stable-ID native + independent S04: 65 daily closes, one $22,768 purchase, no exchange turnover, $175 cash paid; matches legal TerminalLedger states and all marks, exact future-shock prefix')


if __name__ == "__main__":
    main()

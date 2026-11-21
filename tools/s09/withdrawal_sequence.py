"""Illustrate the pathwise effect of withdrawals on two existing net-return controls."""

from pathlib import Path

import numpy as np
import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/goal_based_portfolio'


def terminal_wealth(start, gross, withdrawals):
    wealth = start
    for growth, payment in zip(gross, withdrawals):
        wealth = wealth * growth - payment
        assert wealth >= 0
    after_payment = np.r_[np.cumprod(gross[:0:-1])[::-1], 1]
    np.testing.assert_allclose(wealth, start * gross.prod() - after_payment @ withdrawals, atol=1e-8)
    return float(wealth)


def main():
    protocol_path = OUT / 'protocol.json'
    rule = load_json(protocol_path)
    source = ROOT / rule['input']
    pilot = pd.read_csv(source, parse_dates=['date'])
    start = rule['initial_usd']
    target = rule['terminal_target_usd']
    payment = rule['monthly_withdrawal_usd']
    rows = []
    for method in rule['controls']:
        marks = pilot.loc[pilot.case.eq(method)].sort_values('date')
        values = marks.groupby(marks.date.dt.to_period('M')).nav_usd.last().to_numpy()
        assert len(values) == 13 and marks.date.max().year == rule['year']
        returns = values[1:] / values[:-1]
        for order in rule['orders']:
            gross = returns if order == 'chronological' else returns[::-1]
            plans = {'none': np.zeros(12), 'monthly': np.full(12, payment),
                     'single_first': np.r_[12 * payment, np.zeros(11)],
                     'single_last': np.r_[np.zeros(11), 12 * payment]}
            assert list(plans) == rule['withdrawal_schedules']
            for schedule, withdrawals in plans.items():
                terminal = terminal_wealth(start, gross, withdrawals)
                rows.append({'method': method, 'return_order': order, 'payment_schedule': schedule,
                             'withdrawals_usd': float(withdrawals.sum()), 'terminal_usd': terminal,
                             'terminal_shortfall_usd': max(target - terminal, 0)})
    example_gross = np.array([1.25, .8])
    reference = [terminal_wealth(100., gross, np.array([12., 12.]))
                 for gross in (example_gross, example_gross[::-1])]
    np.testing.assert_allclose(reference, [78.4, 73.])
    cases = pd.DataFrame(rows)
    for _, group in cases.loc[cases.payment_schedule.isin(['none', 'single_last'])].groupby(
            ['method', 'payment_schedule']):
        np.testing.assert_allclose(group.terminal_usd.iloc[0], group.terminal_usd.iloc[1], atol=1e-8)
    output = OUT / 'cases.csv'
    cases.to_csv(output, index=False, float_format='%.10f', lineterminator='\n')
    save_json(OUT / 'result.json', {'observed_months': 12, 'two_period_example': reference,
                                   'inputs': [file_info(source), file_info(protocol_path)],
                                   'code': file_info(Path(__file__)), 'output': file_info(output)})
    print(cases.to_string(index=False))


if __name__ == '__main__':
    main()

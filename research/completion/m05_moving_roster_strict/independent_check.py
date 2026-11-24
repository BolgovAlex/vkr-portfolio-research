"""Reconcile the frozen paired archives with Decimal and no engine imports."""

from decimal import Decimal, localcontext
from gzip import open as gzip_open
from hashlib import sha256
import json
from pathlib import Path


SOURCE = Path(__file__).resolve().parent
ROOT = SOURCE.parents[2]
COMPONENTS = (
    'settled_cash_usd',
    'unsettled_sales_usd',
    'dividend_receivables_usd',
    'marked_positions_usd',
)
BRANCHES = ('control', 'stress')


def main():
    with gzip_open(SOURCE / 'result.json.gz', 'rt', encoding='utf-8') as stream:
        result = json.load(stream)
    summary = json.loads((SOURCE / 'summary.json').read_text(encoding='utf-8'))
    for item in result['inputs']:
        assert sha256((ROOT / item['path']).read_bytes()).hexdigest() == item['sha256'], item['path']
    assert summary['methods'] == result['methods']
    assert result['nominal_closes_usd'] == {'control': '134.18', 'stress': '120.76'}
    loss_start = Decimal(result['initial_capital_usd'])
    shock = result['frozen_shock']
    assert shock['execution'] == '2020-09-01'
    for method, pair in result['methods'].items():
        traces = [result['traces'][branch][method] for branch in BRANCHES]
        for key in ('daily_common', 'orders_common', 'fills_common'):
            def before(rows):
                return [row for row in rows if (row['date'] if key == 'daily_common' else row[0]) < shock['execution']]
            assert before(traces[0][key]) == before(traces[1][key])
        observed_counts = []
        for branch, trace in zip(BRANCHES, traces, strict=True):
            digest = sha256(json.dumps(trace, separators=(',', ':')).encode()).hexdigest()
            assert digest == summary['trace_hashes'][branch][method]
            observed = pair[branch]
            daily = trace['daily_common']
            with localcontext() as money:
                money.prec = 40
                peak = Decimal(0)
                max_drawdown = Decimal(0)
                for day in daily:
                    nav = Decimal(day['nav_usd'])
                    assert sum(Decimal(day[field]) for field in COMPONENTS) == nav, (method, branch, day['date'])
                    assert Decimal(day['settled_cash_usd']) >= 0
                    peak = max(nav, peak)
                    max_drawdown = max(max_drawdown, 1 - nav / peak)
                assert abs(max_drawdown - Decimal(observed['maximum_drawdown'])) < Decimal('1e-37')
                assert all(Decimal(fill[4]) == abs(Decimal(fill[2])) * Decimal(fill[3]) * Decimal('.0003')
                           for fill in trace['fills_common'])
                final_nav = Decimal(daily[-1]['nav_usd'])
                if observed['complete']:
                    assert daily[-1]['date'] == result['target_last_mark']
                    assert len(daily) == result['opening_to_terminal_expected_marks']
                    assert Decimal(observed['terminal_loss_usd']) == loss_start - final_nav
                else:
                    assert observed['stop'] and observed['terminal_loss_usd'] is None
                    assert Decimal(observed['last_observed_nav_usd']) == final_nav
            observed_counts.append(len(daily))
        assert pair['common_marks'] == min(observed_counts)
        if all(pair[branch]['complete'] for branch in BRANCHES):
            assert Decimal(pair['terminal_loss_delta_usd']) == (
                Decimal(pair['stress']['terminal_loss_usd']) - Decimal(pair['control']['terminal_loss_usd']))
        if method == 'kelly' and all(pair[branch]['complete'] for branch in BRANCHES):
            normal, perturbed = (pair['shock_day'][branch] for branch in BRANCHES)
            assert normal['submitted_order'] == perturbed['submitted_order'] == ['-24.0', '122.59']
            assert normal['fill'][:2] == ['-24.0', '134.18'] and perturbed['fill'] is None
            assert Decimal(perturbed['closing_position']) == 24
            assert Decimal(perturbed['closing_nav_usd']) - Decimal(normal['closing_nav_usd']) == Decimal('-321.113904')
            apple = shock['security_id']
            assert traces[1]['decisions']['2020-09-30']['before_trade_risk']['missing_held_history'] == [apple]
            assert any(day == '2020-10-01' and key == apple and Decimal(units) == -24 and price == '116.79'
                       for day, key, units, price, _ in traces[1]['fills_common'])
        if method == 'markowitz' and all(pair[branch]['complete'] for branch in BRANCHES):
            assert traces[0] == traces[1]
        print(method, 'verified', observed_counts, 'first stops', *(pair[branch]['stop'] for branch in BRANCHES))


if __name__ == '__main__':
    main()

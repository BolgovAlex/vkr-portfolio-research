"""Recompute whole-year money and route tests from the H50 compacted traces."""

import argparse
from datetime import date
from decimal import Decimal as D, localcontext
import gzip
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
D0 = D(0)
USD = ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')
BOUNDARY = '2020-06-30'


def load(path):
    data = path.read_bytes()
    return json.loads(gzip.decompress(data) if path.suffix == '.gz' else data)


def check_book(arm, tape, locked, exits):
    global_rows = tape['daily_common']
    assert len(global_rows) == arm['full_common']['marks'] == 254
    assert all(left['date'] < right['date'] for left, right in zip(global_rows[:-1], global_rows[1:], strict=True))
    assert len(tape['orders_common']) == 12
    orders = {issue for _, packet in tape['orders_common'] for issue, _, _ in packet}
    assert not orders.intersection(locked)
    for day, issue, qty, price, fee in tape['fills_common']:
        assert issue not in locked and abs(D(qty) * D(price)) * D('.0003') == D(fee)
        assert (day, issue) not in exits or D(qty) < 0
    for row in global_rows:
        assert sum(D(row[k]) for k in USD) == D(row['nav_usd']) > D0
        assert D(row['settled_cash_usd']) >= D0
        if 'locked_economic_units' in row:
            assert all(issue in locked for issue in row['locked_economic_units'])
    projections = {'full_common': global_rows,
                   'first_half': [row for row in global_rows if row['date'] <= BOUNDARY],
                   'second_half_from_june_close': [row for row in global_rows if row['date'] >= BOUNDARY]}
    for name, rows in projections.items():
        nav = [D(row['nav_usd']) for row in rows]
        fills = [fill for fill in tape['fills_common'] if rows[0]['date'] <= fill[0] <= rows[-1]['date']]
        summary = arm[name]
        assert len(rows) == summary['marks'] and len(fills) == summary['fills']
        assert nav[0] == D(summary['first_nav_usd']) and nav[-1] == D(summary['terminal_nav_usd'])
        assert nav[-1] / nav[0] - 1 == D(summary['return'])
        assert sum(D(fill[-1]) for fill in fills) == D(summary['fees_usd'])
        assert sum(abs(D(fill[2])*D(fill[3])) for fill in fills) == D(summary['turnover_usd'])
        assert 1 - min(nav[i] / max(nav[:i+1]) for i in range(len(nav))) == D(summary['maximum_drawdown'])
        average = sum(D(row['marked_positions_usd']) / amount for row, amount in zip(rows, nav, strict=True)) / len(nav)
        assert average == D(summary['average_daily_marked_equity_share'])


def check_signal(risk):
    reserve = D(risk['submitted_buy_reservation_usd'])
    assert reserve <= D(risk['submitted_ratio']) * D(risk['original_buy_reservation_usd'])
    if risk['status'] == 'unsupported_history':
        assert not reserve and risk['missing_issues']
        return 'unsupported', False
    valid = set.intersection(*({frac for frac, stat in rows.items() if stat['passes']}
                               for rows in risk['design_grid_by_law'].values()))
    selected = max(valid, key=D) if valid else None
    assert risk['chosen_design_ratio'] == selected
    assert D(risk['submitted_ratio']) == D(selected or 0)
    checks = []
    for outcome in risk['validation_by_law'].values():
        assert all(row['passes'] == (row['es'] <= .10 and row['upper_var_95'] <= .10) for row in outcome.values())
        checks.append(outcome['chosen_dispatch']['passes'])
    previously = any(not value['same_state_original']['passes'] for value in risk['validation_by_law'].values())
    rescues = bool(selected and reserve > 0 and all(checks) and previously)
    assert rescues == risk['independent_validation_rescues_positive_reservation']
    return 'validated' if selected and all(checks) else 'other', rescues


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--result', type=Path, default=HERE/'result.json.gz')
    p.add_argument('--archive', type=Path, required=True)
    a = p.parse_args()
    output, archive = load(a.result), load(a.archive)
    archive = archive['pvh_cases']['2020-03-19']['methods']
    locked = set(output['mark_calendar']['locked_instrument_ids'])
    exits = {tuple(row) for row in output['mark_calendar']['documented_exit_keys']}
    assert date.fromisoformat(output['final_matched_date']) == date(2020,12,31)
    total, checked, validated, rescue = 0, 0, 0, 0
    with localcontext() as context:
        context.prec = 40
        for method, recorded in output['methods'].items():
            ledgers = recorded['ledgers_by_mode']
            assert all(archive[method][name] == ledgers['original'][name] for name in ledgers['original'])
            for arm, ledger in ledgers.items():
                check_book(recorded['arms'][arm], ledger, locked, exits)
                total += len(ledger['daily_common'])
            for risk in recorded['joint_signal_risk'].values():
                outcome, helped = check_signal(risk)
                checked += 1
                validated += outcome == 'validated'
                rescue += helped
        fixture = output['locked_pfe_fixture']
        assert fixture['locked_instrument_never_ordered_or_executed']
        assert D(fixture['parent_shares']) * D('.124079') == D(fixture['entitlement_units'])
        assert D(fixture['entitlement_units']) * D('16.34') == D(fixture['grant_value_usd'])
    assert (total, checked, validated, rescue) == (2540, 24, 19, 9)
    print(f'H50: {total} ledger rows, {checked} joint decisions, {validated} independently validated, {rescue} corrections')


if __name__ == '__main__':
    main()

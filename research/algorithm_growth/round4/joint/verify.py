"""Verify H48 account summaries, order reservations, and shared H44 control ledgers."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
import gzip
import json
from pathlib import Path

from run import HERE, MODE, sibling


def sum_money(by_day):
    return sum((D(by_day[key]) for key in
                ('settled_cash_usd', 'unsettled_sales_usd', 'dividend_receivables_usd', 'marked_positions_usd')), D(0))


def reservation(orders, fee):
    return sum((D(qty) * D(limit) * (1 + fee) for _, qty, limit in orders if D(qty) > 0), D(0))


def verify_account(ledger, stats, fee):
    peak, drawdown = D(0), D(0)
    for row in ledger['daily_common']:
        nav = D(row['nav_usd'])
        assert sum_money(row) == nav > 0
        assert D(row['settled_cash_usd']) >= 0
        peak = max(peak, nav)
        drawdown = max(drawdown, 1 - nav / peak)
    assert D(ledger['daily_common'][-1]['nav_usd']) == D(stats['terminal_nav_usd'])
    assert abs(drawdown - D(stats['maximum_drawdown'])) < D('1e-37')
    assert len(ledger['fills_common']) == stats['fills']
    fill_fees = D(0)
    for _, _, units, mark, charged in ledger['fills_common']:
        assert abs(D(units) * D(mark)) * fee == D(charged)
        fill_fees += D(charged)
    assert fill_fees == D(stats['fees_usd'])


def verify_signal(audit, fee):
    risk = audit['risk']
    original, placed = audit['original_packet'], audit['placed_packet']
    budget = reservation(original, fee)
    used = reservation(placed, fee)
    assert budget <= D(audit['settled_cash'])
    assert used == D(risk['submitted_buy_reservation_usd']) <= D(risk['submitted_ratio']) * budget
    assert [x for x in original if D(x[1]) < 0] == [x for x in placed if D(x[1]) < 0]
    allowed = dict((issue, (D(qty), limit)) for issue, qty, limit in original)
    assert all(D(qty) == D(qty).to_integral_value() and limit == allowed[issue][1] and
               (D(qty) < 0 or 0 <= D(qty) <= allowed[issue][0]) for issue, qty, limit in placed)
    if risk['status'] == 'unsupported_history':
        assert not any(D(row[1]) > 0 for row in placed)
        return False
    proposals = risk['design_grid_by_law']
    shared = set.intersection(*({ratio for ratio, outcome in grid.items() if outcome['passes']}
                               for grid in proposals.values()))
    expected = max(shared, key=D) if shared else None
    assert risk['chosen_design_ratio'] == expected
    assert risk['submitted_ratio'] == (expected or '0.00')
    validation = list(risk['validation_by_law'].values())
    for row in validation:
        for stats in row.values():
            assert stats['passes'] == (stats['es'] <= .10 and stats['upper_var_95'] <= .10)
    passed = all(check['chosen_dispatch']['passes'] for check in validation)
    base_fails = any(not check['same_state_original']['passes'] for check in validation)
    relief = expected is not None and used > 0 and passed and base_fails
    assert risk['independent_validation_rescues_positive_reservation'] == relief
    return relief


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--result', type=Path, default=HERE / 'result.json.gz')
    parser.add_argument('--h44-result', type=Path, default=sibling('replay', 'round4_replay') / 'historical_result.json.gz')
    args = parser.parse_args()
    def read_result(path):
        raw = path.read_bytes()
        return json.loads(gzip.decompress(raw) if path.suffix == '.gz' else raw)

    full = read_result(args.result)
    controls = read_result(args.h44_result)
    fee = D(full['settings']['commission_bps_per_side']) / 10000
    rescued, marks, proposals, feedback = 0, 0, 0, 0
    assert full['original_archive_exact_parity'] == controls['original_archive_exact_parity']
    with localcontext() as money:
        money.prec = 40
        for method, case in full['outcomes'].items():
            compare = controls['outcomes'][method]
            for mode, ledger in case['ledgers'].items():
                if mode != MODE:
                    assert ledger == compare['ledgers'][mode]
                assert len(ledger['daily_common']) == full['common_daily_marks']
                verify_account(ledger, case['modes'][mode], fee)
                marks += len(ledger['daily_common'])
            for day, audit in case['signal_packets'][MODE].items():
                rescued += verify_signal(audit, fee)
                proposals += 1
            assert case['first_divergence']['starting_account_equal']
            assert case['next_close_negative_control']['previous_packet_unchanged']
            assert case['next_close_negative_control']['original_fill_disappeared']
            feedback += sum(result['executions_differ'] for result in case['joint_feedback'])
    assert feedback == full['recomputed_proposals_with_different_actual_executions'] >= 2
    assert rescued == sum(len(case['joint_risk']['same_state_conditional_rescues']) for case in full['outcomes'].values())
    print(f'H48: {marks} accounting marks, {proposals} joint proposals, {feedback} changed later fills, {rescued} risk relief packets')


if __name__ == '__main__':
    main()

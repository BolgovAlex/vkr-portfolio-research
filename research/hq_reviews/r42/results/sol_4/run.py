"""Границы разности потерь на общей и независимых глубинах"""

import csv
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from cost import pair_bounds, usd
from source import BASE, MODELS, read_inputs, require


PAIRS = (('B', 'H'), ('B', 'M'), ('H', 'M'))
COST_FIELDS = ('security_id', 'trade_side', 'depth_shares', 'pair', 'left_loss_usd', 'right_loss_usd', 'delta_usd', 'both_within_cap')
BOUND_FIELDS = ('security_id', 'trade_side', 'pair', 'left_shares', 'right_shares', 'unit_loss_usd',
                'left_cap_usd', 'right_cap_usd', 'common_min_delta_usd', 'common_min_depth_shares',
                'common_max_delta_usd', 'common_max_depth_shares', 'common_width_usd',
                'independent_min_delta_usd', 'independent_min_left_depth_shares', 'independent_min_right_depth_shares',
                'independent_max_delta_usd', 'independent_max_left_depth_shares', 'independent_max_right_depth_shares',
                'independent_width_usd', 'width_reduction_usd', 'first_both_within_cap_depth_shares',
                'left_loss_at_first_cap_usd', 'right_loss_at_first_cap_usd')
CONTEXT = {
    'base_commit': BASE, 'signal': '2020-02-28', 'scope': 'CONDITIONAL', 'decision': 'R39_FIXED_28FEB',
    'delta_direction': 'LEFT_LOSS_MINUS_RIGHT_LOSS', 'cap_basis': 'FULL_BOOK_MARK_TURNOVER', 'loss_cap_bps': 10,
    'fee_bps_in_losses': 3, 'actual_depth': 'UNKNOWN', 'actual_execution': 'UNKNOWN',
    'actual_first_price': 'UNKNOWN', 'slippage': 'UNKNOWN', 'cash_credit': 'UNKNOWN', 'spendable_cash': 'UNKNOWN',
    'FE': 'STOP', 'submission': 'STOP', 'trading': 'STOP', 'transition_2020_03_02': 'STOP',
    'authorization': '72_NOT_GRANTED', 'r34_prior_price_exposure': 'PRESENT', 'third_decision_budget': 'EXHAUSTED',
    'new_optimization': 'NOT_RUN', 'new_trades': 'NOT_RUN', 'march_account': 'NOT_RUN', 'annual_path': 'NOT_RUN',
}


def compare_pair(grid, left_index, right_index, left_cap, right_cap, key):
    """Получить границы по переломам и сверить их с закрепленными потерями"""
    ql, qr = grid.shares[left_index], grid.shares[right_index]
    result = pair_bounds(ql, qr, grid.unit, left_cap, right_cap)
    observed = [(d, level[left_index], level[right_index]) for d, level in enumerate(grid.losses)]
    deltas = [left - right for _, left, right in observed]
    require((result.common_min.delta, result.common_max.delta) == (min(deltas), max(deltas)), 'grid extrema differ', key)
    require(ql != qr or all(delta == 0 for delta in deltas), 'equal quantities give different losses', key)

    def delta_at(left_depth, right_depth):
        return grid.losses[left_depth][left_index] - grid.losses[right_depth][right_index]

    for extreme in (result.common_min, result.common_max, result.independent_min, result.independent_max):
        require(delta_at(extreme.left_depth, extreme.right_depth) == extreme.delta, 'extreme witness differs', key)
    require((result.independent_min.delta, result.independent_max.delta) == (-observed[0][2], observed[0][1]),
            'independent extrema differ from single-book endpoints', key)
    cap_flags = [left <= left_cap and right <= right_cap for _, left, right in observed]
    first_both = result.first_both_depth
    require(next((d for d, passed in enumerate(cap_flags) if passed), None) == first_both, 'first common cap depth differs', key)
    common_width = result.common_max.delta - result.common_min.delta
    independent_width = result.independent_max.delta - result.independent_min.delta
    require(result.independent_min.delta <= result.common_min.delta <= result.common_max.delta <= result.independent_max.delta and
            independent_width - common_width == 2 * min(ql, qr) * grid.unit, 'interval inclusion or width differs', key)
    _, left_at_cap, right_at_cap = observed[first_both]
    row = {**key, 'left_shares': ql, 'right_shares': qr, 'unit_loss_usd': usd(grid.unit),
           'left_cap_usd': usd(left_cap), 'right_cap_usd': usd(right_cap),
           'common_min_delta_usd': usd(result.common_min.delta), 'common_min_depth_shares': result.common_min.left_depth,
           'common_max_delta_usd': usd(result.common_max.delta), 'common_max_depth_shares': result.common_max.left_depth,
           'common_width_usd': usd(common_width), 'independent_min_delta_usd': usd(result.independent_min.delta),
           'independent_min_left_depth_shares': result.independent_min.left_depth,
           'independent_min_right_depth_shares': result.independent_min.right_depth,
           'independent_max_delta_usd': usd(result.independent_max.delta),
           'independent_max_left_depth_shares': result.independent_max.left_depth,
           'independent_max_right_depth_shares': result.independent_max.right_depth,
           'independent_width_usd': usd(independent_width), 'width_reduction_usd': usd(independent_width - common_width),
           'first_both_within_cap_depth_shares': first_both, 'left_loss_at_first_cap_usd': usd(left_at_cap),
           'right_loss_at_first_cap_usd': usd(right_at_cap)}
    costs = [{**key, 'depth_shares': d, 'left_loss_usd': usd(left), 'right_loss_usd': usd(right),
              'delta_usd': usd(deltas[d]), 'both_within_cap': 'YES' if cap_flags[d] else 'NO'}
             for d, left, right in observed]
    counts = {'groups': 1, 'strictly_narrower': int(independent_width > common_width), 'equal_quantity': int(ql == qr),
              'both_within_cap_rows': sum(cap_flags), 'depth_rows': len(observed),
              'independent_both_strict_signs': int(result.independent_min.delta < 0 < result.independent_max.delta),
              'common_both_strict_signs': int(result.common_min.delta < 0 < result.common_max.delta)}
    return row, costs, counts


def evaluate(grids, caps):
    bounds, costs = [], []
    stats = {'-'.join(pair): {} for pair in PAIRS}
    for (sid, side), grid in sorted(grids.items()):
        for left, right in PAIRS:
            pair = left + '-' + right
            key = {'security_id': sid, 'trade_side': side, 'pair': pair}
            bound, pair_costs, counts = compare_pair(grid, MODELS.index(left), MODELS.index(right), caps[left], caps[right], key)
            bounds.append(bound)
            costs.extend(pair_costs)
            for field, value in counts.items():
                stats[pair][field] = stats[pair].get(field, 0) + value
    costs.sort(key=lambda r: (r['security_id'], r['trade_side'], r['depth_shares'], r['pair']))
    return costs, bounds, stats


def write_csv(path, rows, columns):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=columns, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)


def write_status(output, values):
    (output / 'status.json').write_text(json.dumps({**CONTEXT, **values}, ensure_ascii=False,
                                                  indent=2, sort_keys=True) + '\n', encoding='utf-8')


def main(root, output):
    output = Path(output)
    output.mkdir()
    try:
        grids, caps, hashes = read_inputs(root)
        costs, bounds, stats = evaluate(grids, caps)
        require(len(costs) == 5043 and len(bounds) == 57, 'incomplete pair output coverage')
    except ValueError as error:
        write_status(output, {'status': 'STOP', 'reason': str(error), 'key': getattr(error, 'key', {})})
        return 2
    write_csv(output / 'costs.csv', costs, COST_FIELDS)
    write_csv(output / 'bounds.csv', bounds, BOUND_FIELDS)
    write_csv(output / 'input_hashes.csv', [{'path': path, 'sha256': value} for path, value in sorted(hashes.items())],
              ('path', 'sha256'))
    write_status(output, {'status': 'OK', 'issue_groups': len(grids), 'input_depth_rows': sum(len(g.losses) for g in grids.values()),
                          'cost_rows': len(costs), 'bound_rows': len(bounds), 'pair_counts': stats})
    return 0


if __name__ == '__main__':
    if len(sys.argv) != 3:
        raise SystemExit('usage: run.py REPOSITORY_ROOT NEW_OUTPUT_DIRECTORY')
    raise SystemExit(main(Path(sys.argv[1]), Path(sys.argv[2])))

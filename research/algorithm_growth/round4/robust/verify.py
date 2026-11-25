"""Independently reproduce terminal losses, selection, and H45 robustness summaries."""

from argparse import ArgumentParser
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd
from threadpoolctl import threadpool_limits

from run import H32, HERE, PRIOR, WORK, load


def compound(history, width, seed, expected_hash):
    unscaled = history[width:] / history[:-width]
    center = np.average(unscaled, axis=0)
    unscaled *= (1 + np.average(center) / center) / 2
    indices = np.random.default_rng(seed).integers(len(unscaled), size=(2048, 252 // width))
    assert sha256(indices.astype('<i8', copy=False).tobytes()).hexdigest() == expected_hash
    gross = np.vstack([np.prod(unscaled[batch], axis=1) for batch in np.array_split(indices, 16)])
    return gross - 1


def outcomes(history, laws, receipts):
    for law in laws:
        name = law['id']
        seed = receipts[name]['seed']
        paths = compound(history, law['block_sessions'], seed, receipts[name]['indices_sha256'])
        down = paths < 0.
        paths[down] = np.maximum(paths[down] * law['negative_terminal_amplification'], -1.)
        yield name, paths


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, default=WORK / 'archive_root')
    parser.add_argument('--inputs', type=Path, default=WORK / 'hyp_risk/inputs')
    parser.add_argument('--h43', type=Path, default=PRIOR.parent)
    parser.add_argument('--h32', type=Path, default=H32)
    args = parser.parse_args()
    report = json.loads((HERE / 'result.json').read_text())
    h43 = json.loads((args.h43 / 'result.json').read_text())
    ref = load(args.h32, 'h45_verify_source')
    math = load(args.h43 / 'verify.py', 'h43_independent_formula')
    laws = report['laws']
    matched = [row for row in report['packets'] if row['status'] == 'scored']
    freeze = [{name: row[name] for name in ('signal', 'method', 'h43_frozen', 'design')} for row in matched]
    assert sha256(json.dumps(freeze, sort_keys=True, allow_nan=False).encode()).hexdigest() == report['design_freeze_sha256']
    h43_originals = {(row['signal'], row['method']): row for row in h43['packets']}
    alternative = {law['id'] for law in laws} - {'centered_21'}

    with threadpool_limits(limits=1):
        archive, books, decisions, roster, calendar, source = ref.read_data(args.root, args.inputs)
        columns = source.pivot(index='date', columns='ticker', values='adj_close')
        suppliers = source.pivot(index='date', columns='ticker', values='source')
        count = [0, 0]
        for date in decisions:
            day = pd.Timestamp(date)
            times = calendar[calendar <= day][-253:]
            for_date = roster.loc[(roster.signal_date == day) & (roster.first_session <= times[0])]
            admitted = [r for r in for_date.sort_values('security_id').itertuples()
                        if columns.loc[times, r.provider_ticker].notna().all()
                        and suppliers.loc[times, r.provider_ticker].nunique() == 1]
            assert len(admitted) == archive['roster_by_signal'][date]
            history = columns.loc[times, [r.provider_ticker for r in admitted]].to_numpy()
            positions = {r.security_id: i for i, r in enumerate(admitted)}
            prices = {r.security_id: r.close_nominal_candidate_usd for r in admitted}
            cases = [row for row in matched if row['signal'] == date]
            for law, returns in outcomes(history, laws, report['design_seeds_by_signal'][date]):
                for row in cases:
                    previous = h43_originals[date, row['method']]
                    assert row['h43_frozen']['ratio'] == previous['design']['selected_ratio']
                    assert row['h43_frozen']['was_positive_rescue'] == previous['validation']['positive_presized_validation_rescue']
                    sizes = previous['design']['grid']
                    accepted = []
                    for ratio, result in row['design']['by_law'][law].items():
                        got = math.case(returns, books[row['method']], date, positions, prices, sizes[ratio])
                        math.exact_stats(result, got)
                        if got['passes']:
                            accepted.append(Decimal(ratio))
                        count[0] += 1
                    choice = row['design']['selected_by_law'][law]
                    assert (Decimal(choice) if choice is not None else None) == (max(accepted) if accepted else None)

            for law, returns in outcomes(history, laws, report['validation_seeds_by_signal'][date]):
                for row in cases:
                    previous = h43_originals[date, row['method']]
                    sizes = previous['design']['grid']
                    case = row['validation'][law]
                    book = books[row['method']]
                    math.exact_stats(case['held_only'], math.case(returns, book, date, positions, prices, None))
                    for name, branch in case['arms'].items():
                        if branch is None:
                            continue
                        dispatch = sizes[branch['ratio']]
                        got = math.case(returns, book, date, positions, prices, dispatch)
                        math.exact_stats(branch['stats'], got)
                        assert branch['positive_buys'] == (dispatch['buy_shares'] > 0)
                        full = case['arms']['original']['stats']['passes']
                        assert branch['positive_rescue'] == (got['passes'] and branch['positive_buys'] and not full)
                        count[1] += 1

    for row in matched:
        sets = [{Decimal(key) for key, stat in group.items() if stat['passes']}
                for group in row['design']['by_law'].values()]
        common = set.intersection(*sets)
        joint = row['design']['joint_choice']
        assert (Decimal(joint) if joint is not None else None) == (max(common) if common else None)

    for name, law_result in report['summary']['by_law'].items():
        for arm, n in law_result['pass'].items():
            results = [row['validation'][name]['arms'][arm] for row in matched]
            assert n == sum(item['stats']['passes'] for item in results if item)
            assert law_result['positive_rescues'][arm] == sum(item['positive_rescue'] for item in results if item)
            assert law_result['certified_positive_buys'][arm] == sum(
                item['stats']['passes'] and item['positive_buys'] for item in results if item)
    original_six = [row for row in matched if row['h43_frozen']['was_positive_rescue']]
    assert len(original_six) == 6
    for key, fact in [('passing', lambda a: a['stats']['passes']), ('rescuing', lambda a: a['positive_rescue'])]:
        events = [all(fact(row['validation'][law]['arms']['frozen_h43']) for law in alternative)
                  for row in original_six]
        assert report['summary'][f'h43_positive_rescues_{key}_all_alternatives'] == sum(events)
    assert count[0] == 460
    print(f'H45 independent loss verification: {count[0]} design-grid certificates and {count[1]} validation arms')


if __name__ == '__main__':
    main()

"""Measure independent closing-price agreement for the S04 reference paths."""

import argparse

import pandas as pd

from tools.data_foundation.s04_close_paths import KEY, OUT, PROVIDER
from tools.stage_close.s03 import file_info, save_json


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode', choices=['all', 'pilot'], default='all')
    args = parser.parse_args()
    cta_path = OUT.parent / 'sources' / f'cta_summary_{args.mode}_rows.csv.gz'
    candidate_path = OUT / 'scheduled_close_candidates.parquet'
    cols = [*KEY, *PROVIDER, 'next_scheduled_session', 'cta_consolidated_close_usd',
            'cta_primary_listing_market', 'cta_consolidated_time', 'cta_consolidated_source_line']
    source = pd.read_csv(cta_path, usecols=cols, parse_dates=['signal_date', 'next_scheduled_session'])
    candidate = pd.read_parquet(candidate_path)
    assert source.signal_date.max() <= pd.Timestamp('2021-12-31')
    assert source.next_scheduled_session.max() <= pd.Timestamp('2021-12-31')
    assert not source.duplicated(KEY).any()
    matched = candidate.merge(source.rename(columns={'next_scheduled_session': 'date'}),
                              on=[*KEY, *PROVIDER, 'date'], how='left', validate='one_to_one', indicator=True)
    referenced = matched._merge.eq('both')
    assert referenced.sum() == len(source), 'CTA inputs must refer to the same keyed security and session'
    present = matched.cta_consolidated_close_usd.notna()
    assert matched.loc[present, 'cta_consolidated_source_line'].notna().all()
    matched['close_abs_difference_usd'] = (matched.cta_consolidated_close_usd
                                           - matched.nominal_close_candidate_usd).abs().round(6)
    eligible = matched.event_candidate
    comparable = eligible & present
    matched['covered_by_source_session'] = referenced
    matched['cta_price_found'] = present
    matched['compared_price'] = comparable
    matched['confirmed_to_cent'] = comparable & matched.close_abs_difference_usd.le(.01)
    matched['source_conflict'] = comparable & ~matched.confirmed_to_cent
    columns = ['covered_by_source_session', 'cta_price_found', 'event_candidate',
               'compared_price', 'confirmed_to_cent', 'source_conflict']
    by_month = matched.groupby('signal_date')[columns].sum()
    by_month.to_csv(OUT / f'cta_{args.mode}_coverage.csv')
    conflicts = matched.loc[matched.source_conflict, [*KEY, *PROVIDER, 'date', 'nominal_close_candidate_usd',
                             'cta_consolidated_close_usd', 'close_abs_difference_usd',
                             'cta_consolidated_time', 'cta_consolidated_source_line']]
    conflicts.to_csv(OUT / f'cta_{args.mode}_conflicts.csv', index=False)
    facts = {name: int(matched[name].sum()) for name in columns}
    facts.update(source_sessions=int(matched.loc[referenced, 'date'].nunique()),
                 conflicts_above_one_dollar=int(conflicts.close_abs_difference_usd.gt(1).sum()),
                 strict_execution_admissions_created=0,
                 inputs=[file_info(path) for path in (cta_path, candidate_path)])
    save_json(OUT / f'cta_{args.mode}_verification.json', facts)
    print({key: value for key, value in facts.items() if key != 'inputs'})


if __name__ == '__main__':
    main()

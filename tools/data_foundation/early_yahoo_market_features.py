"""Extend the early S03 analytical panel with newly verified Yahoo S02 windows."""

from argparse import ArgumentParser
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation.early_verified_market_features import (
    CRSP, DEST, FIELDS, OUT, PATH_TOL, ROOT, S02, WINDOW, CLOSE_REL_TOL,
    aligned_yahoo, assemble_features, compare_coverage, read_json, sha, verified_path,
)
from tools.data_foundation.market_features import BLOCKS, EXITS, FLAGS


RELEASE = S02 / 'yahoo_historical_symbols'
OUTPUT = OUT / 'yahoo_historical'
PREVIOUS = DEST / 'features.parquet'
S02_REPORT = RELEASE / 'result.json'
S02_ADDITIONS = RELEASE / 'added_issues.csv'
S02_RECEIPTS = RELEASE / 'quotes.json'
PREFIXES = ['1991-06-28', '1992-10-30', '1994-08-31']


def verified_windows():
    report = read_json(S02_REPORT)
    verified_path(S02_ADDITIONS, report['details_csv_sha256'])
    verified_path(S02_RECEIPTS, report['quotes_sha256'])
    keys = pd.read_csv(S02_ADDITIONS, parse_dates=['date', 'first_session']).assign(source='yahoo')
    receipts = read_json(S02_RECEIPTS)['quotes']
    if (len(keys) != report['confirmed_new_pairs'] or keys.duplicated(['date', 'ticker']).any()
            or keys.duplicated(['date', 'permno']).any()):
        raise ValueError('Unexpected keys in S02 Yahoo release')
    for (symbol, permno), _ in keys.groupby(['source_symbol', 'permno']):
        if receipts[symbol]['status'] != 'daily_equity' or receipts[symbol]['permno'] != permno:
            raise ValueError(f'Yahoo issue mismatch: {symbol} {permno}')
    return keys, receipts


def build(folder, crsp):
    keys, receipts = verified_windows()

    def load_history(source, symbol, dates):
        if source != 'yahoo':
            raise ValueError(f'Unexpected provider: {source}')
        path = verified_path(folder / f'{symbol}.json', receipts[symbol]['sha256'])
        return aligned_yahoo(path, dates)

    return assemble_features(keys, crsp, load_history, PREFIXES)


def run(folder, crsp, output, check, merged_output):
    features, prefixes = build(folder, crsp)
    merged, coverage, gains, previous = compare_coverage(features, [PREVIOUS])
    report = {
        'scope': 'retrospective early S03 Yahoo supplement',
        'rows': len(features),
        'signal_dates': features.signal_date.nunique(),
        'distinct_dated_issues': features.permno.nunique(),
        'nominal_sessions': WINDOW,
        'nominal_relative_tolerance': CLOSE_REL_TOL,
        'adjusted_crsp_relative_tolerance': PATH_TOL,
        'windows_with_blocked_sessions': int(features.blocked_sessions_253.gt(0).sum()),
        'rows_with_64_adjusted_path': int(features.adjusted_close_64_agrees.sum()),
        'rows_with_253_adjusted_path': int(features.adjusted_close_253_agrees.sum()),
        'nonnull_fields_in_addition': features[FIELDS].notna().sum().to_dict(),
        'net_nonnull_gains_over_verified_early': gains,
        'exact_prefix_rows': prefixes,
        'coverage_denominator': {'months': len(coverage), 'member_rows': int(coverage.member_rows.sum())},
        'input_sha256': {
            **{path.relative_to(ROOT).as_posix(): sha(path)
               for path in (S02_REPORT, S02_ADDITIONS, S02_RECEIPTS, *previous, BLOCKS, EXITS, FLAGS)},
            CRSP: sha(crsp),
        },
    }
    files = {
        'report.json': json.dumps(report, indent=2, ensure_ascii=False) + '\n',
        'monthly_coverage.csv': coverage.to_csv(date_format='%Y-%m-%d'),
    }
    feature_path = output / 'features.parquet'
    if check:
        pd.testing.assert_frame_equal(pd.read_parquet(feature_path), features, check_exact=True)
        for name, content in files.items():
            assert (output / name).read_text() == content, name
    else:
        output.mkdir(parents=True, exist_ok=True)
        features.to_parquet(feature_path, index=False)
        for name, content in files.items():
            (output / name).write_text(content)
    if merged_output:
        merged.to_parquet(merged_output, index=False)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--quotes', type=Path, required=True)
    parser.add_argument('--crsp', type=Path, required=True)
    parser.add_argument('--output', type=Path, default=OUTPUT)
    parser.add_argument('--merged-output', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    run(args.quotes, args.crsp, args.output, args.check, args.merged_output)


if __name__ == '__main__':
    main()

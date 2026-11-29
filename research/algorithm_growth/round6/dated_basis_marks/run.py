"""Verify valuation-only closes on the share scale in effect on each date."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from math import isfinite, prod
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.cta_hold_marks import run as cta
from research.algorithm_growth.round6.dated_basis_marks import archive
from research.algorithm_growth.round6.two_archive_marks import run as two_archives
from research.algorithm_growth.round6.valuation_only import run as prior
from tools.s09.m03_quote_bridge import cents
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
MARKS = HERE / 'valuation_marks.csv'
REJECTED = HERE / 'unresolved.csv'
SPLITS = HERE / 'later_splits.csv'
BLOCKS = HERE / 'identity_blocks.csv'
ANCHORS = HERE / 'anchors.csv'
ADMISSIONS = ROOT / coverage.S02 / 'admissions.parquet'
NASDAQ_AS_OF = '2024-03-03'
YAHOO_AS_OF = '2026-11-17'
FIELDS = (*two_archives.FIELDS, 'nasdaq_price_scale')
REJECT_FIELDS = (*two_archives.REJECT_FIELDS, 'successor_id')


def check_s02_identity(identity):
    admissions = pd.read_parquet(ADMISSIONS, columns=['ticker', 'security_id', 'signal_date'])
    admissions = admissions.loc[admissions.signal_date.le('2021-12-31')]
    counts = {}
    for ticker, entry in identity.items():
        dated = admissions.loc[admissions.ticker.eq(ticker)]
        later = dated.loc[dated.signal_date.ge(entry['nominal_from'])]
        assert dated.security_id.eq(entry['security_id']).any(), ticker
        assert later.security_id.eq(entry['security_id']).all(), ticker
        counts[ticker] = len(later)
    return counts


def splits():
    after = defaultdict(list)
    seen = set()
    for row in archive.read_csv(SPLITS):
        ticker, day = row['ticker'], row['first_session']
        key = (ticker, day)
        assert key not in seen and Decimal(row['shares_after_per_before']) > 0
        seen.add(key)
        after[ticker].append((day, Decimal(row['shares_after_per_before'])))
    return after


def price_scale(events, ticker, day, as_of):
    return prod((scale for ex, scale in events.get(ticker, ()) if day < ex <= as_of), start=Decimal(1))


def yahoo_prices(identity, events):
    columns = ('date', 'security_id', 'source_symbol', 'source_kind', 'close_provider', 'volume',
               'source_split_normalization_factor', 'ohlc_quality_valid')
    panel = pd.read_parquet(two_archives.YAHOO, columns=columns, filters=[
        ('source_symbol', 'in', list(identity)), ('source_kind', '=', 'yahoo_1d'),
    ])
    panel['date'] = pd.to_datetime(panel.date).dt.strftime('%Y-%m-%d')
    assert not panel.duplicated(['date', 'source_symbol']).any()
    valid = panel.ohlc_quality_valid.eq(True) & panel.volume.gt(0)
    result = {}
    for row in panel.loc[valid].itertuples(index=False):
        ticker = row.source_symbol
        expected = identity[ticker]
        assert row.security_id == expected['panel_id']
        if row.date < expected['nominal_from'] or not isfinite(row.volume):
            continue
        if not isfinite(row.close_provider) or row.close_provider <= 0:
            continue
        scale = price_scale(events, ticker, row.date, YAHOO_AS_OF)
        if isfinite(row.source_split_normalization_factor):
            archived = Decimal(str(row.source_split_normalization_factor))
            if abs(archived - scale) <= Decimal('0.000001'):
                result[ticker, row.date] = (cents(Decimal(str(row.close_provider)) * scale), scale)
    return result


def nasdaq_prices(events):
    result = {}
    for packet in archive.documents():
        ticker = packet['historical_ticker']
        for line, day, raw_close, raw_volume in packet['close_and_volume']:
            try:
                close, volume = Decimal(raw_close), Decimal(raw_volume)
            except InvalidOperation:
                continue
            if close.is_finite() and volume.is_finite() and close > 0 and volume > 0:
                scale = price_scale(events, ticker, day, NASDAQ_AS_OF)
                key = (ticker, day)
                assert key not in result
                result[key] = (cents(close * scale), line, packet['sha256'], scale)
    return result


def check_anchors(identity, yahoo, nasdaq):
    checked = Counter()
    rows = archive.read_csv(ANCHORS)
    assert {row['ticker'] for row in rows} == set(identity)
    for row in rows:
        key = (row['ticker'], row['date'])
        assert yahoo[key][0] == nasdaq[key][0] == Decimal(row['nominal_close_usd']), key
        checked[row['evidence_kind']] += 1
    return dict(sorted(checked.items()))


def select(missing, identity, yahoo, nasdaq):
    by_issue = {row['security_id']: row for row in identity.values()}
    blocked = {row['security_id']: row for row in archive.read_csv(BLOCKS)}
    accepted, rejected = [], []
    for day, issue in sorted(missing):
        if issue in blocked:
            prior_issue = blocked[issue]
            assert day >= prior_issue['first_successor_session']
            rejected.append({'date': day, 'security_id': issue, 'ticker': prior_issue['ticker'],
                             'reason': 'inactive_predecessor', 'successor_id': prior_issue['successor_id']})
            continue
        if issue not in by_issue:
            continue
        info = by_issue[issue]
        ticker = info['ticker']
        key = (ticker, day)
        y, n = yahoo.get(key), nasdaq.get(key)
        item = {'date': day, 'security_id': issue, 'ticker': ticker}
        if day < info['nominal_from']:
            reason = 'before_nominal_basis'
        elif n is None or y is None:
            reason = 'missing_valid_archive_quote'
        elif n[0] != y[0]:
            reason = 'different_archive_closes'
        else:
            accepted.append({**item, 'nominal_close_usd': str(y[0]), 'scope': 'valuation_only',
                             'execution_allowed': False, 'nasdaq_source_line': n[1],
                             'nasdaq_source_sha256': n[2], 'yahoo_panel_id': info['panel_id'],
                             'yahoo_price_scale': str(y[1]), 'nasdaq_price_scale': str(n[3])})
            continue
        rejected.append({**item, 'reason': reason, 'nasdaq_close_usd': None if n is None else str(n[0]),
                         'yahoo_close_usd': None if y is None else str(y[0])})
    return accepted, rejected


def audit(write_marks):
    identity = archive.scope()
    identity_counts = check_s02_identity(identity)
    events = splits()
    yahoo, nasdaq = yahoo_prices(identity, events), nasdaq_prices(events)
    anchors = check_anchors(identity, yahoo, nasdaq)
    before_paths = (prior.M03, prior.COURT, prior.wiki_source.EARLY, cta.MARKS, two_archives.MARKS)
    cash_paths = (prior.fortive.TERMS, prior.issuer.TERMS)
    previous_result = two_archives.HERE / 'result.json'
    reference = json.loads(previous_result.read_text())
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    before = coverage.run(ROOT, protocol, additional_terms=cash_paths, valuation_paths=before_paths,
                         include_missing_hold_marks=True)
    assert len(before['windows']) == reference['windows']
    base = before['counts_by_layers'][prior.LAYER]
    for key, expected in reference['unique_missing_marks'].items():
        assert base['unique_missing_keys'][key] == expected['after']
    for key, expected in reference['window_gates'].items():
        assert base[key] == expected['after']
    assert coverage.digest(two_archives.MARKS) == reference['source_sha256'][two_archives.MARKS.name]

    accepted, rejected = select(before['missing_hold_marks'], identity, yahoo, nasdaq)
    two_archives.save_or_check(MARKS, accepted, FIELDS, write_marks)
    two_archives.save_or_check(REJECTED, rejected, REJECT_FIELDS, write_marks)
    after = coverage.run(ROOT, protocol, additional_terms=cash_paths, valuation_paths=(*before_paths, MARKS),
                         include_missing_hold_marks=True)
    accepted_keys = {(row['date'], row['security_id']) for row in accepted}
    assert len(accepted_keys) == len(accepted)
    before_keys, after_keys = (set(state['missing_hold_marks']) for state in (before, after))
    assert accepted_keys <= before_keys and after_keys == before_keys - accepted_keys
    return {
        'previous_result_sha256': coverage.digest(previous_result),
        'source_sha256': {path.name: coverage.digest(path) for path in
                          (two_archives.YAHOO, ADMISSIONS, archive.SCOPE, archive.CAPTURE, SPLITS, BLOCKS, ANCHORS, MARKS, REJECTED)},
        'archive_dates': {'nasdaq': NASDAQ_AS_OF, 'yahoo': YAHOO_AS_OF},
        'windows': len(before['windows']),
        'checked_anchors': anchors,
        's02_dated_identity_rows': identity_counts,
        'target_pairs': len(accepted) + len(rejected),
        'accepted_by_ticker': dict(sorted(Counter(row['ticker'] for row in accepted).items())),
        'rejected_by_reason': dict(sorted(Counter(row['reason'] for row in rejected).items())),
        'rejected_by_ticker': dict(sorted(Counter(row['ticker'] for row in rejected).items())),
        **prior.compare_marks(before, after, MARKS.relative_to(ROOT).as_posix()),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    options = parser.add_mutually_exclusive_group()
    options.add_argument('--write-marks', action='store_true')
    options.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(args.write_marks), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()

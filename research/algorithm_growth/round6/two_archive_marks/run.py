"""Restore valuation-only closes when two dated archives agree."""

from argparse import ArgumentParser
from collections import Counter
import csv
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from io import StringIO
import json
from math import isfinite
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.cta_hold_marks import run as cta
from research.algorithm_growth.round6.two_archive_marks import archive
from research.algorithm_growth.round6.valuation_only import run as prior
from tools.s09.m03_quote_bridge import cents
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
YAHOO = ROOT / 'data/release_v1/prices/daily_panel.parquet'
FTV_EVENTS = ROOT / 'data/release_v1/prices/raw/events_FTV.json'
ANCHORS = HERE / 'issuer_anchors.csv'
MARKS = HERE / 'valuation_marks.csv'
REJECTED = HERE / 'unresolved.csv'
FIELDS = ('date', 'security_id', 'ticker', 'nominal_close_usd', 'scope', 'execution_allowed',
          'nasdaq_source_line', 'nasdaq_source_sha256', 'yahoo_panel_id', 'yahoo_price_scale')
REJECT_FIELDS = ('date', 'security_id', 'ticker', 'reason', 'nasdaq_close_usd', 'yahoo_close_usd')


def fortive_scale():
    source = json.loads(FTV_EVENTS.read_text())['chart']['result'][0]
    assert source['meta']['symbol'] == 'FTV'
    events = source['events']['splits'].values()
    event, = [row for row in events
              if datetime.fromtimestamp(row['date'], timezone.utc).date().isoformat() == '2025-06-30']
    assert event['splitRatio'] == '1327:1000'
    return Decimal(str(event['numerator'])) / Decimal(str(event['denominator']))


def yahoo_prices(identity, ftv_scale):
    columns = ('date', 'security_id', 'source_symbol', 'source_kind', 'close_provider', 'volume',
               'source_split_normalization_factor', 'ohlc_quality_valid')
    data = pd.read_parquet(YAHOO, columns=columns, filters=[
        ('source_symbol', 'in', list(identity)), ('source_kind', '=', 'yahoo_1d'),
    ])
    data['date'] = pd.to_datetime(data.date).dt.strftime('%Y-%m-%d')
    assert not data.duplicated(['date', 'source_symbol']).any()
    prices = {}
    for row in data.itertuples(index=False):
        issue = identity[row.source_symbol]
        assert row.security_id == issue['panel_id']
        scale = ftv_scale if row.source_symbol == 'FTV' else Decimal(1)
        archived_scale = Decimal(str(row.source_split_normalization_factor))
        if (row.date >= issue['nominal_from'] and row.volume > 0 and row.ohlc_quality_valid
                and abs(archived_scale - scale) <= Decimal('0.000001')
                and isfinite(row.close_provider) and row.close_provider > 0):
            prices[row.source_symbol, row.date] = (cents(Decimal(str(row.close_provider)) * scale), scale)
    return prices


def nasdaq_prices():
    prices = {}
    for packet in archive.entries():
        ticker = packet['ticker']
        for line, date, raw_close, raw_volume in packet['close_and_volume']:
            try:
                close, volume = Decimal(raw_close), Decimal(raw_volume)
            except InvalidOperation:
                continue
            if close.is_finite() and volume.is_finite() and close > 0 and volume > 0:
                key = (ticker, date)
                assert key not in prices
                prices[key] = (cents(close), line, packet['sha256'])
    return prices


def check_anchors(yahoo, nasdaq):
    with ANCHORS.open(newline='') as stream:
        issuer = list(csv.DictReader(stream))
    with cta.MARKS.open(newline='') as stream:
        primary_cta = list(csv.DictReader(stream))
    stats = {}
    for label, rows in (('issuer', issuer), ('cta', primary_cta)):
        matched = Counter()
        for row in rows:
            symbol = row['ticker']
            key = (symbol, row['date'])
            close = Decimal(row['nominal_close_usd'])
            assert yahoo[key][0] == nasdaq[key][0] == close, key
            matched[symbol] += 1
        stats[label] = dict(sorted(matched.items()))
    return stats


def select(missing, identity, yahoo, nasdaq):
    by_issue = {row['security_id']: row for row in identity.values()}
    accepted, rejected = [], []
    for date, issue in sorted(missing):
        if issue not in by_issue:
            continue
        series = by_issue[issue]
        ticker = series['ticker']
        key = (ticker, date)
        y = yahoo.get(key)
        n = nasdaq.get(key)
        base = {'date': date, 'security_id': issue, 'ticker': ticker}
        if date < series['nominal_from']:
            reason = 'before_nominal_basis'
        elif n is None or y is None:
            reason = 'missing_valid_archive_quote'
        elif n[0] != y[0]:
            reason = 'different_archive_closes'
        else:
            accepted.append({
                **base, 'nominal_close_usd': str(y[0]), 'scope': 'valuation_only', 'execution_allowed': False,
                'nasdaq_source_line': n[1], 'nasdaq_source_sha256': n[2], 'yahoo_panel_id': series['panel_id'],
                'yahoo_price_scale': str(y[1]),
            })
            continue
        rejected.append({**base, 'reason': reason, 'nasdaq_close_usd': None if n is None else str(n[0]),
                         'yahoo_close_usd': None if y is None else str(y[0])})
    return accepted, rejected


def save_or_check(path, rows, fields, write):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=fields, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    if write:
        path.write_text(output.getvalue())
    else:
        assert path.read_text() == output.getvalue()


def audit(write_marks):
    identity = archive.scope()
    ftv_scale = fortive_scale()
    yahoo, nasdaq = yahoo_prices(identity, ftv_scale), nasdaq_prices()
    anchors = check_anchors(yahoo, nasdaq)
    before_paths = (prior.M03, prior.COURT, prior.wiki_source.EARLY, cta.MARKS)
    cash_paths = (prior.fortive.TERMS, prior.issuer.TERMS)
    previous_result = cta.HERE / 'result.json'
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
    assert coverage.digest(cta.MARKS) == reference['source_sha256'][cta.MARKS.name]

    accepted, rejected = select(before['missing_hold_marks'], identity, yahoo, nasdaq)
    save_or_check(MARKS, accepted, FIELDS, write_marks)
    save_or_check(REJECTED, rejected, REJECT_FIELDS, write_marks)
    after = coverage.run(ROOT, protocol, additional_terms=cash_paths, valuation_paths=(*before_paths, MARKS),
                         include_missing_hold_marks=True)
    accepted_keys = {(row['date'], row['security_id']) for row in accepted}
    assert len(accepted_keys) == len(accepted)
    before_keys, after_keys = (set(state['missing_hold_marks']) for state in (before, after))
    assert accepted_keys <= before_keys and after_keys == before_keys - accepted_keys
    return {
        'previous_result_sha256': coverage.digest(previous_result),
        'source_sha256': {path.name: coverage.digest(path) for path in
                          (YAHOO, FTV_EVENTS, archive.SCOPE, archive.CAPTURE, ANCHORS, MARKS, REJECTED)},
        'windows': len(before['windows']),
        'checked_anchors': anchors,
        'ftv_archived_price_scale': str(ftv_scale),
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

"""Diagnose ticker inference from two fund marks and one held-out fund mark."""

from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import re
import sys

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/data_foundation'))
import s02_early_coverage_round3 as stage


OUT = Path(__file__).parent
SNAPSHOT = OUT / 'security_dispositions.csv'


def find_path(prices, anchors, first, signal, absolute, tolerance):
    dates, nominal, _ = zip(*anchors)
    values = prices.loc[list(dates)].to_numpy() / np.asarray(nominal)[:, None]
    differences = np.abs(values - 1) if absolute else np.abs(values / values[0] - 1)
    candidates = np.flatnonzero(np.max(differences[:2], axis=0) <= tolerance)
    result = {'calibration_matches': len(candidates)}
    if len(candidates) != 1:
        return result | {'status': 'no_fit' if not len(candidates) else 'ambiguous_fit'}
    col = candidates[0]
    series = prices.columns[col]
    result |= {'archive_ticker': series, 'holdout_error': float(differences[2, col])}
    if not differences[2, col] <= tolerance:
        return result | {'status': 'held_out_mark_fails'}
    if not prices.loc[first:signal, series].notna().all():
        return result | {'status': 'incomplete_warmup'}
    return result | {'status': 'uniquely_recovered'}


def verify_ticker(value, archive_ticker):
    if pd.isna(value) or pd.isna(archive_ticker):
        return None
    ticker = stage.frozen.symbol_key(archive_ticker)
    return stage.frozen.symbol_key(value) == re.sub(r'-\d{6}$', '', ticker)


def run():
    started = datetime.now(timezone.utc).isoformat()
    limits = stage.read_json(OUT / 'protocol.json')
    calendar = stage.calendar_before_signals(limits['period_start'], limits['signal_end'])
    candidate_rows = pd.read_csv(SNAPSHOT, parse_dates=['signal_date', 'first_warmup_bar']).dropna(subset=['security_id'])
    old_fund = stage.read_reports(stage.read_json(stage.FOLLOW), limits['signal_end'])[1]
    prior_anchor = stage.reconcile_anchor()[0]
    spy = pd.concat([old_fund, prior_anchor], ignore_index=True)
    spy['issuer_key'] = spy.issuer_name.map(stage.issue_key)
    previous_sources = stage.read_json(stage.ROUND2 / 'protocol.json')['sources']
    old_funds = stage.verified_valuations(previous_sources, spy, calendar, limits['relative_tolerance'])[0]
    new_funds = stage.read_sec()[1]
    funds = pd.concat([old_funds, new_funds.loc[~new_funds.accession.isin(old_funds.accession)]], ignore_index=True)
    funds = funds.loc[~funds.duplicated(['accession', 'issuer_key'], keep=False)]
    funds = funds.loc[funds.shares.gt(0) & funds.price_usd.gt(0)]
    cmu = stage.read_cmu(calendar)[0]
    quote_labels = pd.read_parquet(stage.frozen.ARCHIVE, columns=['ticker'],
                                   filters=[('date', '>=', calendar.index[0]), ('date', '<=', calendar.index[-1])])
    quote_labels = quote_labels.drop_duplicates()
    quote_labels['ticker'] = quote_labels.ticker.str.replace(r'-\d{6}$', '', regex=True)
    johnbrick = stage.frozen.load_quotes(calendar, quote_labels, stage.frozen.load_json('protocol.json'))[0]['close']
    routes = {'johnbrick': (johnbrick, False), 'cmu': (cmu, True)}
    rows = []
    for signal, positions in candidate_rows.groupby('signal_date', sort=True):
        cutoff = calendar.at[signal, 'signal_at_utc']
        prior = stage.at_signal(funds, cutoff)
        by_name = defaultdict(list)
        for mark in prior.itertuples(index=False):
            by_name[mark.issuer_key].append(mark)
        for holding in positions.itertuples(index=False):
            anchors, reason = stage.fund_anchors(by_name[holding.issuer_key], calendar.index, holding.first_warmup_bar,
                                                 limits['relative_tolerance'], minimum=3)
            evidence = {'signal_date': signal, 'issuer_name': holding.issuer_name, 'security_id': holding.security_id,
                        'dated_symbol': holding.dated_symbol}
            for source, (prices, absolute) in routes.items():
                if not anchors:
                    rows.append(evidence | {'archive': source, 'status': reason})
                    continue
                chosen = [anchors[-1], anchors[-2], anchors[0]]
                match = find_path(prices, chosen, holding.first_warmup_bar, signal, absolute, limits['relative_tolerance'])
                ticker_match = verify_ticker(holding.dated_symbol, match.get('archive_ticker'))
                rows.append(evidence | {'archive': source, 'matches_dated_symbol': ticker_match,
                                        'fund_dates': '|'.join(str(item[0].date()) for item in chosen),
                                        'fund_accessions': '|'.join(item[2] for item in chosen)} | match)
    evidence = pd.DataFrame(rows)
    summary = evidence.groupby(['signal_date', 'archive', 'status']).size().rename('rows').reset_index()
    summary.to_csv(OUT / 'fingerprint_summary.csv', index=False, lineterminator='\n')
    evidence.to_csv(OUT / 'fingerprint_evidence.csv', index=False, lineterminator='\n')
    known = evidence.loc[evidence.status.eq('uniquely_recovered') & evidence.dated_symbol.notna()]
    metrics = known.groupby(['archive', 'matches_dated_symbol']).size().rename('count').reset_index()
    manifest = {'started_at': started, 'ended_at': datetime.now(timezone.utc).isoformat(),
                'inputs': {path.name: stage.digest(path) for path in
                           (Path(__file__), SNAPSHOT, OUT / 'fingerprint_protocol.json', OUT / 'run.json')},
                'tested_rows': len(evidence), 'uniquely_recovered_with_known_symbol': metrics.to_dict('records'),
                'outputs': {name: stage.digest(OUT / name) for name in ('fingerprint_summary.csv', 'fingerprint_evidence.csv')}}
    (OUT / 'fingerprint_run.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(evidence.groupby(['archive', 'status']).size())
    print(metrics.to_string(index=False))


if __name__ == '__main__':
    run()

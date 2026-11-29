"""Repeat early S02 coverage with matching panel labels and dated CRSP anchors."""

from argparse import ArgumentParser
from collections import Counter
import json
from pathlib import Path

import pandas as pd

from tools.repro import s02_kibot_daily_expansion as kibot
from tools.repro.s02_yahoo_nominal_probe import local_days, nominal_quote


OUT = kibot.S02 / 'yahoo_historical_symbols'
PREVIOUS = kibot.OUT / 'result.json'
ACCEPTED = kibot.OUT / 'added_issues.csv'


def candidate_plan(inputs, replay):
    prior, days, candidates = kibot.source_plan(inputs, replay)
    report = json.loads(PREVIOUS.read_bytes())
    accepted = pd.read_csv(ACCEPTED, parse_dates=['date'])
    assert kibot.sha256(ACCEPTED.read_bytes()).hexdigest() == report['details_csv_sha256']
    assert not accepted.duplicated(['date', 'ticker']).any() and not accepted.duplicated(['date', 'permno']).any()
    accepted_counts = accepted.groupby('date').size()
    for signal, row in report['windows'].items():
        day = pd.Timestamp(signal)
        assert prior.at[day] == row['before']
        assert row['before'] + accepted_counts.get(day, 0) == row['after']
        prior.at[day] = row['after']
    assert int(prior.ge(kibot.MIN_NAMES).sum()) == report['admitted_months_after']

    exact = candidates.loc[candidates.ticker.eq(candidates.provider_symbol)
                           & candidates.date.isin(prior.index[prior.lt(kibot.MIN_NAMES)])]
    exact = exact.loc[~pd.MultiIndex.from_frame(exact[['date', 'permno']]).isin(
        pd.MultiIndex.from_frame(accepted[['date', 'permno']]))].copy()
    distinct_ids = exact.groupby('provider_symbol').permno.nunique()
    exact = exact.loc[~exact.provider_symbol.isin(distinct_ids.index[distinct_ids.gt(1)])]
    return prior, days, exact


def verified_quotes(folder, expected, days):
    path = folder / 'quotes.json'
    receipt = json.loads(path.read_bytes())
    quotes = receipt['quotes']
    if set(quotes) != set(expected):
        raise ValueError('Yahoo receipt coverage differs from the frozen candidate plan')
    frames = []
    for symbol, spec in quotes.items():
        if spec['permno'] != expected[symbol]:
            raise ValueError(f'Dated PERMNO mismatch: {symbol}')
        if spec['status'] != 'daily_equity':
            continue
        source = kibot.checked(folder / f'{symbol}.json', spec['sha256'])
        payload = json.loads(source.read_bytes())['chart']['result'][0]
        metadata = payload['meta']
        dates = local_days(payload['timestamp'])
        if (source.stat().st_size != spec['bytes'] or metadata['symbol'] != symbol
                or metadata['currency'] != 'USD' or metadata['exchangeTimezoneName'] != 'America/New_York'
                or metadata['instrumentType'] != 'EQUITY' or len(dates) != spec['rows']
                or dates[0].date().isoformat() != spec['first_date']
                or dates[-1].date().isoformat() != spec['last_date']):
            raise ValueError(f'Unexpected Yahoo chart or receipt: {symbol}')
        _, bars, _ = nominal_quote(source, days)
        frames.append(bars.rename_axis('date').reset_index().assign(symbol=symbol))
    return pd.concat(frames, ignore_index=True), dict(sorted(Counter(row['status'] for row in quotes.values()).items()))


def run(inputs, replay, folder):
    prior, days, candidates = candidate_plan(inputs, replay)
    expected = candidates.groupby('provider_symbol').permno.first().astype(int).to_dict()
    bars, responses = verified_quotes(folder, expected, days)
    anchor = kibot.independent_closes(inputs, candidates, days)
    rows = kibot.verified_matches(candidates, bars, days, anchor, ())
    rows.sort(key=lambda row: (row['date'], row['ticker']))
    assert not pd.DataFrame(rows).duplicated(['date', 'permno']).any()
    counts = Counter(row['date'] for row in rows)
    pool = candidates.groupby('date').size()
    windows = {}
    for signal, before in prior.loc[prior.lt(kibot.MIN_NAMES)].items():
        day = signal.date().isoformat()
        total = int(before) + counts[day]
        assert total <= 500
        windows[day] = {
            'constituents': 500, 'before': int(before), 'exact_symbol_candidates': int(pool.get(signal, 0)),
            'added': counts[day], 'after': total, 'passes_200': total >= kibot.MIN_NAMES,
        }
    admitted = [signal for signal, row in windows.items() if row['passes_200']]
    previous = int(prior.ge(kibot.MIN_NAMES).sum())
    additions = kibot.csv_report(rows)
    receipts = (folder / 'quotes.json').read_bytes()
    report = {
        'months': len(prior), 'minimum_names': kibot.MIN_NAMES, 'sessions_per_name': kibot.WINDOW,
        'nominal_relative_tolerance': kibot.CLOSE_REL_TOL,
        'symbol_receipt_counts': responses, 'exact_symbol_candidate_pairs': len(candidates),
        'confirmed_new_pairs': len(rows), 'confirmed_distinct_symbols': len({row['source_symbol'] for row in rows}),
        'admitted_months_before': previous, 'admitted_months_after': previous + len(admitted),
        'newly_admitted_dates': admitted, 'dates_evaluated': len(windows),
        'previous_result_sha256': kibot.sha256(PREVIOUS.read_bytes()).hexdigest(),
        'previous_additions_sha256': kibot.sha256(ACCEPTED.read_bytes()).hexdigest(),
        'quotes_sha256': kibot.sha256(receipts).hexdigest(),
        'details_csv_sha256': kibot.sha256(additions).hexdigest(),
        'windows': windows,
    }
    return {
        'result.json': (json.dumps(report, indent=2, ensure_ascii=False) + '\n').encode(),
        'added_issues.csv': additions,
        'quotes.json': receipts,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    for name in ('inputs', 'audit-output', 'quotes'):
        parser.add_argument(f'--{name}', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    files = run(args.inputs, args.audit_output, args.quotes)
    if not args.check:
        OUT.mkdir(parents=True, exist_ok=True)
    for name, content in files.items():
        path = OUT / name
        if args.check:
            assert path.read_bytes() == content, name
        else:
            path.write_bytes(content)


if __name__ == '__main__':
    main()

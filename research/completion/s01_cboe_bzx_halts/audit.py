"""Audit the public Cboe BZX halt notices on the frozen S01 boundaries."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd


OUT = Path(__file__).resolve().parent
BOUNDARIES = OUT.parent / 's01_boundary_evidence_gap/by_boundary.csv'
URL = 'https://www-api.cboe.com/us/equities/market_statistics/halts/downloads/'
DATES = ['Halt Date', 'Resume Date']
REQUIRED = ['Symbol', 'Company Name', 'Market', 'Halt Date', 'Halt Time', 'Reason',
            'Resume Date', 'Quote Time', 'Resume Time']


def audit(raw):
    receipts, frames = {}, []
    for year in range(2022, 2027):
        name = f'BatsHalts{year}.csv'
        path = raw / name
        rows = pd.read_csv(path, dtype=str, keep_default_na=False)
        if rows.columns.tolist() != REQUIRED or not rows.Market.eq('BZX').all():
            raise ValueError(f'Unexpected Cboe fields or markets: {name}')
        for day in DATES:
            rows[day] = pd.to_datetime(rows[day], format='%Y-%m-%d').dt.strftime('%Y-%m-%d')
        receipts[name] = {
            'url': URL + name, 'sha256': sha256(path.read_bytes()).hexdigest(),
            'rows': len(rows), 'exact_duplicate_rows': int(rows.duplicated().sum()),
            'first_halt_date': rows['Halt Date'].min(), 'last_halt_date': rows['Halt Date'].max(),
        }
        frames.append(rows)
    original = pd.concat(frames, ignore_index=True)
    data = original.drop_duplicates()
    sessions = pd.read_csv(BOUNDARIES, dtype={'session': str}).session
    if not (len(sessions) == 49 and sessions.is_unique and sessions.iloc[-1] == '2026-02-02'):
        raise ValueError('Unexpected S01 boundaries')
    entries = []
    for session in sessions:
        same_day = data.loc[data['Halt Date'].le(session) & data['Resume Date'].ge(session)]
        entries.append({
            'session': session,
            'notices_covering_date': len(same_day),
            'symbols': ' '.join(sorted(same_day.Symbol.unique())),
            'listed_cboe_symbol_notices': int(same_day.Symbol.eq('CBOE').sum()),
        })
    table = pd.DataFrame(entries)
    observed = table.notices_covering_date.gt(0)
    report = {
        'retrieved': '2026-11-29',
        'markets': sorted(data.Market.unique()),
        'receipts': receipts,
        'archive_rows': len(original),
        'archive_unique_rows': len(data),
        'boundary_dates': len(table),
        'boundary_dates_with_any_notice': int(observed.sum()),
        'notices_covering_boundary_dates': int(table.notices_covering_date.sum()),
        'boundary_dates_with_cboe_notice': int(table.listed_cboe_symbol_notices.gt(0).sum()),
        'pilot': table.loc[table.session.isin(['2023-10-02', '2023-11-01'])].to_dict('records'),
    }
    return {
        'evidence.json': json.dumps(report, indent=2) + '\n',
        'by_boundary.csv': table.to_csv(index=False),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    for name, actual in audit(args.raw).items():
        path = OUT / name
        if args.check:
            if path.read_text() != actual:
                raise ValueError(f'Unexpected recomputed audit: {name}')
        else:
            path.write_text(actual)


if __name__ == '__main__':
    main()

"""Compare misaligned June 1999 valuations with the two neighboring XNYS closes."""

from pathlib import Path
import json
import sys
from urllib.request import Request, urlopen

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools/data_foundation'))
from s02_early_coverage_round2 import (
    FOLLOW, OUT, RAW, VANGUARD_LINE, calendar_before_signals, digest, frozen, integer, read_json, read_reports,
)


ACCESSION = '0000893220-99-001016'
SOURCE = 'https://www.sec.gov/Archives/edgar/data/36405/0000893220-99-001016.txt'
SHA256 = 'f9216b14241396f06ea97e21c53fe6ebe4a2944082d871f3710d34901b01f348'
MANAGER = '0000950130-99-004606'
LINES = {'MSFT': 11487, 'GE': 11488, 'CSCO': 11492, 'INTC': 11494, 'AXP': 11535, 'AAPL': 11797}


def main():
    path = RAW / f'{ACCESSION}.txt'
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        request = Request(SOURCE, headers={'User-Agent': 'Academic data reproduction research@openai.com'})
        with urlopen(request, timeout=30) as response:
            path.write_bytes(response.read())
    assert digest(path) == SHA256
    lines = path.read_text(encoding='latin1').splitlines()
    assert '19990630' in lines[15] and '19990827' in lines[16]
    assert '500 INDEX FUND' in lines[11481] and 'COMMON STOCKS' in lines[11483]
    settings = frozen.load_json('protocol.json')
    calendar = calendar_before_signals('1998-09-30', '2000-01-31')
    reports, _, _, _ = read_reports(read_json(FOLLOW), '2000-01-31')
    evidence = reports.loc[reports.accession.eq(MANAGER) & reports.ticker.isin(LINES)].set_index('ticker')
    quotes, providers = frozen.load_quotes(calendar, evidence.reset_index(), settings)
    rows = []
    for ticker, number in LINES.items():
        line = lines[number - 1]
        _, issuer, shares, amount = VANGUARD_LINE.fullmatch(line).groups()
        nominal = integer(amount) * 1000 / integer(shares)
        manager = evidence.loc[ticker]
        assert providers[ticker] == (ticker,)
        close_previous = quotes['close'].at[pd.Timestamp('1999-06-29'), ticker]
        close_current = quotes['close'].at[pd.Timestamp('1999-06-30'), ticker]
        relative_error_previous = abs((manager.price_usd / nominal) / (close_previous / close_current) - 1)
        relative_error_current = abs(manager.price_usd / nominal - 1)
        rows.append({'ticker': ticker, 'cusip': manager.cusip, 'issuer': issuer, 'vanguard_line': number,
                     'vanguard_filing': ACCESSION, 'vanguard_price_usd': nominal,
                     'manager_filing': MANAGER, 'manager_line': manager.line_no, 'manager_price_usd': manager.price_usd,
                     'archive_close_1999_06_29': close_previous, 'archive_close_1999_06_30': close_current,
                     'relative_error_if_prior_close': relative_error_previous,
                     'relative_error_if_same_close': relative_error_current})
    frame = pd.DataFrame(rows)
    assert np.isfinite(frame.relative_error_if_prior_close).all()
    tolerance = settings['matching_relative_tolerance']
    matched = frame.relative_error_if_prior_close.le(tolerance)
    assert frame.loc[~matched, 'ticker'].tolist() == ['CSCO']
    assert frame.relative_error_if_same_close.gt(tolerance).all()
    output = OUT / 'june1999_valuation_date_check.csv'
    frame.to_csv(output, index=False, lineterminator='\n')
    manager_receipt = next(row for row in read_json(FOLLOW)['filings'] if row['accession'] == MANAGER)
    manifest = {'status': 'compared_six_disclosed_price_rows', 'vanguard': {'url': SOURCE, 'sha256': SHA256},
                'manager': manager_receipt, 'code_sha256': digest(Path(__file__)),
                'archive_sha256': digest(frozen.ARCHIVE), 'output_sha256': digest(output),
                'tolerance': tolerance, 'matched_prior_close': int(matched.sum()), 'matched_same_close': 0}
    (OUT / 'june1999_verification.json').write_text(json.dumps(manifest, indent=2) + '\n', encoding='utf-8')
    print(frame[['ticker', 'relative_error_if_prior_close', 'relative_error_if_same_close']].to_string(index=False))


if __name__ == '__main__':
    main()

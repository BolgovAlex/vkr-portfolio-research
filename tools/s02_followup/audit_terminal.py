"""Verify gross terminal rights against SEC filings and value cash-only branches."""

import csv
import json
import re
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal as D
from pathlib import Path
from urllib.parse import urlparse

from lxml import html

from collect_13f import OUT, RAW, ROOT, fetch, json_file
from audit_13f import digest


EVIDENCE = {
    'Sears Roebuck': ('$50 in cash', '62.95', '37.05', 'closing on March 24, 2005'),
    'Great Lakes Chemical': ('2.2232', 'July 1, 2005', 'ticker symbol CEM'),
    'Toys R Us': ('$26.75 per share', 'July 21, 2005', 'Form 25'),
    'SunGard Data Systems': ('$36.00 in cash', 'August 11, 2005', 'Form 25'),
    'Unocal': ('0.618', '$27.60', '$29.755634', '0.58582169', 'August 17, 2005'),
    'Providian Financial': ('0.4005 shares', '$2.00', 'October 1, 2005'),
    'Georgia Pacific': ('$48.00 per Share', 'December 23, 2005', 'prior to the open'),
    'MBNA': ('0.5009', '$4.125', 'January 1, 2006'),
    'Reebok': ('$59.00 in cash', 'January 31, 2006', 'Form 25'),
}


def read_csv(path):
    with path.open(encoding='utf-8', newline='') as stream:
        return list(csv.DictReader(stream))


def write_csv(path, rows):
    with path.open('w', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def record(url):
    link = urlparse(url)
    name = '-'.join(link.path.split('/')[-2:])
    return fetch(url, RAW / f'terminal-{name}')


def document_text(receipt):
    path = ROOT / receipt['file']
    if path.suffix == '.txt':
        return path.read_text(encoding='latin-1').replace('\xa0', ' ')
    parsed = html.fromstring(path.read_bytes())
    return '\n'.join(' '.join(element.text_content().split()) for element in (parsed, *parsed.xpath('//tr')))


def lookup_key(record):
    return record['signal_date'], record['security_id']


def main():
    manifest_path = OUT / 'terminal_source_receipts.json'
    terms_path = OUT / 'terminal_terms.csv'
    prices_path = OUT / 'terminal_prices.csv'
    screen_path = ROOT / 'research/stages/s02/final/terminal_screen.csv'
    calendar_path = ROOT / 'data/long_history/market/sessions.csv'
    terms, prices, screen = map(read_csv, (terms_path, prices_path, screen_path))
    session_dates = sorted(row['date'] for row in read_csv(calendar_path) if row['date'] <= '2006-02-28')
    expected = {lookup_key(row): row for row in screen}
    needed_urls = sorted({row['primary_url'] for row in terms} | {row['source_url'] for row in prices})
    if manifest_path.exists():
        receipts = json.loads(manifest_path.read_bytes())
        assert set(receipts) == set(needed_urls)
    else:
        with ThreadPoolExecutor(3) as executor:
            receipts = dict(zip(needed_urls, executor.map(record, needed_urls)))
    for url, source in receipts.items():
        assert 'sha256' in source, f'Failed source: {source}'
        if not (ROOT / source['file']).exists():
            record(url)
        assert digest(ROOT / source['file']) == source['sha256']
    text = {url: document_text(source) for url, source in receipts.items()}

    available_prices = {}
    for row in prices:
        amount = D(row['reported_position_value_usd'])
        price = D(row['price_usd'])
        shares = int(row['shares'])
        tolerance = D(row['allowed_value_error_usd'])
        assert abs(shares * price - amount) <= tolerance
        if tolerance <= D('0.5'):
            assert abs(shares * (price + D('.01')) - amount) > tolerance
            assert abs(shares * (price - D('.01')) - amount) > tolerance
        close_date = max(date for date in session_dates if date <= row['section_report_date'])
        assert close_date == row['signal_date']
        for pattern in row['source_assertions'].split('|'):
            assert re.search(pattern, text[row['source_url']], re.I), (row['source_url'], pattern)
        available_prices.setdefault(lookup_key(row), []).append((price, row['source_url']))

    outcomes = []
    keys = set()
    branch_keys = set()
    for row in terms:
        key = lookup_key(row)
        branch_key = (*key, row['branch'])
        assert branch_key not in branch_keys and key in expected
        branch_keys.add(branch_key)
        keys.add(key)
        base = expected[key]
        assert base['snapshot_status'] == 'missing_endpoint_quote'
        assert base['provider_ticker'] == row['provider_ticker']
        assert row['signal_date'] <= row['effective_date'] <= base['label_end_date']
        paragraph_text = ' '.join(text[row['primary_url']].split()).casefold()
        for piece in EVIDENCE[row['case']]:
            assert piece.casefold() in paragraph_text, (row['case'], piece)
        cash = D(row['cash_usd_per_old_share']) if row['cash_usd_per_old_share'] else None
        stock = D(row['successor_shares_per_old_share']) if row['successor_shares_per_old_share'] else None
        issued = int(stock * 100) if stock is not None else ''
        fraction = stock * 100 - issued if stock is not None else ''
        anchors = available_prices.get(key, [])
        assert len({price for price, _ in anchors}) <= 1
        price, gross_return = None, None
        if row['signal_date'] == row['effective_date']:
            status = 'effective_on_signal_date_needs_time'
        elif stock != 0:
            status = 'successor_price_delivery_or_cash_in_lieu_needed'
        elif not anchors:
            status = 'gross_cash_right_known_signal_price_unverified'
        else:
            price = anchors[0][0]
            gross_return = cash / price - 1
            assert (price * (1 + gross_return)).quantize(D('.0000001')) == cash.quantize(D('.0000001'))
            status = 'gross_merger_only_return_on_fund_valued_signal_close'
        outcomes.append({'signal_date': row['signal_date'], 'security_id': row['security_id'],
                         'provider_ticker': row['provider_ticker'], 'horizon_end_date': base['label_end_date'],
                         'event_effective_date': row['effective_date'], 'case': row['case'], 'branch': row['branch'],
                         'status': status, 'gross_cash_receivable_per_100_old_shares': '' if cash is None else cash * 100,
                         'whole_successor_shares_per_100_old_shares': issued, 'successor_fraction_per_100_old_shares': fraction,
                         'fund_valued_nominal_signal_close_usd': price,
                         'gross_merger_only_change_fraction': gross_return,
                         'announced_estimated_payment_date': row['announced_payment_date'], 'actual_account_cash_date': '',
                         'cash_available_for_reuse': '', 'full_horizon_return': '',
                         'event_url': row['primary_url'], 'other_reference_url': row['secondary_url'],
                         'signal_price_evidence_urls': '|'.join(url for _, url in anchors)})
    assert len(keys) == 9
    assert all(not row['actual_account_cash_date'] and not row['full_horizon_return'] for row in outcomes)
    output_file = OUT / 'terminal_adjudications.csv'
    write_csv(output_file, outcomes)
    json_file(manifest_path, receipts)
    hashes = {p.relative_to(ROOT).as_posix(): digest(p) for p in (terms_path, prices_path, screen_path, calendar_path,
              output_file, manifest_path, Path(__file__).resolve())}
    report = {'status': 'passed', 'screen_rows': len(screen), 'new_terminal_cases': len(keys),
              'prior_confirmed_event_cases': sum(bool(row['document_accession']) for row in screen), 'branches': len(outcomes),
              'primary_documents_fingerprinted': len(receipts), 'nominal_signal_price_assertions': len(prices),
              'valued_cash_only_events': len({lookup_key(row) for row in outcomes if row['gross_merger_only_change_fraction'] is not None}),
              'valued_cash_only_branches': sum(row['gross_merger_only_change_fraction'] is not None for row in outcomes),
              'known_actual_payment_dates': 0, 'full_horizon_returns': 0, 'hashes': hashes}
    json_file(OUT / 'terminal_verification.json', report)
    print(json.dumps({key: value for key, value in report.items() if key != 'hashes'}, indent=2))


if __name__ == '__main__':
    main()

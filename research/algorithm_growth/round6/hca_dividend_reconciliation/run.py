"""Reconcile the HCA cash flag and repeat frozen S09 coverage."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal
from hashlib import sha256
from html.parser import HTMLParser
import json
from pathlib import Path
import re

from research.algorithm_growth.round6.coverage.cash_effect import LAYER, RIGHTS, compare
from research.algorithm_growth.round6.hsic_forward_split import run as hsic
from tools.data_foundation.sources_cta_summary import parse_summary

HERE = Path(__file__).resolve().parent
FLAGS = HERE / 'rejected_cash_flags.csv'
RESULT = HERE / 'result.json'
HCA = 'CUSIP.40412C101'
FLAG_DATE = '2020-12-24'
ANNUAL_URL = 'https://www.sec.gov/Archives/edgar/data/860730/000119312521048994/d37951d10k.htm'
CTA_FILES = tuple(f'CTA.Summary.EODSUM.202012{day}.csv' for day in (23, 24, 28))
SOURCE_CHECKS = {
    'annual.html': [
        r'declared one quarterly dividend of \$0\.43 per share',
        r'suspended its quarterly dividend program for the second, third and fourth quarters of 2020',
        r'Cash dividends declared \(\$\s*0\.43 share\) \(\s*150',
        r'paid dividends of \$153 million',
    ],
    'interim.html': [r'payments of dividends of \$153 million'],
    'structured_note.html': [
        r'Common Stock of HCA Healthcare, Inc\. \(CUSIP 40412C101\)',
        r'2020 First Quarter 151\.04 68\.13 0\.43 Second Quarter 118\.04 81\.83 [-–—]+ '
        r'Third Quarter 138\.17 94\.34 [-–—]+ Fourth Quarter 165\.86 123\.94 [-–—]+',
    ],
}


class DocumentText(HTMLParser):
    def __init__(self):
        super().__init__()
        self.chunks = []

    def handle_data(self, data):
        self.chunks.append(data)


def raw_observations(raw):
    records = json.loads((HERE / 'sources.json').read_text())
    receipts = {record['name']: record for record in records}
    expected = (*SOURCE_CHECKS, *CTA_FILES)
    if len(records) != len(expected) or receipts.keys() != set(expected):
        raise ValueError('The input must include all three SEC and all three CTA sources')
    if receipts['annual.html']['url'] != ANNUAL_URL:
        raise ValueError('The SEC annual report URL differs from the reviewed source')
    quotes = []
    for name in expected:
        receipt = receipts[name]
        body = (raw / name).read_bytes()
        if len(body) != receipt['bytes'] or sha256(body).hexdigest() != receipt['sha256']:
            raise ValueError(f'Unexpected source bytes: {name}')
        if name in SOURCE_CHECKS:
            document = DocumentText()
            document.feed(body.decode('utf-8'))
            plain = ' '.join(' '.join(document.chunks).split())
            if any(re.search(pattern, plain, flags=re.IGNORECASE) is None for pattern in SOURCE_CHECKS[name]):
                raise ValueError(f'Dividend evidence differs in {name}')
            continue
        stamp = name.split('.')[-2]
        day = date.fromisoformat(stamp)
        lines = body.decode('ascii').splitlines()
        if lines[-1].split() != ['total', str(len(lines) - 3)]:
            raise ValueError(f'CTA trailer differs on {day}')
        quote, = parse_summary(body, {'HCA'}, day)[0]
        if (quote['cta_primary_listing_market'] != 'NYSE' or quote['cta_consolidated_prev_close_date']
                or quote['cta_primary_close_usd'] != quote['cta_consolidated_close_usd']
                or int(quote['cta_primary_volume']) <= 0):
            raise ValueError(f'No fresh nominal valuation on {day}')
        quotes.append({
            'date': day.isoformat(), 'security_id': HCA,
            'nominal_close_usd': f"{quote['cta_primary_close_usd']:.2f}",
            'primary_session_volume': int(quote['cta_primary_volume']),
            'consolidated_source_line': quote['cta_consolidated_source_line'],
            'primary_source_line': quote['cta_primary_source_line'],
        })
    return quotes


def coverage():
    with FLAGS.open() as stream:
        flags = list(csv.DictReader(stream))
    if flags != [{'date': FLAG_DATE, 'security_id': HCA, 'symbol': 'HCA', 'source_url': ANNUAL_URL}]:
        raise ValueError('The corporate-action correction must identify the reviewed HCA event')
    target = {(FLAG_DATE, HCA)}
    protocol, settings = hsic.coverage_inputs()
    settings['split_terms'] += (hsic.TERMS,)
    original = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings)
    adjusted = hsic.COVERAGE.run(hsic.ROOT, protocol, **settings, rejected_cash_flags=(FLAGS,))
    report = compare(original, adjusted, (FLAGS.relative_to(hsic.ROOT).as_posix(),), 0)
    before, after = (snapshot['all_gap_keys'][LAYER] for snapshot in (original, adjusted))
    removed = {}
    for kind in before.keys() | after.keys():
        old, new = (set(map(tuple, table.get(kind, []))) for table in (before, after))
        if new - old or ((old - new) and (kind not in RIGHTS or old - new != target)):
            raise ValueError(f'Unexpected change of evidence in {kind}')
        if old - new:
            removed[kind] = sorted(old - new)
    if set(removed) != {'new_roster_unresolved_daily_right', 'possible_hold_unresolved_right'}:
        raise ValueError('The corrected flag must affect both dated holding layers')
    if original['missing_off_roster_trade_states'] != adjusted['missing_off_roster_trade_states']:
        raise ValueError('Dividend evidence must not change trading statuses')
    return {
        **report,
        'rejected_cash_flags': adjusted['rejected_unresolved_cash_flags'],
        'unique_remaining_rights': {k: len(set().union(*(set(map(tuple, table.get(name, [])))
                                                       for name in (*RIGHTS, 'new_roster_unresolved_execution_right'))))
                                    for k, table in (('before', before), ('after', after))},
        'removed_gap_keys': removed,
        'missing_exit_states': len(adjusted['missing_off_roster_trade_states']),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument('--write', action='store_true')
    mode.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.write and not args.raw:
        parser.error('--write requires the original evidence via --raw')
    saved = json.loads(RESULT.read_text()) if args.check else None
    quotes = raw_observations(args.raw) if args.raw else saved['nominal_close_observations']
    prior, event, _ = (Decimal(row['nominal_close_usd']) for row in quotes)
    erroneous = Decimal('0.268')
    result = {
        'nominal_close_observations': quotes,
        'cash_flag_date': FLAG_DATE,
        'secondary_cash_amount_usd': str(erroneous),
        'dividends_per_share_declared_for_2020_usd': '0.43',
        'cash_dividends_paid_nine_months_and_year_usd_millions': [153, 153],
        'primary_close_return_pct': str(((event / prior - 1) * 100).quantize(Decimal('0.0001'))),
        'hypothetical_false_credit_bias_bps': str((erroneous / prior * 10000).quantize(Decimal('0.0001'))),
        'coverage': coverage(),
    }
    if args.check:
        if saved != json.loads(json.dumps(result)):
            raise SystemExit('HCA reconciliation differs')
    else:
        RESULT.write_text(json.dumps(result, indent=2) + '\n')
    print(json.dumps({key: result['coverage'][key]
                      for key in ('rejected_cash_flags', 'unique_remaining_rights', 'missing_exit_states')}))


if __name__ == '__main__':
    main()

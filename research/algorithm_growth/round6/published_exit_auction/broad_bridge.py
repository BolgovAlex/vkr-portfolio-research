"""Check auction-volume coverage using dated ticker links and bracketed SEC positions."""

from argparse import ArgumentParser
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pandas as pd

from research.algorithm_growth.round6.exit_close_references import run as exits
from research.algorithm_growth.round6.hsic_forward_split import run as hsic
from research.algorithm_growth.round6.published_exit_auction import run
from research.completion.s01_nasdaq_cross_volume.audit import reports_from_raw


HERE = Path(__file__).resolve().parent
ADMISSIONS = hsic.ROOT / 'research/data_foundation/s02/admissions.parquet'
SEC = 'https://www.sec.gov/Archives/edgar/data/102909/'
REPORTS = {
    '2017-06-30': ('0000950123-17-008227', '1'), '2017-09-30': ('0000950123-17-010861', None),
    '2017-12-31': ('0000950123-18-002112', None), '2018-03-31': ('0000950123-18-005610', None),
    '2018-06-30': ('0000950123-18-008557', None), '2018-09-30': ('0000950123-18-012369', '2'),
    '2018-12-31': ('0000950123-19-001986', None),
}
ORDINARY = {'COM', 'COM NEW', 'SHS', 'REG SHS'}
NASDAQ_MANIFEST = HERE.parent / 'nasdaq_exit_volume/sources.json'


def read_brackets(raw, cusips, reports=REPORTS, table_names=None):
    positions, sources = {}, {}
    for day, (accession, amendment) in reports.items():
        cover, table = (raw / f'{day}-{suffix}.xml' for suffix in ('cover', 'positions'))
        filing = ET.parse(cover).getroot()
        rows = ET.parse(table).getroot().findall('{*}infoTable')
        date = datetime.strptime(filing.findtext('.//{*}reportCalendarOrQuarter'), '%m-%d-%Y').date()
        if (str(date) != day or filing.findtext('.//{*}credentials/{*}cik') != '0000102909'
                or filing.findtext('.//{*}submissionType') != ('13F-HR/A' if amendment else '13F-HR')
                or filing.findtext('.//{*}isAmendment') not in ({'true'} if amendment else {'false', None})
                or filing.findtext('.//{*}reportType') not in {'13F HOLDINGS REPORT', '13F COMBINATION REPORT'}
                or filing.findtext('.//{*}amendmentNo') != amendment
                or filing.findtext('.//{*}amendmentType') != ('RESTATEMENT' if amendment else None)
                or int(filing.findtext('.//{*}tableEntryTotal')) != len(rows)):
            raise ValueError(f'Unexpected 13F identity, amendment or position count on {day}')
        listed = defaultdict(set)
        for row in rows:
            key = row.findtext('{*}cusip')
            category = row.findtext('{*}titleOfClass', '').strip()
            if (key in cusips and category in ORDINARY and not row.findtext('{*}putCall')
                    and row.findtext('{*}shrsOrPrnAmt/{*}sshPrnamtType') == 'SH'
                    and int(row.findtext('{*}shrsOrPrnAmt/{*}sshPrnamt')) > 0):
                listed[key].add((row.findtext('{*}nameOfIssuer').strip(), category))
        positions[day] = listed
        url = SEC + accession.replace('-', '') + '/'
        sources[day] = {'accession': accession, 'amendment_number': amendment,
                        'cover': {'url': url + 'primary_doc.xml', 'sha256': run.digest(cover)},
                        'positions': {'url': url + (table_names or {}).get(day, 'form13fInfoTable.xml'),
                                      'sha256': run.digest(table)},
                        'rows': len(rows), 'known_issues': len(listed)}
    return positions, sources


def last_known_symbols(gaps):
    columns = ['signal_date', 'signal_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc', 'security_id', 'ticker']
    keys = pd.DataFrame(sorted(gaps), columns=['date', 'security_id'])
    keys['date'] = pd.to_datetime(keys['date'])
    candidates = pd.read_parquet(ADMISSIONS, columns=columns)
    candidates = candidates[candidates.security_id.isin(keys.security_id)
                            & candidates.ticker_known_at_utc.le(candidates.signal_at_utc)
                            & candidates.cusip_known_at_utc.le(candidates.signal_at_utc)]
    if candidates.duplicated(['signal_date', 'security_id']).any():
        raise ValueError('Nonunique dated S02 security identifier')
    rows = pd.merge_asof(keys.sort_values('date'), candidates.sort_values('signal_date'), by='security_id',
                         left_on='date', right_on='signal_date', allow_exact_matches=False)
    panel = {}
    for row in rows.dropna(subset=['ticker']).itertuples(index=False):
        key = str(row.date.date()), row.ticker
        if key in panel:
            raise ValueError('Multiple prior issues share the same ticker on an exit date')
        panel[key] = {'security_id': row.security_id, 'signal_date': str(row.signal_date.date())}
    return panel


def bracketed_matches(mapped, positions):
    matched = {}
    dates = sorted(positions)
    for key, row in mapped.items():
        cursor = bisect_left(dates, row['date'])
        if not 0 < cursor < len(dates) or dates[cursor] == row['date']:
            raise ValueError(f'No two strictly surrounding 13F reports on {row["date"]}')
        before, after = dates[cursor - 1:cursor + 1]
        cusip = row['security_id'].removeprefix('CUSIP.')
        labels = positions[before].get(cusip, set()) & positions[after].get(cusip, set())
        if len(labels) == 1:
            name, category = next(iter(labels))
            matched[key] = {**row, 'reference_before': before, 'reference_after': after,
                            'issuer_13f': name, 'class_13f': category}
    return matched


def audit(source, wrds, raw_13f, raw_crossstats):
    prior = json.loads((HERE / 'result.json').read_text())
    if run.digest(source) != run.SOURCE_SHA256 or run.digest(wrds) != prior['wrds_mapping_sha256']:
        raise ValueError('Frozen auction or WRDS input hash differs')
    protocol, inputs = hsic.coverage_inputs()
    inputs['split_terms'] += (hsic.TERMS,)
    snapshot = hsic.COVERAGE.run(hsic.ROOT, protocol, **inputs)
    gaps = set(map(tuple, snapshot['missing_off_roster_trade_states']))
    studied = {row for row in gaps if run.START <= row[0] <= run.END}
    if len(gaps) != prior['strict_status_gaps'] or len(studied) != prior['gaps_in_source_date_range']:
        raise ValueError('S09 frozen population changed')
    selected = last_known_symbols(studied)
    mapped, _ = run.dated_permnos(selected, wrds)
    positions, receipts = read_brackets(raw_13f, {issue.removeprefix('CUSIP.') for _, issue in studied})
    confirmed = bracketed_matches(mapped, positions)
    volumes, dates, _ = run.auction_rows(source, confirmed)
    targets = {day for day, _ in studied}
    cross_receipts = [x for x in json.loads(NASDAQ_MANIFEST.read_text()) if x['date'] in targets]
    if {x['date'] for x in cross_receipts} != targets:
        raise ValueError('Nasdaq receipt missing for an exit session')
    crosses, _ = reports_from_raw(raw_crossstats, cross_receipts)
    old = {(row['date'], row['security_id']) for row in prior['rows'] if row['primary_auction_shares']}
    positive, rows, cross_only = set(), [], set()
    for key, row in sorted(confirmed.items()):
        day = row['date']
        pair = day, row['security_id']
        volume = volumes.get(key)
        cross = crosses[day].get(row['symbol'])
        nasdaq = int(cross[2]) if cross and cross[1] == 'Q' and cross[2] > 0 else None
        if volume:
            positive.add(pair)
        elif nasdaq:
            cross_only.add(pair)
        rows.append({**row, 'prior_signal': selected[day, row['symbol']]['signal_date'],
                     'author_session_present': day in dates, 'author_key_present': key in volumes,
                     'author_auction_shares': volume, 'nasdaq_crossstats_shares': nasdaq})
    both = [row for row in rows if row['author_auction_shares'] and row['nasdaq_crossstats_shares']]
    bounds = exits.state_gap_lower_bounds(snapshot['windows'], positive)
    return {
        'scope': 'retrospective_volume_only_no_trading_state_or_fills_updated',
        'source_13f': receipts, 'input_admissions_sha256': run.digest(ADMISSIONS),
        'input_wrds_sha256': run.digest(wrds), 'input_author_sha256': run.SOURCE_SHA256,
        'input_nasdaq_receipt_sha256': run.digest(NASDAQ_MANIFEST),
        'unresolved_statuses': len(gaps), 'study_date_range_statuses': len(studied),
        'dated_symbols': len(selected), 'dated_wrds_matches': len(mapped), 'bracketed_13f_matches': len(confirmed),
        'positive_author_records': len(positive), 'prior_narrow_positive_records_retained': len(positive & old),
        'author_and_nasdaq_matches': len(both),
        'exact_nasdaq_share_count_matches': sum(row['nasdaq_crossstats_shares'] == row['author_auction_shares']
                                                for row in both),
        'nasdaq_only_positive_records': len(cross_only),
        'remaining_if_all_author_observations_resolve_status': len(gaps - positive),
        'minimum_remaining_in_entry_supported_windows': min(bounds.values()),
        'entry_supported_windows': len(bounds),
        'strict_policy_windows': snapshot['counts_by_layers']['continuity_and_cash'][
            'conservative_inventory_support_complete'],
        'status_or_fills_added': 0, 'rows': rows,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--source', required=True, type=Path)
    parser.add_argument('--wrds', required=True, type=Path)
    parser.add_argument('--raw-13f', required=True, type=Path)
    parser.add_argument('--raw-crossstats', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    data = audit(args.source, args.wrds, args.raw_13f, args.raw_crossstats)
    payload = json.dumps(data, indent=2, ensure_ascii=False) + '\n'
    output = HERE / 'broad_bridge.json'
    if args.check:
        if payload != output.read_text():
            raise SystemExit('Broad auction identity and volume audit differs')
    else:
        output.write_text(payload)
    print({key: data[key] for key in ('bracketed_13f_matches', 'positive_author_records',
                                      'exact_nasdaq_share_count_matches', 'unresolved_statuses')})


if __name__ == '__main__':
    main()

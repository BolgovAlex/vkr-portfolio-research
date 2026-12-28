"""Check CTA summaries immediately around three documented terminal events."""

from concurrent.futures import ThreadPoolExecutor
import csv
from datetime import date, datetime, timezone
from decimal import Decimal
import gzip
import json
from pathlib import Path

from sources_cta_summary import INDEX, OUT, ROOT, archive_index, audit_day, file_sha256


CASES = [
    ('2016-05-27', 'CCE', 'CUSIP.19122T109', 'last_session_before_halt'),
    ('2016-05-31', 'CCE', 'CUSIP.G25839104', 'first_inactive_session_for_original_issue'),
    ('2016-09-01', 'JCI', 'CUSIP.478366107', 'original_issue_cash_in_lieu_reference'),
    ('2016-09-02', 'JCI', 'CUSIP.478366107', 'last_session_before_halt'),
    ('2016-09-06', 'JCI', 'CUSIP.G51502105', 'successor_session_first_inactive_for_original_issue'),
    ('2017-02-24', 'SE', 'CUSIP.847560109', 'last_session_before_halt'),
    ('2017-02-27', 'SE', 'CUSIP.847560109', 'first_inactive_session_for_original_issue'),
    ('2017-02-27', 'ENB', 'CUSIP.29250N105', 'successor_session_first_inactive_for_original_issue'),
]
TERMS = ROOT / 'research/stages/s04/final/case_terms.json'


def nyse_participant(output, day, symbol):
    with gzip.open(output / f'{day}.csv.gz', 'rt', encoding='ascii', newline='') as source:
        next(source)
        rows = [r for r in csv.DictReader(source, restkey='extra')
                if r['Symbol'] == symbol and r['MsgType'] == 'Part_EOD' and r['PartId'] == 'NYSE']
    if not rows:
        return {'nyse_participant_open': None, 'nyse_participant_last': None, 'nyse_participant_report_time': None}
    last = max(rows, key=lambda row: (row['OutputTime'], int(row['SeqNum'])))
    if last['PrClsDate'].strip():
        raise ValueError(f'Stale NYSE reference date for {symbol} on {day}')
    return {'nyse_participant_open': last['OpenPrice'].strip('_'), 'nyse_participant_last': last['LastPrice'].strip('_'),
            'nyse_participant_report_time': last['OutputTime']}


def main():
    output = OUT / 'cta_terminal_snapshots'
    output.mkdir(exist_ok=True, parents=True)
    index, index_receipt = archive_index()
    groups = {}
    for day, symbol, _, _ in CASES:
        groups.setdefault(day, set()).add(symbol)

    def get_day(entry):
        text_day, symbols = entry
        day = date.fromisoformat(text_day)
        receipt, rows = audit_day(day, symbols, *index[day], output, False)
        return text_day, receipt, {row['source_symbol']: row for row in rows}

    with ThreadPoolExecutor(max_workers=3) as pool:
        completed = {day: (receipt, rows) for day, receipt, rows in pool.map(get_day, groups.items())}
    terms = json.loads(TERMS.read_text(encoding='utf-8'))
    term_lookup = {issue: term for term in terms for issue in (term['old_id'], term.get('successor_id'))}
    results = []
    for day, symbol, issue, label in CASES:
        receipt, rows = completed[day]
        term = term_lookup[issue]
        results.append(dict(rows[symbol], session_date=day, case=term['case'], issue_from_legal_source=issue,
                            role=label, legal_evidence=term['venue_source'],
                            identity_evidence=term.get('identity_source'), source_url=receipt['url'],
                            **nyse_participant(output, day, symbol)))

    jci = next(row for row in results if row['role'] == 'original_issue_cash_in_lieu_reference')
    dollars = Decimal(jci['nyse_participant_last'])
    assert dollars == Decimal(jci['cta_consolidated_close_raw'])
    gross_fraction = (Decimal('0.5700') * dollars).quantize(Decimal('0.0001'))
    gross_cash = gross_fraction + Decimal('572.9300')
    csv_path = OUT / 'cta_terminal_case_results.csv'
    with csv_path.open('w', newline='', encoding='utf-8') as file:
        writer = csv.DictWriter(file, fieldnames=list(results[0]))
        writer.writeheader()
        writer.writerows(results)
    summary = {
        'checked_at_utc': datetime.now(timezone.utc).isoformat(), 'index': index_receipt,
        'code_sha256': file_sha256(Path(__file__)), 'legal_terms_sha256': file_sha256(TERMS),
        'table_sha256': file_sha256(csv_path), 'status': 'executed', 'dates': len(groups),
        'sources': {day: {'url': INDEX + index[date.fromisoformat(day)][0], 'sha256': receipt['sha256']}
                    for day, (receipt, _) in completed.items()},
        'JCI_cash_in_lieu': {'nyse_participant_and_cta_consolidated_close_2016_09_01_usd': str(dollars),
                             'fraction_on_100_shares': '0.5700', 'gross_reference_fraction_usd': str(gross_fraction),
                             'gross_reference_cash_usd': str(gross_cash),
                             'account_timestamp_supported': False,
                             'terms_url': 'https://www.sec.gov/Archives/edgar/data/53669/000104746916014187/a2229114zdefm14a.htm'},
        'limits': ['CTA summarizes on ticker, so issuer legal evidence supplies the issue mapping.',
                   '2016 and early 2017 archive format has no explicit primary market field.',
                   'Missing summary does not establish a halt in isolation.'],
    }
    (OUT / 'cta_terminal_case_receipt.json').write_text(json.dumps(summary, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(summary, indent=2), flush=True)


if __name__ == '__main__':
    main()

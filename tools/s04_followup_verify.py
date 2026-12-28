"""Independently verify S04 counts, archive date joins, and selected PDF rows."""

import csv
from datetime import date, datetime
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import re

import fitz
import pandas as pd
import requests


ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / 'research/stages/s04/followup'
ARCHIVES = {
    'nyse_daily_taq': 'https://ftp.nyse.com/Historical%20Data%20Samples/DAILY%20TAQ/',
    'nyse_alerts': 'https://ftp.nyse.com/Historical%20Data%20Samples/TAQ%20NYSE%20ALERTS/',
    'nasdaq_itch': 'https://emi.nasdaq.com/ITCH/Nasdaq%20ITCH/',
}


def archive_sample_names(text):
    links = re.findall(r'href="([^"]+)"', text, flags=re.I)
    names = {link.rsplit('/', 1)[-1] for link in links}
    recognized = {}
    for name in names:
        standard = re.fullmatch(r'EQY_US_.*_(20[0-9]{6})\.(?:gz|txt|xls|xml)', name)
        nasdaq = re.fullmatch(r'([01][0-9][0-3][0-9]20[0-9]{2})\.NASDAQ_ITCH50\.gz', name)
        nasdaq_legacy = re.fullmatch(r'S([01][0-9][0-3][0-9][0-9]{2})-v50\.txt\.gz', name)
        if standard:
            recognized[name] = datetime.strptime(standard[1], '%Y%m%d').date()
        elif nasdaq:
            recognized[name] = datetime.strptime(nasdaq[1], '%m%d%Y').date()
        elif nasdaq_legacy:
            recognized[name] = datetime.strptime(nasdaq_legacy[1], '%m%d%y').date()
    return recognized


def inspect_pdf(session, symbol, expected):
    url = f'https://documents.bvl.com.pe/pubdif/boldia/{session.replace("-", "")}.pdf'
    response = requests.get(url, timeout=20)
    response.raise_for_status()
    with fitz.open(stream=response.content, filetype='pdf') as document:
        coordinates = []
        for page in document:
            words = page.get_text('words')
            for box in words:
                if box[4] == symbol:
                    across = [word for word in words if abs(box[1] - word[1]) < 1.2]
                    text = [word[4] for word in sorted(across, key=lambda word: word[0])]
                    if expected in text:
                        coordinates.append({'page': page.number + 1, 'fields': text})
    assert coordinates, (session, symbol, expected)
    return {'session': session, 'symbol': symbol, 'price_text': expected, 'url': url,
            'sha256': sha256(response.content).hexdigest(), 'rows': coordinates}


def main():
    run = json.loads((OUT / 'result.json').read_text(encoding='utf-8'))
    for filename, expected in run['input_sha256'].items():
        assert sha256((ROOT / filename).read_bytes()).hexdigest() == expected, filename
    quotes = pd.read_csv(OUT / 'quote_matches.csv', dtype=str, keep_default_na=False)
    selected = quotes[quotes['reconciled_open_to_cent'].eq('True')]
    assert not selected[['session', 'security_id']].duplicated().any()
    assert (selected['isin'].str.slice(2, -1) == selected['security_id'].str.slice(6)).all()
    assert (selected['signal_date'] == selected['previous_day']).all()
    for row in selected.itertuples(index=False):
        assert abs(Decimal(row.open) - Decimal(row.candidate_open_usd)) <= Decimal('0.01')
    assert (len(selected), selected['security_id'].nunique(), selected['session'].nunique()) == (1242, 44, 102)
    with (OUT / 'halt_matches.csv').open(encoding='utf-8', newline='') as file:
        matches = list(csv.DictReader(file))
    unfinished = [row for row in matches if row['opening_relation_ET'] == 'unresolved_resume']
    assert len(unfinished) == 28
    assert {row['Symbol'] for row in unfinished} == {'BIIB', 'TMUS'}
    assert all(not row['Resume Date'] and int(row['finra_reported_regular_hours_volume']) > 0
               for row in unfinished)
    assert [(row['Symbol'], row['Halt Time']) for row in matches if row['Halt Date'] == row['session']] == [
        ('TTWO', '16:00:52')]
    confirmed = run['population']['strictly_admitted_new_keys']
    assert confirmed == 0 and selected['day_reported_open_only'].eq('True').all()
    scheduled = pd.read_parquet(ROOT / 'research/stage_close/s04_causal/next_open_diagnostics.parquet',
                                columns=['next_scheduled_session'])
    schedule = set(scheduled['next_scheduled_session'].dt.date)
    observed = {}
    for label, url in ARCHIVES.items():
        response = requests.get(url, timeout=20)
        response.raise_for_status()
        development = {name: day for name, day in archive_sample_names(response.text).items()
                       if date(2010, 7, 30) <= day <= date(2021, 12, 31)}
        assert not (set(development.values()) & schedule)
        observed[label] = {'url': url, 'index_sha256': sha256(response.content).hexdigest(),
                           'sample_files': sorted(development), 'intersecting_development_dates': []}
    assert len(observed['nasdaq_itch']['sample_files']) == 10
    sample_rows = [inspect_pdf('2010-08-02', 'AMZN', '119.15'), inspect_pdf('2020-12-01', 'FDX', '227.0099')]
    for item in sample_rows:
        expected = quotes.loc[quotes.session.eq(item['session']) & quotes.symbol.eq(item['symbol']),
                              'source_sha256'].to_list()
        assert expected == [item['sha256']], item
    result = {'status': 'passed', 'archive_sample_indexes': observed, 'primary_pdf_rows': sample_rows,
              'cent_reconciliation_keys_independently_checked': len(selected),
              'missing_resume_checks': len(unfinished), 'new_strict_admissions': confirmed}
    (OUT / 'verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2) + '\n',
                                           encoding='utf-8')


if __name__ == '__main__':
    main()

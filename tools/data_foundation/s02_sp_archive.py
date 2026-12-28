"""Replay additional early S02 admission using contemporaneously archived S&P lists."""

from datetime import datetime, timezone
from pathlib import Path
import json
import re
import sys
from urllib.request import Request, urlopen

import pandas as pd

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/data_foundation/s02'
WORK = ROOT / '.research_work/long_history/data_foundation_s02'
RAW = WORK / 'sp_vintage'
REPLAY = ROOT / 'tools/s02_secondpass'
sys.path.insert(0, str(REPLAY))

from dec2004 import ETRADE, name_key, originals, parse_fund
from replay import build_signal, digest, frozen, issue_key, label_paths, read_json, read_reports, verify_prefix


def fetch(url):
    request = Request(url, headers={'User-Agent': 'Public research archive verification'})
    with urlopen(request, timeout=30) as response:
        return response.read()


def source_copies(config):
    base = f'https://raw.githubusercontent.com/dfjmax/index-constituents/{config["source_checkpoint"]}/data/sp500/'
    manifest = RAW / 'upstream_manifest.json'
    RAW.mkdir(exist_ok=True, parents=True)
    if not manifest.exists():
        manifest.write_bytes(fetch(base + 'manifest.json'))
    inventory = {x['file']: x for x in read_json(manifest)['files']}
    receipts = []
    for name in config['sp_archive_files']:
        source = inventory[name]
        archive_url = f'https://web.archive.org/web/{source["wayback_timestamp"]}id_/{source["source_url"]}'
        path = RAW / name
        if not path.exists():
            path.write_bytes(fetch(archive_url))
        if digest(path) != source['sha256'] or path.stat().st_size != source['bytes']:
            raise ValueError(f'Unexpected archived copy: {name}')
        receipts.append(source | {'archive_url': archive_url, 'catalog_url': base + 'manifest.json'})
    return receipts


def workbook_rows(path):
    frame = pd.read_excel(path, header=None, sheet_name=0, engine='xlrd')
    marker = frame.iloc[:5, 0].dropna().astype(str)
    dates = re.findall(r'\b(?:\d{1,2}/\d{1,2}/\d{2,4}|[A-Z][a-z]+\s+\d{1,2},\s*\d{4})\b', ' '.join(marker))
    if len(dates) != 1:
        raise ValueError(f'Missing exact observation date in {path.name}: {marker.tolist()}')
    date = pd.Timestamp(dates[0])
    header = frame.index[frame[0].eq('Ticker') & frame[1].isin(['Stock_Name', 'Company Name'])].item()
    return date, frame.loc[header + 1:, [0, 1]].set_axis(['ticker', 'issuer_name'], axis=1)


def observations(receipt):
    path = RAW / receipt['file']
    captured = pd.to_datetime(receipt['wayback_timestamp'], format='%Y%m%d%H%M%S', utc=True)
    if receipt['kind'] == 'tsv':
        observed = pd.to_datetime(path.name.split('_')[1], format='%Y%m%d')
        frame = pd.read_csv(path, sep='\t', encoding='latin1', usecols=['Symbol', 'Company']).rename(
            columns={'Symbol': 'ticker', 'Company': 'issuer_name'})
    else:
        observed, frame = workbook_rows(path)
    observed_close = (observed + pd.Timedelta(days=1)).tz_localize('America/New_York').tz_convert('UTC')
    frame = frame.dropna().astype(str).apply(lambda col: col.str.strip())
    frame = frame.loc[frame.ticker.str.fullmatch(r'[A-Z][A-Z0-9.\-/]{0,9}')].copy()
    assert 480 <= len(frame) <= 510 and frame.ticker.is_unique, receipt['file']
    receipt.update(observed_at=observed.date().isoformat(), symbols=len(frame))
    frame['line_no'] = frame.index + (2 if receipt['kind'] == 'tsv' else 1)
    return frame.assign(report_date=observed, available_at_utc=max(captured, observed_close),
                        accession='SP-WAYBACK-' + receipt['wayback_timestamp'])


def replay(start, end, reports, fund, aliases, calendar, quotes, providers, settings):
    signals = calendar.loc[start:end].query('is_month_end').index
    panels = []
    for signal in signals:
        panel = build_signal(signal, reports, fund, aliases, calendar, quotes, providers, settings)
        verify_prefix(signal, panel, reports, fund, aliases, calendar, quotes, providers, settings)
        panels.append(panel)
    panel = pd.concat(panels, ignore_index=True)
    admitted = panel.query('analytical_eligible').copy()
    labels = label_paths(admitted, reports, calendar, quotes)
    dates = fund[['accession', 'report_date']].drop_duplicates().rename(
        columns={'accession': 'membership_accession', 'report_date': 'membership_report_date'})
    admitted = admitted.merge(dates, how='left', on='membership_accession', validate='many_to_one')
    admitted['anchor_count'] = admitted.anchor_dates.str.count(r'\|') + 1
    return admitted, labels, panel.groupby(['signal_date', 'status']).size().rename('rows').reset_index()


def main():
    start_time = datetime.now(timezone.utc).isoformat()
    config = json.loads((OUT / 'protocol.json').read_text(encoding='utf-8-sig'))
    receipts = source_copies(config)
    aliases = pd.concat([observations(source) for source in receipts], ignore_index=True)
    aliases['ticker_key'] = aliases.ticker.map(frozen.symbol_key)
    aliases['issuer_key'] = aliases.issuer_name.map(issue_key)
    sources = ROOT / 'research/stages/s02/followup/source_manifest.json'
    reports, fund, _, fund_hashes = read_reports(read_json(sources), '2004-12-31')
    for frame in (reports, fund):
        frame['issuer_key'] = frame.issuer_name.map(issue_key)
    reports['ticker_key'] = reports.ticker.map(frozen.symbol_key, na_action='ignore')
    calendar = frozen.load_calendar().loc[:'2005-01-31']
    settings = frozen.load_json('protocol.json')
    symbols = pd.concat([aliases, reports.loc[reports.ticker.notna()]], ignore_index=True)
    quotes, providers = frozen.load_quotes(calendar, symbols, settings)
    early_start = config['sp_archive_replay_start']
    primary = replay(early_start, '2004-11-30', reports, fund, aliases, calendar, quotes, providers, settings)
    alternate, alternate_receipt = parse_fund(originals())
    alt_fund = pd.concat([fund.loc[fund.report_date.lt(alternate.report_date.iat[0])], alternate], ignore_index=True)
    for frame in (reports, alt_fund, aliases):
        frame['issuer_key'] = frame.issuer_name.map(name_key)
    december = config['sp_archive_replay_end']
    alternate_existing = replay(december, december, reports, alt_fund, reports.loc[reports.ticker.notna()],
                                calendar, quotes, providers, settings)
    alternate_archive = replay(december, december, reports, alt_fund, aliases, calendar, quotes, providers, settings)
    result = {}
    for name, (admission, labels, dispositions) in (
        ('sp_index_archive', primary), ('etrade_13f', alternate_existing), ('etrade_sp_index_archive', alternate_archive)
    ):
        assert admission.membership_accession.eq(ETRADE['accession']).all() if name.startswith('etrade') else True
        admission.to_parquet(WORK / f'{name}_admission.parquet', index=False)
        labels.to_parquet(WORK / f'{name}_outcomes.parquet', index=False)
        dispositions.to_csv(OUT / f'{name}_dispositions.csv', index=False)
        result[name] = {
            'admitted': len(admission), 'minimum': int(admission.groupby('signal_date').size().min()),
            'maximum': int(admission.groupby('signal_date').size().max()),
            'prefix_and_future_mutation_checks': dispositions.signal_date.nunique(),
        }
    known_inputs = [OUT / 'protocol.json', RAW / 'upstream_manifest.json', sources, frozen.SESSIONS, frozen.ARCHIVE,
                    frozen.NONTRADE, Path(__file__), REPLAY / 'replay.py', REPLAY / 'dec2004.py',
                    ROOT / 'tools/s02_followup/audit_13f.py']
    output_files = list(WORK.glob('*_admission.parquet')) + list(WORK.glob('*_outcomes.parquet'))
    output_files.extend(OUT.glob('*_dispositions.csv'))
    payload = {'started_at': start_time, 'ended_at': datetime.now(timezone.utc).isoformat(),
               'source_receipts': receipts, 'alternate_cohort': alternate_receipt,
               'inputs': {p.relative_to(ROOT).as_posix(): digest(p) for p in known_inputs} | fund_hashes,
               'outputs': {p.relative_to(ROOT).as_posix(): digest(p) for p in sorted(output_files)},
               'metrics': result}
    (OUT / 'sp_archive_run.json').write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(result, indent=2))


if __name__ == '__main__':
    main()

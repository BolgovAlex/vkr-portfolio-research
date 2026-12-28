"""Measure the December 2004 gap under an alternate disclosed index-fund cohort."""

from datetime import datetime, timezone
import json
import re

import numpy as np
import pandas as pd

from collect_prospectus import ARCHIVES, OUT, RAW, ROOT, download, json_file
from replay import build_signal, digest, frozen, issue_key, label_paths, read_json, read_reports, verify_prefix
from parse_filings import metadata, parse_proxy


ETRADE = {'accession': '0001193125-04-147289', 'form': 'N-CSRS', 'report_date': '2004-06-30',
          'filing_date': '2004-08-26', 'accepted_at_utc': '2004-08-26T20:03:50Z'}
POSITION = re.compile(r'^\s*(\S.*?)\s{2,}(\d[\d,]*)\s+\$?\s*(\d[\d,]*)[*#+]*\s*$')


def name_key(name):
    return issue_key(re.sub(r'\s+\(The\)$', '', name, flags=re.I))


def originals():
    files = [
        ('etrade_20040630.txt', 'edgar/data/1073005/000119312504147289/dncsrs.txt',
         '95f825b6100f39e732a78d5bcd9b57741a0b0ab8a176f834bfcbd79d50c8c311'),
        ('etrade_20040630_submission.txt', 'edgar/data/1073005/0001193125-04-147289.txt',
         '83f9e51e91c8faa64304825df4b772eae87db437d03dbef478c4c1c3f68afd01'),
    ]
    receipts = []
    RAW.mkdir(exist_ok=True, parents=True)
    for leaf, url, checksum in files:
        result = download(ARCHIVES + url, RAW / leaf)
        assert result.get('sha256') == checksum, result
        receipts.append(result)
    return receipts


def parse_fund(receipts):
    submission = (ROOT / receipts[1]['file']).read_text(encoding='latin1')
    for fragment in ('<ACCEPTANCE-DATETIME>20040826160350', 'CENTRAL INDEX KEY:\t\t\t0001073005',
                     'CONFORMED PERIOD OF REPORT:\t20040630', 'FILED AS OF DATE:\t\t20040826'):
        assert fragment in submission
    lines = (ROOT / receipts[0]['file']).read_text(encoding='latin1').splitlines()
    start = lines.index('E*TRADE S&P 500 INDEX FUND')
    assert lines[start + 1] == 'SCHEDULE OF INVESTMENTS'
    assert lines[start + 2] == 'June 30, 2004 (Unaudited)'
    end = next(i for i in range(start, len(lines)) if lines[i].startswith('Total Common Stocks'))
    total = int(lines[end].split()[-1].replace(',', ''))
    positions = []
    for i in range(start, end):
        matched = POSITION.fullmatch(lines[i])
        if matched:
            name, shares, value = matched.groups()
            positions.append(metadata(ETRADE) | {'issuer_name': name, 'shares': int(shares.replace(',', '')),
                                                  'value_usd': int(value.replace(',', '')), 'text_line': i + 1})
    fund = pd.DataFrame(positions)
    assert fund.value_usd.sum() == total, (len(fund), fund.value_usd.sum(), total)
    assert len(fund) >= 480
    fund['issuer_key'] = fund.issuer_name.map(name_key)
    assert fund.issuer_key.is_unique
    fund['price_usd'] = fund.value_usd / fund.shares
    return fund, {'positions': len(fund), 'printed_common_stock_total_usd': total,
                  'closing_valuation_line': end + 1, 'sources': receipts}


def run():
    started = datetime.now(timezone.utc).isoformat()
    config = read_json(OUT / 'dec2004_protocol.json')
    report, evidence = parse_fund(originals())
    sources = ROOT / 'research/stages/s02/followup/source_manifest.json'
    reports, fund, _, fund_hashes = read_reports(read_json(sources), config['path_end'])
    # No later holdings can replace the alternate cohort. Earlier SPY holdings supply only price anchors.
    fund = pd.concat([fund.loc[fund.report_date.lt(report.report_date.iat[0])], report], ignore_index=True)
    for frame in (reports, fund):
        frame['issuer_key'] = frame.issuer_name.map(name_key)
    reports['ticker_key'] = reports.ticker.map(frozen.symbol_key, na_action='ignore')
    symbols_13f = reports.loc[reports.ticker.notna()].copy()
    proxy_ref = frozen.load_json('historical_source_manifest.json')['vanguard_500_proxy'][0]
    proxy = pd.DataFrame(parse_proxy(proxy_ref))
    proxy['issuer_key'] = proxy.issuer_name.map(name_key)
    proxy['ticker_key'] = proxy.ticker.map(frozen.symbol_key)
    proxy['report_date'] = proxy.meeting_date
    proxy['line_no'] = np.arange(1, len(proxy) + 1)
    # Reject the known N-PX observations whose CUSIP conflicts with the 13F mapping by exact name.
    signal = pd.Timestamp(config['signal_date'])
    calendar = frozen.load_calendar().loc[:config['path_end']]
    settings = frozen.load_json('protocol.json')
    at = calendar.at[signal, 'signal_at_utc']
    window = pd.Timedelta(days=settings['fresh_proxy_max_age_days_from_publication'])
    known = reports.loc[reports.available_at_utc.le(at) & reports.report_date.ge(signal - window)]
    paired = proxy.merge(known[['issuer_key', 'cusip']].drop_duplicates(), on=['issuer_key', 'cusip'], how='inner')
    alias = pd.concat([symbols_13f, paired], ignore_index=True)
    quotes, providers = frozen.load_quotes(calendar, alias, settings)
    results = {}
    selected = {}
    output_dir = OUT / 'dec2004'
    output_dir.mkdir(exist_ok=True)
    for kind, symbols in (('13f_only', symbols_13f), ('13f_and_npx', alias)):
        panel = build_signal(signal, reports, fund, symbols, calendar, quotes, providers, settings)
        verify_prefix(signal, panel, reports, fund, symbols, calendar, quotes, providers, settings)
        assert len(panel) == evidence['positions'] and panel.membership_accession.eq(ETRADE['accession']).all()
        accepted = panel.loc[panel.analytical_eligible].copy()
        assert accepted.security_id.is_unique and accepted.provider_ticker.is_unique
        assert (accepted.membership_available_at_utc < accepted.signal_at_utc).all()
        assert (accepted.ticker_available_at_utc < accepted.signal_at_utc).all()
        assert (accepted.cusip_available_at_utc < accepted.signal_at_utc).all()
        for row in accepted.itertuples(index=False):
            nominal = np.array([float(item) for item in row.anchor_nominal_prices.split('|')])
            anchor_dates = pd.to_datetime(row.anchor_dates.split('|'))
            scales = quotes['close'].loc[anchor_dates, row.provider_ticker].to_numpy() / nominal
            assert np.max(np.abs(scales / scales[0] - 1)) <= settings['matching_relative_tolerance']
            assert len(anchor_dates) >= 2 and min(anchor_dates) <= row.first_warmup_bar
            warmup = quotes['adj_close'].loc[row.first_warmup_bar:signal, row.provider_ticker]
            assert len(warmup) == 253 and np.isfinite(warmup).all()
        labels = label_paths(accepted, reports, calendar, quotes)
        assert labels.label_end_date.eq(pd.Timestamp(config['path_end'])).all()
        fields = ['signal_date', 'security_id', 'issuer_name', 'ticker', 'provider_ticker', 'ticker_accession',
                  'cusip_accession', 'first_warmup_bar', 'anchor_accessions', 'anchor_dates', 'anchor_nominal_prices']
        selected[kind] = accepted[fields].merge(labels, on=['signal_date', 'security_id', 'provider_ticker'])
        selected[kind].to_csv(output_dir / f'{kind}_admissions.csv', index=False)
        panel.groupby('status').size().to_csv(output_dir / f'{kind}_dispositions.csv', header=['rows'])
        results[kind] = {'admitted': len(accepted), 'observed_conditional_proxies': int(labels.provider_adjusted_return_proxy.notna().sum()),
                         'unknown_proxies': int(labels.provider_adjusted_return_proxy.isna().sum()),
                         'prefix_and_future_mutation_replay': True, 'anchor_and_warmup_checks': len(accepted)}
    comparison = ['security_id', 'provider_ticker', 'provider_adjusted_return_proxy', 'status']
    results['same_keys_series_and_outcomes'] = selected['13f_only'][comparison].equals(selected['13f_and_npx'][comparison])
    json_file(output_dir / 'fund_sources.json', evidence | {'vanguard_npx': proxy_ref, 'npx_observations_exact_13f_cusip': len(paired)})
    sources_to_hash = [sources, frozen.ARCHIVE, frozen.SESSIONS, frozen.NONTRADE, OUT / 'dec2004_protocol.json',
                       frozen.OUT / 'historical_source_manifest.json', frozen.OUT / 'protocol.json',
                       ROOT / 'tools/s02_secondpass/replay.py', ROOT / 'tools/s02_followup/audit_13f.py']
    template = read_json(ROOT / 'research/contracts/experiment_template.json')
    template.update(run_id='s02-etrade-alternate-dec2004-run1', status='completed_analytical_sensitivity',
                    question_id='S02', protocol_id=config['id'], reason_for_run=config['purpose'], stage='development',
                    started_at=started, ended_at=datetime.now(timezone.utc).isoformat(), configuration=config,
                    data_period={'start': config['signal_date'], 'end': config['path_end']},
                    code_version_or_hash=digest(ROOT / 'tools/s02_secondpass/dec2004.py'),
                    input_hashes={item.relative_to(ROOT).as_posix(): digest(item) for item in sources_to_hash} | fund_hashes,
                    outputs={file.relative_to(ROOT).as_posix(): digest(file) for file in
                             sorted(output_dir.glob('*.csv')) + [output_dir / 'fund_sources.json']},
                    metrics=results)
    json_file(output_dir / 'run.json', template)
    print(json.dumps(results, indent=2))


if __name__ == '__main__':
    run()

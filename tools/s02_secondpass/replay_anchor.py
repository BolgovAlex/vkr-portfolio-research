"""Reconcile the 1998 SPY anchor and isolate its incremental effect on early S02."""

from collections import Counter
from datetime import datetime, timezone
from importlib.metadata import version
import json
import re

import exchange_calendars as xcals
import pandas as pd
from pandas.testing import assert_frame_equal

from collect_prospectus import ARCHIVES, LOCAL, OUT, RAW, ROOT, download, json_file
from replay import KEYS, build_signal, digest, issue_key, frozen, label_paths, read_json, read_reports, verify_prefix
from audit import extract_early_schedule
from parse_filings import metadata


ANCHOR = {'accession': '0000950135-98-006321', 'report_date': '1998-09-30', 'form': 'N-30D',
          'filing_date': '1998-12-21', 'accepted_at_utc': '1998-12-21T18:31:00Z',
          'sha256': '3f37faab316adc7498a1a28bd65ede796692d567e05a0169d11840b2118c6048'}
REPRINT = {'accession': '0000950130-99-000390',
           'sha256': 'cb15d4cf98e3e71f7150a47aeea5d9b2e7436ec6dc82b81c833a627ca4358d4a'}


def original(record):
    RAW.mkdir(exist_ok=True, parents=True)
    name = f'{record["accession"]}.txt'
    outcome = download(f'{ARCHIVES}edgar/data/884394/{name}', RAW / name)
    assert outcome.get('sha256') == record['sha256'], outcome
    return record | outcome


def reconcile_anchor():
    original_report = original(ANCHOR)
    masters = read_json(OUT / 'source_manifest.json')['indices']
    receipt = next(row for row in masters if row['file'].endswith('1998_QTR4_master.idx'))
    master = ROOT / receipt['file']
    assert digest(master) == receipt['sha256']
    index_row = '884394|SPDR TRUST SERIES 1|N-30D|1998-12-21|edgar/data/884394/0000950135-98-006321.txt'
    assert index_row in master.read_text(encoding='latin1')
    raw = (ROOT / original_report['file']).read_text(encoding='latin1')
    for header in ('<ACCEPTANCE-DATETIME>19981221133100', 'CONFORMED PERIOD OF REPORT:\t19980930',
                   'FILED AS OF DATE:\t\t19981221', 'CENTRAL INDEX KEY:\t\t\t0000884394'):
        assert header in raw
    rows, quality = extract_early_schedule(original_report)
    assert quality['reconciled_rows'] == 502 and quality['reconciled_value_usd'] == 8_052_798_893
    reprint = original(REPRINT)
    republished = (ROOT / reprint['file']).read_text(encoding='latin1')
    heading = re.search(r'^Common Stocks\s+Shares\s+Value\s*$', republished, re.I | re.M)
    assert heading is not None
    end = re.search(r'^Total Investments.*$', republished[heading.end():], re.I | re.M)
    assert end is not None and '8,052,798,893' in end[0]
    block = republished[heading.end():heading.end() + end.start()]
    raw_typo = 'Unicom Corp. ..........................................   206,185    7,706,1. 64'
    assert block.count(raw_typo) == 1
    block = block.replace(raw_typo, raw_typo.replace('7,706,1. 64', '7,706,164'))
    raw_pairs = re.findall(r'^[ \t]*(?!September)[A-Z0-9][^\n]*?[ \t]+(\d[\d,]*)[ \t]+\$?[ \t]*(\d[\d,]*)[ \t]*$',
                           block, re.I | re.M)
    pairs = Counter(tuple(int(value.replace(',', '')) for value in pair) for pair in raw_pairs)
    expected = Counter((row['shares'], row['value_usd']) for row in rows)
    matched = sum((pairs & expected).values())
    assert pairs == expected, (len(pairs), len(expected), expected - pairs, pairs - expected)
    frame = pd.DataFrame(row | metadata(original_report) for row in rows)
    frame['issuer_key'] = frame.issuer_name.map(issue_key)
    frame['price_usd'] = frame.value_usd / frame.shares
    assert frame.issuer_key.is_unique
    sources = {'anchor': original_report, 'index': receipt, 'reprint': reprint, 'quality': quality,
               'matching_quantity_valuation_pairs_in_reprint': matched,
               'reprint_unicom_raw_line': raw_typo}
    return frame, sources


def rebuild():
    started = datetime.now(timezone.utc).isoformat()
    protocol = read_json(OUT / 'pass2_protocol.json')
    pass1 = read_json(OUT / 'pass1/run.json')
    assert digest(ROOT / 'tools/s02_secondpass/replay.py') == pass1['code_version_or_hash']
    for name, checksum in (pass1['input_hashes'] | pass1['outputs']).items():
        assert digest(ROOT / name) == checksum, name
    report, sources = reconcile_anchor()
    config = pass1['configuration']
    old_admission = pd.read_parquet(LOCAL / 'pass1_admission.parquet')
    old_outcomes = pd.read_parquet(LOCAL / 'pass1_outcomes.parquet')
    alias = pd.read_parquet(LOCAL / 'pass1_aliases.parquet')
    reports, fund, _, _ = read_reports(read_json(ROOT / 'research/stages/s02/followup/source_manifest.json'), config['path_end'])
    for frame in (reports, fund):
        frame['issuer_key'] = frame.issuer_name.map(issue_key)
    reports['ticker_key'] = reports.ticker.map(frozen.symbol_key, na_action='ignore')
    fund = pd.concat([fund, report], ignore_index=True)
    core = frozen.load_calendar().loc[:config['path_end']]
    anchor_day = pd.Timestamp(ANCHOR['report_date'])
    xnys = xcals.get_calendar('XNYS', start='1998-09-29', end=config['path_end'])
    assert xnys.is_session(anchor_day)
    assert core.index.equals(xnys.sessions_in_range(core.index[0], core.index[-1]))
    calendar = core.reindex(core.index.insert(0, anchor_day))
    calendar.at[anchor_day, 'is_month_end'] = False
    calendar['is_month_end'] = calendar.is_month_end.astype(bool)
    settings = frozen.load_json('protocol.json')
    quotes, providers = frozen.load_quotes(calendar, alias, settings)
    coverage = pd.read_csv(OUT / 'pass1/coverage.csv', parse_dates=['signal_date']).set_index('signal_date')
    rows = []
    for signal in coverage.index:
        item = build_signal(signal, reports, fund, alias, calendar, quotes, providers, settings)
        verify_prefix(signal, item, reports, fund, alias, calendar, quotes, providers, settings)
        rows.append(item)
    panel = pd.concat(rows, ignore_index=True)
    admission = panel.loc[panel.analytical_eligible].copy()
    assert admission.first_warmup_bar.ge(core.index[0]).all()
    assert admission.warmup_sessions.eq(253).all()
    assert not admission.duplicated(KEYS).any()
    check = old_admission.merge(admission, on=KEYS, how='left', indicator=True)
    assert check._merge.eq('both').all()
    columns = frozen.FEATURES + ['membership_accession', 'ticker_accession', 'cusip_accession',
                                'anchor_dates', 'anchor_nominal_prices', 'provider_ticker']
    assert_frame_equal(check[[name + '_x' for name in columns]].set_axis(columns, axis=1),
                       check[[name + '_y' for name in columns]].set_axis(columns, axis=1))
    incremental = admission.merge(old_admission[KEYS], on=KEYS, how='left', indicator=True).query('_merge == "left_only"')
    assert incremental.anchor_accessions.str.contains(ANCHOR['accession'], regex=False).all()
    prior = pd.read_parquet(ROOT / 'research/stages/s02/followup/local/early_admissions.parquet', columns=KEYS + ['analytical_eligible'],
                            filters=[('signal_date', '<=', coverage.index.max())]).query('analytical_eligible')
    incremental = incremental.drop(columns='_merge').merge(prior[KEYS], on=KEYS, how='left', indicator=True)
    all_outcomes = label_paths(admission, reports, calendar, quotes)
    matching_outcomes = old_outcomes.merge(all_outcomes, on=KEYS, how='left', indicator=True)
    assert matching_outcomes._merge.eq('both').all()
    assert matching_outcomes.status_x.equals(matching_outcomes.status_y)
    assert matching_outcomes.provider_adjusted_return_proxy_x.equals(matching_outcomes.provider_adjusted_return_proxy_y)
    additions = incremental.loc[incremental._merge.eq('left_only')].drop(columns='_merge')
    added_outcomes = all_outcomes.merge(additions[KEYS], on=KEYS)
    coverage['pass2_admissions'] = additions.groupby('signal_date').size().reindex(coverage.index, fill_value=0)
    coverage['pass2_observed_proxies'] = added_outcomes.provider_adjusted_return_proxy.notna().groupby(added_outcomes.signal_date).sum().reindex(coverage.index, fill_value=0)
    coverage['pass2_unknown_proxies'] = coverage.pass2_admissions - coverage.pass2_observed_proxies
    coverage['final_combined_admissions'] = coverage.combined_admissions + coverage.pass2_admissions
    result = OUT / 'pass2'
    result.mkdir(exist_ok=True)
    coverage.to_csv(result / 'coverage.csv')
    panel.groupby(['signal_date', 'status'], as_index=False).size().to_csv(result / 'dispositions.csv', index=False)
    json_file(result / 'anchor_sources.json', sources)
    additions.to_parquet(LOCAL / 'pass2_additions.parquet', index=False)
    added_outcomes.to_parquet(LOCAL / 'pass2_outcomes.parquet', index=False)
    starts = coverage.loc[coverage.final_combined_admissions.gt(0)].index
    assert len(starts) > 0
    metrics = {'signal_dates': len(coverage), 'prefix_checks': len(coverage), 'mutated_future_checks': len(coverage),
               'pass1_admissions_replayed_without_change': len(old_admission),
               'pass2_admissions_before_prior_deduplication': len(incremental), 'pass2_additions': len(additions),
               'pass2_observed_proxies': int(coverage.pass2_observed_proxies.sum()),
               'pass2_unknown_proxies': int(coverage.pass2_unknown_proxies.sum()),
               'pass2_newly_nonempty_dates': int((coverage.combined_admissions.eq(0) & coverage.pass2_admissions.gt(0)).sum()),
               'total_newly_nonempty_dates': int((coverage.prior_admissions.eq(0) & coverage.final_combined_admissions.gt(0)).sum()),
               'total_new_admissions': int((coverage.added_admissions + coverage.pass2_admissions).sum()),
               'both_passes_observed_proxies': int((coverage.new_observed_proxies + coverage.pass2_observed_proxies).sum()),
               'both_passes_unknown_proxies': int((coverage.new_unknown_proxies + coverage.pass2_unknown_proxies).sum()),
               'maximum_combined_admissions': int(coverage.final_combined_admissions.max()),
               'combined_passes_200': int(coverage.final_combined_admissions.ge(200).sum()),
               'first_nonempty_date': str(starts[0].date()), 'model_fits': 0}
    template = read_json(ROOT / 'research/contracts/experiment_template.json')
    files = [OUT / 'pass1/run.json', OUT / 'pass2_protocol.json', *(ROOT / sources[key]['file'] for key in ('index', 'anchor', 'reprint'))]
    outputs = [result / name for name in ('coverage.csv', 'dispositions.csv', 'anchor_sources.json')]
    outputs.extend(LOCAL / name for name in ('pass2_additions.parquet', 'pass2_outcomes.parquet'))
    template.update(run_id='s02-first-trust-ticker-bridge-pass2', status='completed_analytical_audit',
                    question_id='S02', protocol_id=protocol['id'], reason_for_run=protocol['purpose'], stage='development',
                    started_at=started, ended_at=datetime.now(timezone.utc).isoformat(), data_period=pass1['data_period'],
                    code_version_or_hash=digest(ROOT / 'tools/s02_secondpass/replay_anchor.py'), configuration=protocol,
                    runtime={'exchange_calendars': version('exchange-calendars')},
                    input_hashes={file.relative_to(ROOT).as_posix(): digest(file) for file in files},
                    outputs={file.relative_to(ROOT).as_posix(): digest(file) for file in outputs}, metrics=metrics)
    json_file(result / 'run.json', template)
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    rebuild()

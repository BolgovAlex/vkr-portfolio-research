"""Test whether the reconciled 1998 SPY valuation widens the earliest 13F maps."""

from datetime import datetime, timezone
import json
from pathlib import Path

import exchange_calendars as xcals
import pandas as pd

from s02_panel import OUT as RELEASE, checksum
from s02_sp_archive import ROOT, frozen, issue_key, read_json, read_reports, replay
from replay_anchor import ANCHOR, reconcile_anchor


OUT = ROOT / 'research/data_foundation/s02_diagnostics'


def run():
    start_time = datetime.now(timezone.utc).isoformat()
    start, end, path_end = '2000-01-01', '2000-09-30', '2000-10-31'
    sources = ROOT / 'research/stages/s02/followup/source_manifest.json'
    reports, fund, _, fund_hashes = read_reports(read_json(sources), end)
    anchor, evidence = reconcile_anchor()
    fund = pd.concat([fund, anchor], ignore_index=True)
    for frame in (reports, fund):
        frame['issuer_key'] = frame.issuer_name.map(issue_key)
    reports['ticker_key'] = reports.ticker.map(frozen.symbol_key, na_action='ignore')
    aliases = reports.loc[reports.ticker.notna()]
    sessions = frozen.load_calendar().loc[:path_end]
    old_anchor_day = pd.Timestamp(ANCHOR['report_date'])
    xnys = xcals.get_calendar('XNYS', start='1998-09-29', end=path_end)
    assert xnys.is_session(old_anchor_day) and sessions.index.equals(xnys.sessions_in_range(sessions.index[0], path_end))
    calendar = sessions.reindex(sessions.index.insert(0, old_anchor_day))
    calendar.at[old_anchor_day, 'is_month_end'] = False
    calendar['is_month_end'] = calendar.is_month_end.astype(bool)
    settings = frozen.load_json('protocol.json')
    quotes, providers = frozen.load_quotes(calendar, aliases, settings)
    admission, outcomes, dispositions = replay(start, end, reports, fund, aliases, calendar, quotes, providers, settings)
    release = RELEASE / 'admissions.parquet'
    existing = pd.read_parquet(release, columns=['signal_date', 'security_id', 'provider_ticker'])
    merged = admission.merge(existing, on=['signal_date', 'security_id'], how='left', suffixes=('', '_r1'),
                             validate='one_to_one', indicator=True)
    new = merged.loc[merged._merge.eq('left_only')]
    duplicates = merged.loc[merged._merge.eq('both')]
    assert duplicates.provider_ticker.eq(duplicates.provider_ticker_r1).all()
    dates = calendar.loc[start:end].query('is_month_end').index.rename('signal_date')
    report = pd.DataFrame(index=dates)
    for key, frame in {'r1_admissions': existing, 'standalone_13f_1998': admission, 'additional_keys': new}.items():
        report[key] = frame.groupby('signal_date').size().reindex(dates, fill_value=0)
    result = OUT / 'early_13f_1998_anchor_coverage.csv'
    OUT.mkdir(exist_ok=True, parents=True)
    report.to_csv(result)
    paths = [sources, release, frozen.SESSIONS, frozen.ARCHIVE, frozen.NONTRADE, Path(__file__)]
    payload = {
        'status': 'diagnostic_only', 'started_at': start_time, 'ended_at': datetime.now(timezone.utc).isoformat(),
        'rules': 'One exact name, unique current 13F symbol and CUSIP, two public price anchors and 253 clean closes.',
        'input_hashes': {p.relative_to(ROOT).as_posix(): checksum(p) for p in paths} | fund_hashes,
        'source_evidence': evidence, 'signal_start': start, 'signal_end': end, 'path_end': path_end,
        'seed': None, 'models_fitted': 0, 'outcomes': outcomes.status.value_counts().to_dict(),
        'standalone_keys': len(admission), 'additional_keys': len(new),
        'prefix_and_future_mutation_checks': dispositions.signal_date.nunique(),
        'output_sha256': checksum(result),
    }
    (OUT / 'early_13f_1998_anchor_run.json').write_text(json.dumps(payload, indent=2) + '\n', encoding='utf-8')
    print(report.to_string())


if __name__ == '__main__':
    run()

"""Replay early disclosed-SPY admissions with two pre-warmup SEC valuations."""

from datetime import datetime, timezone
from importlib.metadata import version
import json
from pathlib import Path
import re
import sys
from urllib.request import Request, urlopen

import exchange_calendars as xcals
import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s02/early_coverage_round2'
RAW = ROOT / '.research_work/early_round2_raw'
REPLAY = ROOT / 'tools/s02_secondpass'
sys.path.insert(0, str(REPLAY))

from replay import build_signal, digest, frozen, issue_key, read_json, read_reports, verify_prefix
from replay_anchor import reconcile_anchor


NUMBER = r'\d[\d,]*'
VANGUARD_LINE = re.compile(rf'^(?:- -)?( +)(\S.*?)\s{{2,}}({NUMBER})\s+\$?\s*({NUMBER})\s*$')
DREYFUS_LINE = re.compile(rf'^\s*({NUMBER})(?: +\([a-z]\))?\s{{2,}}(\S.*?)(?:\s{{3,}}(?:\$\s*)?({NUMBER}))?\s*$')
DREYFUS_CONTINUATION = re.compile(rf'^\s+(\S.*?)\s+\$?\s*({NUMBER})\s*$')
DREYFUS_NO_SHARES = re.compile(rf'^\s{{20,}}([A-Za-z].*?)\s{{3,}}(?:\$\s*)?({NUMBER})\s*$')
KEYS = ['signal_date', 'security_id']
BASE = ROOT / 'research/data_foundation/s02/admissions.parquet'
FOLLOW = ROOT / 'research/stages/s02/followup/source_manifest.json'
PROSPECTUSES = ROOT / '.research_work/long_history/s02_secondpass/pass1_aliases.parquet'
INDEX = ROOT / '.research_work/long_history/s02_secondpass/raw/1999_QTR1_master.idx'
FRENCH = ROOT / 'data/snapshot/data_audit/french_factors_daily_first_block.csv'


def integer(value):
    return int(value.replace(',', ''))


def vanguard_rows(lines):
    start = next(i for i, line in enumerate(lines) if line.startswith('COMMON STOCKS (99.4%)'))
    stop = lines.index('TOTAL COMMON STOCKS', start)
    for i in range(start + 1, stop):
        match = VANGUARD_LINE.fullmatch(lines[i])
        if match:
            indent, name, shares, value = match.groups()
            if len(indent) == 4 and not lines[i].startswith('- -'):
                previous = lines[i - 1].removeprefix('- -')
                assert previous.startswith('  ') and not VANGUARD_LINE.fullmatch(lines[i - 1]), (i, previous)
                name = previous.strip() + ' ' + name
            yield i + 1, name, integer(shares), 1000 * integer(value)


def dreyfus_rows(lines):
    start = next(i for i, line in enumerate(lines) if 'COMMON STOCKS--98.4%' in line)
    stop = next(i for i in range(start + 1, len(lines)) if lines[i].strip() == 'TOTAL COMMON STOCKS')
    continuations = set()
    for i in range(start + 1, stop):
        if i in continuations:
            continue
        match = DREYFUS_LINE.fullmatch(lines[i])
        if match:
            shares, name, value = match.groups()
            # Category subtotal rows contain only an amount.
            if not re.search(r'[A-Za-z]', name):
                continue
            if value is None:
                continuation = DREYFUS_CONTINUATION.fullmatch(lines[i + 2])
                assert not lines[i + 1].strip() and continuation, (i, lines[i:i + 3])
                assert DREYFUS_LINE.fullmatch(lines[i + 2]) is None
                continuations.add(i + 2)
                name += ' ' + continuation[1]
                value = continuation[2]
            quantity = integer(shares)
        elif missing_shares := DREYFUS_NO_SHARES.fullmatch(lines[i]):
            name, value = missing_shares.groups()
            quantity = None
        else:
            continue
        name = re.sub(r'(?:\s*\.\s+)+\.*\s*$', '', name).strip()
        yield i + 1, name, quantity, integer(value)


def read_valuation(record):
    index_content = INDEX.read_text(encoding='latin1')
    accession = record['accession']
    raw = RAW / f'{accession}.txt'
    if not raw.exists():
        RAW.mkdir(parents=True, exist_ok=True)
        request = Request(record['url'], headers={'User-Agent': 'Academic data reproduction research@openai.com'})
        with urlopen(request, timeout=30) as response:
            raw.write_bytes(response.read())
    assert digest(raw) == record['sha256'], raw
    assert record['index_row'] in index_content
    source = raw.read_text(encoding='latin1')
    assert re.search(rf'^CONFORMED PERIOD OF REPORT:\s*{record["report_date"].replace("-", "")}$', source, re.M)
    assert re.search(rf'^FILED AS OF DATE:\s*{record["filing_date"].replace("-", "")}$', source, re.M)
    envelope = pd.to_datetime(re.search(r'^<SEC-DOCUMENT>[^\n]*:\s*(\d{8})', source, re.M)[1], format='%Y%m%d')
    release = max(envelope, pd.Timestamp(record['filing_date']))
    cutoff = (release + pd.Timedelta(days=1)).tz_localize('America/New_York').tz_convert('UTC')
    table = vanguard_rows if record['parser'] == 'vanguard' else dreyfus_rows
    frame = pd.DataFrame(table(source.splitlines()), columns=['line_no', 'issuer_name', 'shares', 'value_usd'])
    assert len(frame) == record['stock_rows'], (accession, len(frame))
    total = int(frame.value_usd.sum())
    assert total == record['parsed_total_usd'], (accession, total)
    printed_total = f'{record["reported_total_usd"] // record["valuation_precision_usd"]:,}'
    assert re.search(rf'^.*\(cost [^\n]+\)[^\n]*{printed_total}\s*$', source, re.I | re.M), printed_total
    rounding_bound = len(frame) * record['valuation_precision_usd'] / 2
    assert abs(total - record['reported_total_usd']) <= rounding_bound
    frame['issuer_key'] = frame.issuer_name.map(issue_key)
    frame = frame.assign(accession=accession, report_date=pd.Timestamp(record['report_date']),
                         available_at_utc=cutoff, price_usd=frame.value_usd / frame.shares,
                         value_rounding_relative=record['valuation_precision_usd'] / (2 * frame.value_usd))
    return frame, record | {'available_at_utc': cutoff.isoformat(), 'bytes': raw.stat().st_size,
                             'file': raw.relative_to(ROOT).as_posix()}


def calendar_before_signals(start, end):
    core = frozen.load_calendar().loc[:end]
    xnys = xcals.get_calendar('XNYS', start=start, end=end)
    dates = xnys.sessions_in_range(start, end)
    assert core.index.equals(dates[dates >= core.index[0]])
    calendar = core.reindex(dates)
    calendar['is_month_end'] = calendar.is_month_end.eq(True)
    return calendar


def verified_valuations(record_list, spy, calendar, tolerance):
    tables, receipts = zip(*(read_valuation(record) for record in record_list))
    anchors = pd.concat(tables, ignore_index=True)
    for frame in tables:
        assert frame.value_usd.gt(0).all() and frame.shares.dropna().gt(0).all()
    valid = (anchors.shares.notna() & anchors.value_rounding_relative.le(tolerance) &
             ~anchors.duplicated(['accession', 'issuer_key'], keep=False))
    usable = anchors.loc[valid].copy()
    # The legacy anchor matcher values a weekend statement at the preceding session.
    anchors['valuation_session'] = calendar.index.asof_locs(
        anchors.report_date, np.ones(len(calendar), dtype=bool))
    anchors['valuation_session'] = calendar.index[anchors.valuation_session]
    anchors['usable_price_anchor'] = valid
    assert usable.report_date.max() < pd.Timestamp('1999-09-30')
    assert spy.accession.isin(usable.accession).sum() == 0
    return pd.concat([spy, usable], ignore_index=True), anchors, receipts


def run_paths(calendar, reports, spy, augmented, aliases, quotes, providers, settings, signals):
    variants = {
        '13f_spy': (spy, aliases['13f']), 'prospectus_spy': (spy, aliases['prospectus']),
        '13f_added_anchors': (augmented, aliases['13f']),
        'prospectus_added_anchors': (augmented, aliases['prospectus']),
    }
    tables = []
    for signal in signals:
        for name, (fund, ticker_source) in variants.items():
            panel = build_signal(signal, reports, fund, ticker_source, calendar, quotes, providers, settings)
            verify_prefix(signal, panel, reports, fund, ticker_source, calendar, quotes, providers, settings)
            known_spy = spy.loc[spy.available_at_utc.le(calendar.at[signal, 'signal_at_utc'])]
            expected = known_spy.loc[known_spy.report_date.eq(known_spy.report_date.max())]
            assert set(panel.membership_accession) == set(expected.accession)
            tables.append(panel.assign(path=name))
    return pd.concat(tables, ignore_index=True)


def unique_additions(panel, baseline):
    admissible = panel.loc[panel.analytical_eligible]
    admitted = admissible.drop_duplicates(KEYS + ['provider_ticker', 'ticker_key', 'issuer_key'])
    combined = pd.concat([baseline, admitted], ignore_index=True)
    conflicts = combined.groupby(KEYS).provider_ticker.transform('nunique').gt(1)
    conflicts |= combined.groupby(['signal_date', 'provider_ticker']).security_id.transform('nunique').gt(1)
    conflicts |= combined.groupby(['signal_date', 'ticker_key']).security_id.transform('nunique').gt(1)
    conflicts |= combined.groupby(['signal_date', 'issuer_key']).security_id.transform('nunique').gt(1)
    conflict_keys = combined.loc[conflicts, KEYS].drop_duplicates()
    accepted = admitted.merge(baseline[KEYS], on=KEYS, how='left', indicator=True, validate='many_to_one')
    accepted = accepted.loc[accepted._merge.eq('left_only')].drop(columns='_merge')
    accepted = accepted.merge(conflict_keys, on=KEYS, how='left', indicator=True, validate='many_to_one')
    accepted = accepted.loc[accepted._merge.eq('left_only')].drop(columns='_merge').drop_duplicates(KEYS)
    assert not accepted.duplicated(['signal_date', 'provider_ticker']).any()
    return accepted, conflict_keys


def verify_features(admissions, calendar, quotes, history):
    for row in admissions.itertuples(index=False):
        window = calendar.index[calendar.index.get_loc(row.signal_date) - history + 1:
                                calendar.index.get_loc(row.signal_date) + 1]
        positions = quotes['adj_close'].loc[window, row.provider_ticker]
        assert len(window) == history and window[0] == row.first_warmup_bar and positions.notna().all()
        assert np.isclose(row.momentum_252, positions.iloc[-1] / positions.iloc[0] - 1, rtol=0, atol=1e-15)
        assert row.oldest_anchor <= window[0]
        assert row.ticker_available_at_utc <= row.signal_at_utc
        assert row.cusip_available_at_utc <= row.signal_at_utc
        assert row.membership_available_at_utc <= row.signal_at_utc


def factor_check(calendar, start, end):
    expected = calendar.loc[start:end, []].index
    raw = pd.read_csv(FRENCH, dtype={'date': str})
    rows = raw.loc[raw.date.between(start.replace('-', ''), end.replace('-', ''))].copy()
    rows['date'] = pd.to_datetime(rows.date, format='%Y%m%d')
    assert rows.date.is_unique
    factor_dates = rows.set_index('date').reindex(expected)
    gaps = factor_dates.index[factor_dates.isna().any(axis=1) | factor_dates.le(-99).any(axis=1)]
    return {'sessions': len(expected), 'first_session': expected.min().date().isoformat(),
            'last_session': expected.max().date().isoformat(),
            'missing_or_sentinel_sessions': gaps.strftime('%Y-%m-%d').tolist(), 'factor_source': FRENCH.relative_to(ROOT).as_posix()}


def main():
    started = datetime.now(timezone.utc).isoformat()
    protocol = read_json(OUT / 'protocol.json')
    settings = frozen.load_json('protocol.json')
    calendar = calendar_before_signals(protocol['calendar_start'], protocol['signal_end'])
    early_index = calendar.loc[protocol['signal_start']:protocol['signal_end']]
    signals = early_index.index[early_index.is_month_end]
    reports, old_fund, _, old_fund_hashes = read_reports(read_json(FOLLOW), protocol['signal_end'])
    anchor, anchor_receipts = reconcile_anchor()
    spy = pd.concat([old_fund, anchor], ignore_index=True)
    # Check source clocks before use even when the corresponding filing contains no selected issue.
    for frame in (reports, spy):
        frame['issuer_key'] = frame.issuer_name.map(issue_key)
    reports['ticker_key'] = reports.ticker.map(frozen.symbol_key, na_action='ignore')
    alias_13f = reports.loc[reports.ticker.notna()]
    aliases = {'13f': alias_13f, 'prospectus': pd.read_parquet(PROSPECTUSES)}
    augmented, anchors, receipts = verified_valuations(protocol['sources'], spy, calendar,
                                                      settings['matching_relative_tolerance'])
    first_cutoff = calendar.at[signals[0], 'signal_at_utc']
    assert augmented.loc[augmented.accession.isin([item['accession'] for item in receipts])].available_at_utc.lt(first_cutoff).all()
    aliases = {name: frame.loc[frame.available_at_utc.le(calendar.at[signals[-1], 'signal_at_utc'])]
               for name, frame in aliases.items()}
    quotes, providers = frozen.load_quotes(calendar, pd.concat(list(aliases.values()), ignore_index=True), settings)
    panel = run_paths(calendar, reports, spy, augmented, aliases, quotes, providers, settings, signals)
    columns = KEYS + ['issuer_name', 'ticker', 'provider_ticker']
    baseline = pd.read_parquet(BASE, columns=columns, filters=[('signal_date', '<=', signals[-1])])
    baseline['issuer_key'] = baseline.issuer_name.map(issue_key)
    baseline['ticker_key'] = baseline.ticker.map(frozen.symbol_key)
    retained = panel.loc[panel.path.eq('prospectus_spy') & panel.analytical_eligible]
    matched = retained.merge(baseline[KEYS + ['provider_ticker']], on=KEYS, suffixes=('', '_baseline'))
    assert len(matched) == len(retained) and matched.provider_ticker.eq(matched.provider_ticker_baseline).all()
    additions, conflicts = unique_additions(panel, baseline)
    verify_features(additions, calendar, quotes, settings['warmup_sessions_including_signal'])
    daily_start = protocol['signal_start']
    daily_end = protocol['factor_end']
    factors = factor_check(calendar_before_signals(protocol['calendar_start'], daily_end), daily_start, daily_end)
    status = panel.groupby(['signal_date', 'path', 'status']).size().rename('rows').reset_index()
    coverage = baseline.groupby('signal_date').size().rename('baseline').to_frame().reindex(signals, fill_value=0)
    coverage['additional_13f_spy'] = additions.loc[additions.path.eq('13f_spy')].groupby('signal_date').size()
    coverage['additional_with_new_anchors'] = additions.loc[additions.path.str.endswith('_added_anchors')].groupby('signal_date').size()
    coverage = coverage.fillna(0).astype(int)
    coverage['combined'] = coverage.sum(axis=1)
    output = {
        'additional_admissions.csv': additions.drop(columns=['analytical_eligible', 'status']).sort_values(KEYS),
        'dispositions.csv': status,
        'coverage.csv': coverage.reset_index(names='signal_date'),
        'conflicts.csv': conflicts.sort_values(KEYS),
        'valuation_rows.csv': anchors.sort_values(['accession', 'line_no']),
    }
    for name, frame in output.items():
        frame.to_csv(OUT / name, index=False, lineterminator='\n')
    files = [Path(__file__), OUT / 'protocol.json', BASE, FOLLOW, INDEX, PROSPECTUSES, FRENCH,
             frozen.SESSIONS, frozen.ARCHIVE, frozen.NONTRADE, frozen.OUT / 'protocol.json',
             REPLAY / 'replay.py', REPLAY / 'replay_anchor.py', ROOT / 'tools/s02_followup/audit_13f.py',
             ROOT / 'tools/stage_close/s02/build.py']
    manifest = read_json(ROOT / 'research/contracts/experiment_template.json')
    manifest.update(run_id='s02-early-coverage-round2', status='completed_analytical_audit', question_id='S02',
                    reason_for_run=protocol['purpose'], stage='development', protocol_id=protocol['id'],
                    code_version_or_hash=digest(Path(__file__)), configuration=protocol,
                    input_hashes={file.relative_to(ROOT).as_posix(): digest(file) for file in files} | old_fund_hashes,
                    data_period={'start': protocol['calendar_start'], 'end': protocol['signal_end']},
                    started_at=started, ended_at=datetime.now(timezone.utc).isoformat(), new_source_receipts=receipts,
                    prior_anchor_receipts=anchor_receipts, outputs={name: digest(OUT / name) for name in output},
                    runtime={name: version(name) for name in ('exchange-calendars', 'pandas', 'pyarrow')},
                    metrics={'additional_admissions': len(additions), 'prefix_and_mutation_checks': len(signals) * 4,
                             'conflicting_keys': len(conflicts), 'first_date': coverage.iloc[0].to_dict(),
                             'factor_check': factors, 'models_fitted': 0, 'labels_calculated': 0})
    (OUT / 'run.json').write_text(json.dumps(manifest, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(coverage.to_string())


if __name__ == '__main__':
    main()

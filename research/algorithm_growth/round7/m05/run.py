"""Reproduce a prereplay M05 evidence audit against the published round6 coverage."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from datetime import date
import gzip
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
import sys
from unittest.mock import patch

import numpy as np
import pandas as pd


HERE = Path(__file__).resolve().parent
ROUND6 = Path('research/algorithm_growth/round6/coverage')
DATES = {date(2020, 9, 29), date(2020, 11, 30)}
ACTIVE = 'new_roster_unresolved_daily_right'
HELD = 'possible_hold_missing_mark'
TRADE = 'off_roster_missing_trade_state'
RIGHT = 'possible_hold_unresolved_right'
NOMINAL = 'research/stage_close/s04_causal/nominal_signal_marks.parquet'
EVENTS = 'research/data_foundation/s04/development_path_events.parquet'
BARS = 'data/release_v1/prices/daily_panel.parquet'
CALENDAR = 'data/release_v1/market_inputs/sessions.csv'
QUARANTINE = 'data/release_v1/dividends/paydate_quarantine.csv'
YEAR = 'research/completion/m03_wide_development/year_end_summary.json'
ARCHIVE = 'research/completion/m03_wide_development/year_end.json.gz'
CASH_DIR = Path('research/completion/m05_broad_cash_supplement')
CASH = CASH_DIR / 'cash_events.csv'
CASH_VERIFY = CASH_DIR / 'verification.json'
FINRA = Path('research/s04_cash_continuity/exits/finra_focused')
AAP = 'CUSIP.00751Y106'
AAP_SEC = 'https://www.sec.gov/Archives/edgar/data/1158449/000115844920000149/aap-20200418.htm'
NYSE = 'https://www.nyse.com/publicdocs/nyse/regulation/nyse/Changes_Related_to_the_Shortened_Settlement_Cycle_T%2B2.pdf'
PVH = 'CUSIP.693656100'


def file_hash(path):
    with path.open('rb') as source:
        value = sha256()
        for block in iter(lambda: source.read(2 ** 20), b''):
            value.update(block)
    return value.hexdigest()


def load(path):
    return json.loads(path.read_text())


def gap_keys(repo, coverage_dir):
    filename = coverage_dir / 'run.py'
    spec = importlib.util.spec_from_file_location('m05_previous_coverage', filename)
    coverage = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = coverage
    spec.loader.exec_module(coverage)
    inspect = coverage.inspect
    counts = Counter()
    gaps = {}

    def capture(sessions, nominations, layer, releases, all_keys):
        if sessions[-1] not in DATES:
            return inspect(sessions, nominations, layer, releases, all_keys)
        local_keys = defaultdict(set)
        result = inspect(sessions, nominations, layer, releases, local_keys)
        for kind, rows in local_keys.items():
            all_keys[kind].update(rows)
        end = sessions[-1]
        counts[end] += 1
        if counts[end] == 2:
            gaps[end] = local_keys
        return result

    with patch.object(coverage, 'inspect', capture):
        published = coverage.run(repo, load(coverage_dir / 'protocol.json'))
    assert json.loads(json.dumps(published, allow_nan=False)) == load(coverage_dir / 'result.json')
    assert set(gaps) == DATES and counts == dict.fromkeys(DATES, 2)
    selected = {date.fromisoformat(w['terminal']): w for w in published['windows']
                if date.fromisoformat(w['terminal']) in DATES}
    return gaps, selected


def aap_terms(repo, archive_events, sessions):
    key = (date(2020, 6, 18), AAP)
    assert archive_events.at[key, 'source_symbol'] == 'AAP'
    quarantine = pd.read_csv(repo / QUARANTINE, dtype=str)
    row, = quarantine.loc[quarantine.provider_symbol.eq('AAP') & quarantine.ex_date.eq(str(key[0]))].itertuples()
    assert row.reason == 'only_one_vendor_has_event' and row.digrin_pay_dates == '2020-07-03'
    assert row.digrin_amount_diagnostic == '0.25' and row.digrin_currency_explicit == 'USD'
    assert file_hash(repo / row.digrin_source_file) == row.digrin_sha256
    assert sessions[sessions.get_loc(pd.Timestamp('2020-06-19')) - 1] == pd.Timestamp(key[0])
    assert sessions[sessions.searchsorted(pd.Timestamp('2020-07-03'))] == pd.Timestamp('2020-07-06')
    return key, {
        'ticker': 'AAP', 'amount_usd': '0.25', 'ex_date': str(key[0]), 'record_date': '2020-06-19',
        'pay_date': '2020-07-03', 'evidence': 'issuer_record_and_pay_nyse_rule_and_frozen_archive_ex',
        'board_date': '2020-05-15', 'source': AAP_SEC, 'source_location': 'Financing Activities, line 1059',
        'date_source': NYSE,
    }


def cash_evidence(repo, missing_rights):
    archive = pd.read_parquet(repo / EVENTS).sort_values('signal_date')
    archive.date = archive.date.dt.date
    archive = archive.drop_duplicates(['date', 'security_id'], keep='last').set_index(['date', 'security_id'])
    labels = archive.reindex(sorted(missing_rights))
    assert labels.event_type.eq('dividends').all() and labels.cash_failure.all() and not labels.basis_failure.any()
    assert labels.cash_usd.eq(0).all() and labels.payable_on.isna().all() and labels.split_ratio.eq(1).all()
    sessions = pd.DatetimeIndex(pd.read_csv(repo / CALENDAR, parse_dates=['session_date']).session_date)
    prior = pd.read_csv(repo / CASH, dtype=str, keep_default_na=False).set_index(['ex_date', 'security_id'])
    assert file_hash(repo / CASH) == load(repo / CASH_VERIFY)['output_sha256'][CASH.name]
    assert not prior.index.duplicated().any()
    report = load(repo / YEAR)
    with gzip.open(repo / ARCHIVE, 'rt') as underlying:
        published = json.load(underlying)
    assert report['ftv_evidence'] == published['ftv_evidence']
    assert all(case['actions'] == published['pvh_cases'][branch]['actions']
               for branch, case in report['pvh_cases'].items())
    year_terms = report['pvh_cases']['2020-03-19']['actions']['actions']
    alternatives = {branch: next(row for row in case['actions']['actions'] if row['security_id'] == PVH)
                    for branch, case in report['pvh_cases'].items()}
    assert {row['ex_date'] for row in alternatives.values()} == {'2020-03-03', '2020-03-19'}
    assert {row['record_date'] for row in alternatives.values()} == {'2020-03-04'}
    assert {row['payable'] for row in alternatives.values()} == {'2020-03-31'}
    fortive = report['ftv_evidence']
    known = {(date.fromisoformat(row['archive_ex_date']), row['security_id']): {
        'ticker': row['ticker'], 'amount_usd': str(row['amount_usd']), 'ex_date': row['ex_date'],
        'record_date': row['record_date'], 'pay_date': row['payable'], 'evidence': row['status'],
        'source': row['issuer'], 'published_file': YEAR,
        **({'ex_date_alternatives': sorted(alternatives)} if row['security_id'] == PVH else {}),
    } for row in year_terms}
    known[date.fromisoformat(fortive['ex_date']), fortive['security_id']] = {
        'ticker': fortive['ticker'], 'amount_usd': str(fortive['amount_usd']), 'ex_date': fortive['ex_date'],
        'record_date': fortive['record_date'], 'pay_date': fortive['pay_date'],
        'evidence': 'issuer_record_and_pay_two_frozen_market_ex_archives',
        'source': fortive['issuer_notice'], 'published_file': YEAR,
    }
    key, aap = aap_terms(repo, archive, sessions)
    assert key not in known
    known[key] = aap
    rows = []
    for day, issue in sorted(missing_rights):
        key = day, issue
        if (str(day), issue) in prior.index:
            previous = prior.loc[str(day), issue]
            assert previous.basis_grade == 'issuer_nominal_common_usd'
            status = previous.evidence_grade
            assert (previous.donor_primary_archival == 'True') == (issue != PVH)
            row = {'ticker': previous.ticker, 'amount_usd': previous.amount_usd, 'ex_date': str(day),
                   'record_date': previous.record_date, 'pay_date': previous.pay_date, 'evidence': status,
                   'source': previous.source_url, 'published_file': CASH.as_posix()}
        else:
            row = known[key]
        assert archive.at[key, 'source_symbol'] == row['ticker']
        assert float(row['amount_usd']) > 0 and day < date.fromisoformat(row['pay_date'])
        assert pd.Timestamp(day) in sessions and row['source'].startswith('https://')
        row = {'security_id': issue, 'archived_ex_date': str(day), **row}
        pay = pd.Timestamp(row['pay_date'])
        row['modeled_first_spendable_session'] = str(sessions[sessions.searchsorted(pay, side='right')].date())
        rows.append(row)
    return rows


def mark_screen(repo, gaps):
    needed = pd.DataFrame(sorted(gaps[HELD]), columns=['date', 'security_id'])
    needed.date = pd.to_datetime(needed.date)
    anchors = pd.read_parquet(repo / NOMINAL, columns=[
        'signal_date', 'signal_at_utc', 'security_id', 'v1_security_id', 'source_symbol',
        'nominal_mark_admitted', 'latest_anchor_published_at_utc', 'provider_to_nominal_scale',
    ])
    anchors = anchors.loc[anchors.nominal_mark_admitted].sort_values('signal_date')
    assert anchors.latest_anchor_published_at_utc.le(anchors.signal_at_utc).all()
    assert not anchors.duplicated(['signal_date', 'security_id']).any()
    candidates = pd.merge_asof(needed, anchors, by='security_id', left_on='date', right_on='signal_date',
                               direction='backward', allow_exact_matches=False)
    source = pd.read_parquet(repo / BARS, columns=[
        'date', 'security_id', 'source_symbol', 'source_kind', 'volume', 'close_provider', 'close_nominal',
        'source_split_normalization_factor', 'execution_admitted', 'ohlc_quality_valid',
    ], filters=[('security_id', 'in', candidates.v1_security_id.dropna().unique().tolist()),
                ('date', '>=', str(candidates.date.min().date())),
                ('date', '<=', str(candidates.date.max().date()))]).rename(columns={'security_id': 'v1_security_id'})
    source.date = pd.to_datetime(source.date)
    joined = candidates.merge(source, on=['date', 'v1_security_id', 'source_symbol'], how='left', validate='many_to_one')
    raw = (joined.close_provider.gt(0) & joined.volume.gt(0) &
           joined.ohlc_quality_valid.eq(True) & joined.source_kind.eq('yahoo_1d'))
    basis = np.isclose(joined.provider_to_nominal_scale, joined.source_split_normalization_factor, rtol=.0005, atol=0)
    nominal = (joined.close_provider * joined.source_split_normalization_factor).round(2)
    rounded_match = nominal.eq(joined.close_nominal.round(2))
    issues = joined.groupby(['security_id', 'source_symbol'], sort=True).size().sort_values(ascending=False, kind='stable')
    return {
        'gaps': len(needed), 'prior_anchor_found': int(joined.v1_security_id.notna().sum()),
        'matched_raw_bar': int(raw.sum()), 'matched_raw_bar_and_anchor_scale': int((raw & basis).sum()),
        'matched_raw_bar_scale_and_released_v1_nominal_close': int((raw & basis & rounded_match).sum()),
        'raw_bar_and_scale_mismatch_by_security': dict(sorted(Counter(joined.security_id[raw & ~basis]).items())),
        'biggest_gap_issues': [{'security_id': key, 'symbol': symbol, 'count': int(count)}
                               for (key, symbol), count in issues.head(10).items()],
    }


def frozen_volume_matches(repo, gaps):
    """Confirm reported regular-session volume without inferring a close execution."""
    keys = pd.DataFrame(sorted(gaps[TRADE]), columns=['date', 'security_id'])
    keys.date = pd.to_datetime(keys.date)
    anchors = pd.read_parquet(repo / NOMINAL, columns=[
        'signal_date', 'security_id', 'source_symbol', 'nominal_mark_admitted',
    ])
    anchors = anchors.loc[anchors.nominal_mark_admitted].sort_values('signal_date')
    keys = pd.merge_asof(keys, anchors, by='security_id', left_on='date', right_on='signal_date',
                         direction='backward', allow_exact_matches=False)
    assert keys.source_symbol.notna().all()
    matches = []
    for day, needed in keys.groupby('date'):
        suffix = day.strftime('%Y%m%d')
        body = repo / FINRA / f'CNMSshvol{suffix}.body'
        if not body.exists():
            continue
        receipt = load(body.with_suffix('.json'))
        assert receipt['http_status'] == 200 and receipt['sha256'] == file_hash(body)
        assert receipt['bytes'] == body.stat().st_size
        with body.open(newline='') as raw:
            volume = {row['Symbol']: row for row in csv.DictReader(raw, delimiter='|') if row['Date'] == suffix}
        for row in needed.itertuples(index=False):
            observed = volume.get(row.source_symbol)
            if observed and int(observed['TotalVolume']) > 0:
                matches.append({'date': str(day.date()), 'security_id': row.security_id,
                                'source_symbol': row.source_symbol, 'total_volume': int(observed['TotalVolume']),
                                'reported_markets': observed['Market'], 'source': receipt['url'],
                                'source_path': body.relative_to(repo).as_posix(), 'sha256': receipt['sha256']})
    return matches


def run(repo, coverage_dir):
    gaps, windows = gap_keys(repo, coverage_dir)
    focal = date(2020, 9, 29)
    active = gaps[focal][ACTIVE]
    assert len(active) == 16
    rights = cash_evidence(repo, active)
    assert sum(row['security_id'] == PVH for row in rights) == 2
    assert len(rights) == len({(row['archived_ex_date'], row['security_id']) for row in rights})
    by_window = {}
    for day, gap in sorted(gaps.items()):
        window = windows[day]
        old = window['layers']['continuity_and_cash']
        assert old['entry_support_complete']
        by_window[str(day)] = {
            'start': window['origin'], 'roster_minimum': old['min_dated_candidates'],
            'roster_maximum': old['max_dated_candidates'],
            'active_roster_missing_daily_marks': len(gap['new_roster_missing_daily_mark']),
            'active_roster_unresolved_daily_rights_before_screen': len(gap[ACTIVE]),
            'possible_inventory_unresolved_rights_before_screen': len(gap[RIGHT]),
            'known_possible_inventory_rights_intersection_with_focal_review': len(gap[RIGHT] & active),
            'unknown_off_roster_trade_states': len(gap[TRADE]),
            'unknown_off_roster_trade_keys': [[str(day), issue] for day, issue in sorted(gap[TRADE])],
            'unknown_off_roster_trade_states_by_security': dict(sorted(Counter(k for _, k in gap[TRADE]).items())),
            'missing_trade_keys_with_positive_frozen_finra_volume': frozen_volume_matches(repo, gap),
            'possible_inventory_valuation_source_screen': mark_screen(repo, gap),
        }
    inputs = [NOMINAL, EVENTS, BARS, CALENDAR, QUARANTINE, YEAR, ARCHIVE, CASH, CASH_VERIFY]
    return {'windows': by_window, 'dated_cash_rights': rights,
            'inputs_sha256': {str(path): file_hash(repo / path) for path in inputs},
            'coverage_sha256': {name: file_hash(coverage_dir / name)
                                for name in ('run.py', 'result.json', 'protocol.json')}}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--repo', required=True, type=Path)
    parser.add_argument('--coverage-dir', type=Path)
    parser.add_argument('--out', type=Path, default=HERE / 'result.json')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    repo = args.repo.resolve()
    coverage_dir = (args.coverage_dir or repo / ROUND6).resolve()
    result = run(repo, coverage_dir)
    payload = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert args.out.read_text() == payload
    else:
        args.out.write_text(payload)
    print(json.dumps(result['windows'], indent=2))


if __name__ == '__main__':
    main()

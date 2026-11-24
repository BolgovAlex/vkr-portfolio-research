"""Audit the first M02 month without using subsequent prices for signal decisions."""

import argparse
from collections import Counter
from hashlib import sha256
import json
from pathlib import PureWindowsPath

import numpy as np
import pandas as pd

from tools.data_foundation import verify_joint_coverage as joint
from tools.stage_close.s03 import ROOT, file_info, load_json
from tools.stage_close.s04_causal import build as nominal


OUT = ROOT / 'research/completion/january_2022'
PRICES = ROOT / 'data/release_v1/prices'
BARS = PRICES / 'daily_panel.parquet'
REGISTER = PRICES / 'source_register.csv'
FUTURE = PRICES / 'download_manifest_future.json'
RETRY = PRICES / 'retry_future.jsonl'
ADMISSIONS = joint.BASE / 's02/admissions.parquet'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
ANCHORS = nominal.OUT / 'nominal_signal_marks.parquet'
ACTIONS = OUT / 'known_actions.csv'
FUNDAMENTALS = OUT.parent / 'jan2022_cfo_nport.csv'
FUNDAMENTAL_RECEIPT = OUT.parent / 'jan2022_cfo_nport.json'
FAST_TERMS = PRICES / 'raw/nasdaq_div_FAST.json'
ORIGIN = pd.Timestamp('2022-01-31')
PREVIOUS = pd.Timestamp('2021-12-31')
ARCHIVE_THROUGH = '2022-02-01'
OHLC = ('open', 'high', 'low', 'close')


def window_inputs():
    calendar = pd.read_csv(CALENDAR, usecols=['date', 'daily_bar_available_at_utc'], dtype={'date': str})
    calendar = calendar.set_index('date', verify_integrity=True)
    calendar['bar_available'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    day = ORIGIN.date().isoformat()
    position = calendar.index.get_loc(day)
    dates = calendar.index[position - 252:position + 1]
    following = calendar.index[position + 1]
    assert len(dates) == 253 and calendar.index.is_monotonic_increasing
    admissions = pd.read_parquet(ADMISSIONS, filters=[('signal_date', '==', ORIGIN)]).sort_values('security_id')
    assert admissions.security_id.is_unique and admissions.ticker.is_unique
    assert admissions.signal_at_utc.nunique() == 1
    assert admissions.oldest_anchor.le(pd.Timestamp(dates[0])).all()
    signal = admissions.signal_at_utc.iloc[0]
    for column in ('membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc'):
        assert admissions[column].le(signal).all(), column
    assert calendar.loc[dates, 'bar_available'].le(signal).all()
    assert calendar.at[following, 'bar_available'] > signal
    return admissions, dates, following, signal


def released_inputs(admissions, dates):
    previous = PREVIOUS.date().isoformat()
    old = pd.read_parquet(BARS, columns=[
        'date', 'security_id', 'source_symbol', 'provider_symbol', 'source_kind',
        'close_provider', 'adjusted_close', 'analytical_admitted', 'daily_bar_available_at_utc',
    ], filters=[
        ('date', '>=', dates[0]), ('date', '<=', previous),
        ('source_symbol', 'in', admissions.ticker.tolist()),
    ])
    old['bar_available'] = pd.to_datetime(old.daily_bar_available_at_utc, utc=True, format='mixed')
    groups = {key: frame.set_index('date', verify_integrity=True).sort_index()
              for key, frame in old.groupby(['source_symbol', 'provider_symbol'], sort=False)}
    anchors = pd.read_parquet(ANCHORS, filters=[('signal_date', '==', PREVIOUS)])
    anchors = anchors.loc[anchors.nominal_mark_admitted].set_index('security_id', verify_integrity=True)
    register = pd.read_csv(REGISTER, dtype=str, keep_default_na=False).set_index('source_symbol', verify_integrity=True)
    records = [*load_json(FUTURE), *(json.loads(line) for line in RETRY.read_text().splitlines() if line)]
    witnesses = {row['ticker']: row for row in records if row['status'] == 'downloaded'}
    return groups, anchors, register, witnesses


def day_string(timestamp, timezone):
    return pd.Timestamp(timestamp, unit='s', tz='UTC').tz_convert(timezone).date().isoformat()


def archive(record, ticker):
    path = PRICES / 'raw' / PureWindowsPath(record['file']).name
    payload = path.read_bytes()
    digest = sha256(payload).hexdigest()
    if digest != record['sha256']:
        raise ValueError(f'Bad provider archive hash: {path.name}')
    source, = json.loads(payload)['chart']['result']
    meta = source['meta']
    if (meta['symbol'], meta['currency'], meta['instrumentType'], meta['dataGranularity']) != (ticker, 'USD', 'EQUITY', '1d'):
        return None, {}, digest, path
    timezone = meta['exchangeTimezoneName']
    indicators = source['indicators']
    quote, = indicators['quote']
    adjusted, = indicators['adjclose']
    dates = [day_string(ts, timezone) for ts in source['timestamp']]
    bars = pd.DataFrame({**{key: quote[key] for key in (*OHLC, 'volume')},
                         'adjusted': adjusted['adjclose']}, index=dates, dtype=float)
    if not bars.index.is_monotonic_increasing or not bars.index.is_unique:
        raise ValueError(f'Ambiguous provider archive dates: {path.name}')
    events = {}
    for kind, group in source.get('events', {}).items():
        dated = [(day_string(row['date'], timezone), row) for row in group.values()]
        dated = [(date, row) for date, row in dated if date <= ARCHIVE_THROUGH]
        events[kind] = dict(dated)
        if len(events[kind]) != len(dated):
            raise ValueError(f'Multiple events of type {kind} on one day: {path.name}')
    return bars.loc[:ARCHIVE_THROUGH], events, digest, path


def valid_bar(row):
    ohlc = row[list(OHLC)].to_numpy(dtype=float)
    return bool(np.isfinite(ohlc).all() and (ohlc > 0).all()
                and row.high >= max(row.open, row.close, row.low) - 1e-6
                and row.low <= min(row.open, row.close, row.high) + 1e-6
                and np.isfinite(row.volume) and row.volume > 0)


def market_features(levels):
    ratios = levels[1:] / levels[:-1]
    values = {f'momentum_{n}': levels[-1] / levels[-n - 1] - 1 for n in (21, 63, 126, 252)}
    values.update({f'volatility_{n}_annualized': (ratios[-n:] - 1).std(ddof=1) * np.sqrt(252)
                   for n in (21, 63)})
    values['drawdown_252'] = levels[-1] / levels[-252:].max() - 1
    return {key: round(float(value), 12) for key, value in values.items()}


def signal_evidence(item, old, anchors, register, witnesses, dates, signal, actions):
    previous = PREVIOUS.date().isoformat()
    pre = dates[dates <= previous]
    current = dates[dates > previous]
    day = dates[-1]
    base = {
        'security_id': item.security_id, 'ticker': item.ticker, 'provider_ticker': item.provider_ticker,
        'membership_accession': item.membership_accession,
        'legacy_valid_close_count': 0, 'january_valid_close_count': 0,
        'warmup_close_coverage': False, 'analytical_state': 'missing_linked_yahoo_prefix',
        'nominal_state': 'missing_same_issue_december_anchor', 'signal_nominal_close': np.nan,
    }
    future = witnesses.get(item.ticker)
    bars, events = None, {}
    if future is not None:
        bars, events, digest, path = archive(future, item.provider_ticker)
        base.update(future_file=path.name, future_sha256=digest)
    frame = old.get((item.ticker, item.provider_ticker))
    if frame is None or not frame.source_kind.eq('yahoo_1d').all():
        return base, bars, events
    legacy = frame.reindex(pre)
    q1 = legacy.close_provider
    base['legacy_valid_close_count'] = int((np.isfinite(q1) & q1.gt(0)).sum())
    assert legacy.loc[q1.notna(), 'bar_available'].le(signal).all()
    source = register.loc[item.ticker]
    base.update(v1_security_id=str(frame.security_id.iloc[-1]), legacy_sha256=source.source_sha256)
    if frame.security_id.nunique() != 1:
        base['analytical_state'] = 'ambiguous_v1_issue'
        return base, bars, events
    if bars is None:
        base['analytical_state'] = 'missing_or_mismatched_future_source'
        return base, bars, events

    jan = bars.reindex(current)
    q2 = jan.close
    base['january_valid_close_count'] = int((np.isfinite(q2) & q2.gt(0)).sum())
    base['warmup_close_coverage'] = (base['legacy_valid_close_count'] == len(pre)
                                     and base['january_valid_close_count'] == len(current))
    basis_ok = source.future_metadata_sha256 == base['future_sha256']
    split_days = sorted(d for d in events.get('splits', {}) if current[0] <= d <= day)
    dividends = sorted(d for d in events.get('dividends', {}) if current[0] <= d <= day)
    base.update(signal_basis_event_dates='|'.join(split_days), january_provider_dividend_count=len(dividends),
                legacy_rebase_source_matches=basis_ok)

    anchor = anchors.loc[item.security_id] if item.security_id in anchors.index else None
    same_issue = (anchor is not None and anchor.v1_security_id == base['v1_security_id']
                  and anchor.source_symbol == item.ticker and anchor.latest_anchor_published_at_utc <= signal)
    if same_issue:
        base.update(anchor_accessions=anchor.anchor_accessions,
                    anchor_last_published_at_utc=anchor.latest_anchor_published_at_utc.isoformat(),
                    anchor_max_relative_error=float(anchor.max_relative_anchor_error))
        if not basis_ok or split_days:
            base['nominal_state'] = 'basis_requires_review'
        elif not valid_bar(jan.iloc[-1]):
            base['nominal_state'] = 'invalid_signal_ohlcv'
        else:
            base['nominal_state'] = 'conditional_carried_anchor_close'
            base['nominal_scale'] = float(anchor.provider_to_nominal_scale)
            base['signal_nominal_close'] = round(float(q2.iloc[-1] * base['nominal_scale']), 2)

    base['analytical_state'] = 'missing_valid_adjusted_history'
    adjusted = np.r_[legacy.adjusted_close, jan.adjusted]
    if (not base['warmup_close_coverage'] or not legacy.analytical_admitted.eq(True).all()
            or not (np.isfinite(adjusted).all() and (adjusted > 0).all())):
        return base, bars, events
    if not basis_ok or current[0] in split_days:
        base['analytical_state'] = 'cross_snapshot_basis_requires_review'
        return base, bars, events
    cash = 0.
    term = actions.get((item.security_id, current[0]))
    if current[0] in dividends or term is not None:
        if 'nominal_scale' not in base or term is None or term.kind != 'cash':
            base['analytical_state'] = 'cross_snapshot_cash_requires_review'
            return base, bars, events
        cash = term.cash_usd / base['nominal_scale']
        observed = events.get('dividends', {}).get(current[0])
        if observed is not None and not np.isclose(cash, float(observed['amount']), atol=5.1e-5, rtol=1e-5):
            base['analytical_state'] = 'cross_snapshot_cash_value_conflict'
            return base, bars, events
        base['boundary_verified_cash_usd'] = term.cash_usd

    # The older vintage's adjusted level is carried using the same-provider
    # holder gross factor across the boundary. Within January, use provider TR ratios.
    bridge = (q2.iloc[0] + cash) / q1.iloc[-1]
    levels = np.r_[legacy.adjusted_close, legacy.adjusted_close.iloc[-1] * bridge * jan.adjusted / jan.adjusted.iloc[0]]
    ratios = levels[1:] / levels[:-1]
    if not ((ratios >= .2) & (ratios <= 3.)).all():
        base['analytical_state'] = 'extreme_linked_return_requires_review'
        return base, bars, events
    base.update(analytical_state='conditional_archive_features', boundary_gross=float(bridge),
                **market_features(levels))
    return base, bars, events


def next_close_evidence(signal, bars, events, following, actions, spin_offs):
    decision = {'security_id': signal['security_id'], 'next_scheduled_session': following,
                'next_raw_close_observed': False, 'next_raw_ohlcv_valid': False,
                'next_provider_cash_event': False, 'next_provider_basis_event': False,
                'next_close_state': 'no_next_archive_bar', 'next_nominal_close_candidate': np.nan}
    spin = spin_offs.get((signal['security_id'], following))
    if spin is not None:
        decision.update(known_distribution_ex_date=spin.ex_date, child_security_id=spin.child,
                        child_per_parent=spin.child_per_parent,
                        ledger_state='pending_spinoff_entitlement_and_child_valuation')
    if bars is None or following not in bars.index:
        return decision
    row = bars.loc[following]
    decision.update(
        next_raw_close_observed=bool(np.isfinite(row.close) and row.close > 0),
        next_raw_ohlcv_valid=valid_bar(row),
        next_provider_cash_event=following in events.get('dividends', {}),
        next_provider_basis_event=following in events.get('splits', {}),
    )
    if pd.isna(signal['signal_nominal_close']):
        decision['next_close_state'] = 'no_signal_nominal_candidate'
    elif not decision['next_raw_ohlcv_valid']:
        decision['next_close_state'] = 'invalid_next_ohlcv'
    elif decision['next_provider_basis_event']:
        decision['next_close_state'] = 'next_basis_requires_review'
    else:
        decision['next_nominal_close_candidate'] = round(float(row.close * signal['nominal_scale']), 2)
        decision['next_close_state'] = 'conditional_close_status_unconfirmed'
        if spin is not None:
            decision['next_close_state'] = 'conditional_close_cum_rights'
        cash = actions.get((signal['security_id'], following))
        if decision['next_provider_cash_event'] or cash is not None:
            if cash is None or cash.kind != 'cash':
                decision['next_close_state'] = 'cash_event_requires_review'
            else:
                decision.update(next_close_state='conditional_close_verified_cash_terms',
                                cash_dividend_usd=cash.cash_usd, cash_dividend_pay_date=cash.pay_date,
                                cash_right_applies_to='opening_holdings_only')
    return decision


def read_actions(as_of):
    actions = pd.read_csv(ACTIONS, dtype={'child_per_parent': str})
    actions = actions.loc[actions.announced_date.le(as_of)]
    assert not actions.duplicated(['security_id', 'ex_date']).any()
    assert actions.announced_date.le(actions.record_date).all()
    assert actions.record_date.le(actions.pay_date).all()
    keyed = {(row.security_id, row.ex_date): row for row in actions.itertuples(index=False)}
    spin_offs = {(row.security_id, row.pay_date): row for row in actions.itertuples(index=False)
                 if row.kind == 'spin_off'}
    terms = load_json(FAST_TERMS)['data']['dividends']['rows']
    fast, = [row for row in terms if row['exOrEffDate'] == '02/01/2022' and row['currency'] == 'USD']
    confirmed = keyed['CUSIP.311900104', '2022-02-01']
    assert confirmed.cash_usd == float(fast['amount'].removeprefix('$'))
    for field, column in (('announced_date', 'declarationDate'), ('record_date', 'recordDate'),
                          ('pay_date', 'paymentDate')):
        assert getattr(confirmed, field) == pd.Timestamp(fast[column]).date().isoformat()
    return keyed, spin_offs


def merge_fundamentals(frame, as_of):
    receipt = load_json(FUNDAMENTAL_RECEIPT)
    assert file_info(FUNDAMENTALS)['sha256'] == receipt['csv_sha256']
    fields = ['security_id', 'ticker', 'membership_accession', 'issuer_cik',
              'report_accession', 'available_date', joint.CFO, 'status']
    facts = pd.read_csv(FUNDAMENTALS, usecols=fields, dtype={'issuer_cik': str})
    observed = facts.loc[facts[joint.CFO].notna()]
    assert len(observed) == receipt['counts']['cfo_rows']
    assert observed.available_date.le(as_of).all()
    assert observed.status.eq('observed_asof_in_saved_snapshot').all()
    assert len(facts) == len(frame)
    combined = frame.merge(facts, on=fields[:3], validate='one_to_one')
    assert len(combined) == len(frame)
    return combined.rename(columns={'status': 'cfo_status'})


def run():
    admissions, dates, next_day, signal = window_inputs()
    old, anchors, register, witnesses = released_inputs(admissions, dates)
    actions, spin_offs = read_actions(dates[-1])
    signals, executions = [], []
    for row in admissions.itertuples(index=False):
        result, bars, events = signal_evidence(row, old, anchors, register, witnesses, dates, signal, actions)
        signals.append(result)
        executions.append(next_close_evidence(result, bars, events, next_day, actions, spin_offs))
    assert len(signals) == len(executions) == len(admissions)
    assert sum('boundary_verified_cash_usd' in row for row in signals) == 3
    assert sum('cash_dividend_usd' in row for row in executions) == 1
    assert sum('child_security_id' in row for row in executions) == 1
    frame = merge_fundamentals(pd.DataFrame(signals), dates[-1])
    marks = pd.DataFrame(executions)
    assert frame.security_id.equals(marks.security_id)
    has_features = frame.analytical_state.eq('conditional_archive_features')
    has_cfo = frame[joint.CFO].notna()
    has_nominal = frame.signal_nominal_close.notna()
    summary = {
        'scope': 'M02 January 2022 archive coverage pilot. Signal eligibility kept separate from next-session observations.',
        'signal_date': dates[-1], 'signal_at_utc': signal.isoformat(), 'next_scheduled_session': next_day,
        'window_first_close': dates[0], 'window_closes': len(dates), 's02_keys': len(frame),
        'full_positive_close_window': int(frame.warmup_close_coverage.sum()),
        'analytical_state': dict(sorted(Counter(frame.analytical_state).items())),
        'signal_nominal_state': dict(sorted(Counter(frame.nominal_state).items())),
        'signal_analytical_and_nominal_candidates': int((has_features & has_nominal).sum()),
        'cfo_candidates': int(has_cfo.sum()),
        'signal_analytical_and_cfo_candidates': int((has_features & has_cfo).sum()),
        'signal_analytical_nominal_and_cfo_candidates': int((has_features & has_nominal & has_cfo).sum()),
        'next_close_state': dict(sorted(Counter(marks.next_close_state).items())),
        'next_raw_valid_ohlcv': int(marks.next_raw_ohlcv_valid.sum()),
        'december_anchor_verified_keys': int(frame.signal_nominal_close.notna().sum()),
        'boundary_cash_issuer_terms': int(frame.boundary_verified_cash_usd.notna().sum()),
        'signal_analytical_and_next_nominal_candidates': int((has_features
                                                             & marks.next_nominal_close_candidate.notna()).sum()),
        'signal_analytical_cfo_and_next_nominal_candidates': int((has_features & has_cfo
                                                                 & marks.next_nominal_close_candidate.notna()).sum()),
        'input_receipts': [file_info(path) for path in (
            ADMISSIONS, CALENDAR, BARS, REGISTER, FUTURE, RETRY, ANCHORS, ACTIONS, FAST_TERMS,
            FUNDAMENTALS, FUNDAMENTAL_RECEIPT,
        )],
        'code': file_info(ROOT / 'tools/data_foundation/m02_january_2022.py'),
        'data_limitations': [
            'Retrospective Yahoo archive with assumed bar availability. Provider price-basis consistency is conditional.',
            'The provider-rebase metadata witness is snapshot provenance, not a claim about archived first-edition bars.',
            'Next close diagnostics do not verify exchange halts, auction execution or held-position entitlement.',
        ],
    }
    return frame, marks, summary


def verify_prefix(expected_signal, expected_next):
    """Mutate every later quote and introduce a later basis event on the same snapshot."""
    from unittest.mock import patch

    load = archive
    cutoff = ORIGIN.date().isoformat()

    def changed(record, ticker):
        bars, events, digest, path = load(record, ticker)
        if bars is not None:
            owner = bars.index > cutoff
            bars.loc[owner, list(OHLC)] *= 1.05
            if ticker == 'AAPL':
                events.setdefault('splits', {})['2022-02-01'] = {'numerator': 2, 'denominator': 1}
        return bars, events, digest, path

    with patch(__name__ + '.archive', side_effect=changed):
        after_signal, after_next, _ = run()
    pd.testing.assert_frame_equal(after_signal, expected_signal, check_exact=True)
    assert not after_next.equals(expected_next)
    print(f'PASS: all {len(expected_signal)} signal rows unchanged after future perturbation')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--verify-prefix', action='store_true')
    args = parser.parse_args()
    frame, marks, summary = run()
    if args.verify_prefix:
        verify_prefix(frame, marks)
    artifacts = {
        'signal.csv': frame.to_csv(index=False, lineterminator='\n', float_format='%.12g'),
        'next_close.csv': marks.to_csv(index=False, lineterminator='\n', float_format='%.12g'),
        'summary.json': json.dumps(summary, indent=2) + '\n',
    }
    for name, expected in artifacts.items():
        path = OUT / name
        if args.check:
            assert path.read_text(encoding='utf-8') == expected, name
        else:
            path.write_text(expected, encoding='utf-8')
    print({key: val for key, val in summary.items() if not key.endswith('receipts') and key != 'code'})


if __name__ == '__main__':
    main()

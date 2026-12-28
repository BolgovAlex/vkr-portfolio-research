"""Audit next-month price-path coverage on frozen S02 development admissions."""

from collections import defaultdict
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path

import numpy as np
import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/stages/s02/outcomes'
LOCAL = ROOT / '.research_work/long_history/s02_outcomes'
FROZEN = ROOT / 'research/stage_close/s02'
EARLY = ROOT / 'research/stage_close/s02_early'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
ARCHIVE = ROOT / '.research_work/long_history/prices/johnbrick_prices.parquet'
ARCHIVE_META = ROOT / '.research_work/long_history/universe/source'
NONTRADE = ARCHIVE_META / 'johnbrick_no_trade_days.csv'
SERIES_END = ARCHIVE_META / 'johnbrick_series_end.csv'
KEY = ['signal_date', 'security_id']
FROZEN_OBSERVED = 'price_path_proxy_observed'
OBSERVED = 'price_path_proxy_corroborated'
SIGNAL_COLUMNS = [*KEY, 'holding_key', 'membership_accession', 'signal_at_utc',
                  'ticker', 'provider_ticker', 'ticker_meeting_date', 'ticker_known_at_utc',
                  'analytical_eligible']


def digest(path):
    checksum = sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b''):
            checksum.update(block)
    return checksum.hexdigest()


def read_json(path):
    return json.loads(path.read_bytes())


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')


def read_inputs(config):
    cutoff = pd.Timestamp(config['last_development_session'])
    public_limit = pd.Timestamp(config['last_development_publication_utc'])
    # Restrict parquet tables by dates before loading fields containing quotes or returns.
    frozen_manifest = read_json(FROZEN / 'build_manifest.json')
    early_manifest = read_json(EARLY / 'verification.json')
    lineage = {
        **frozen_manifest['input_hashes'],
        **frozen_manifest['outputs'],
        **early_manifest['output_hashes'],
    }
    frozen_panel = FROZEN / 'local/eligibility.parquet'
    early_panel = EARLY / 'local/gap_eligibility.parquet'
    frozen_outcome = FROZEN / 'local/outcome_diagnostics.parquet'
    holdings_path = FROZEN / 'local/primary_schedule_holdings.parquet'
    proxies_path = FROZEN / 'local/primary_ticker_observations.parquet'
    input_hashes = {}
    for path in (frozen_panel, early_panel, frozen_outcome, holdings_path, proxies_path,
                 CALENDAR, ARCHIVE, NONTRADE, SERIES_END, OUT / 'protocol.json',
                 FROZEN / 'build_manifest.json', EARLY / 'verification.json',
                 FROZEN / 'coverage_by_signal.csv', EARLY / 'early_disclosed_coverage.csv'):
        key = path.relative_to(ROOT).as_posix()
        actual = digest(path)
        if key in lineage and actual != lineage[key]:
            raise ValueError(f'Frozen input differs from its recorded SHA-256: {key}')
        input_hashes[key] = actual

    def read_panel(path, release):
        rows = pd.read_parquet(path, columns=SIGNAL_COLUMNS,
                               filters=[('signal_date', '<=', cutoff), ('analytical_eligible', '==', True)])
        return rows.assign(signal_release=release)

    signals = pd.concat((read_panel(frozen_panel, 'frozen_s02'), read_panel(early_panel, 'early_supplement')),
                        ignore_index=True).sort_values(KEY).reset_index(drop=True)
    assert not signals.duplicated(KEY).any()
    assert not signals.duplicated(['signal_date', 'provider_ticker']).any()
    assert signals.security_id.str.fullmatch(r'CUSIP\.[0-9A-Z]{9}').all()
    assert signals.ticker_known_at_utc.le(signals.signal_at_utc).all()
    assert signals.ticker_meeting_date.le(signals.signal_date).all()

    baseline = pd.read_parquet(frozen_outcome, filters=[('label_end_date', '<=', cutoff)])
    expectations = pd.read_csv(FROZEN / 'coverage_by_signal.csv', usecols=['signal_date', 'expected_disclosed_positions'],
                               parse_dates=['signal_date']).set_index('signal_date').iloc[:, 0]
    early_expectations = pd.read_csv(EARLY / 'early_disclosed_coverage.csv', parse_dates=['signal_date'])
    expectations.update(early_expectations.set_index('signal_date')['restored_disclosed'])
    dates = pd.read_csv(CALENDAR, usecols=['date', 'is_month_end', 'signal_at_utc'], parse_dates=['date'])
    dates = dates.loc[dates.date.between(config['first_signal'], cutoff)].set_index('date')
    dates['signal_at_utc'] = pd.to_datetime(dates.signal_at_utc, utc=True, format='mixed')
    assert dates.index.is_unique and dates.index.is_monotonic_increasing
    assert dates.index[-1] == cutoff and dates.is_month_end.iloc[-1]
    assert dates.loc[signals.signal_date, 'signal_at_utc'].reset_index(drop=True).eq(signals.signal_at_utc).all()

    holdings = pd.read_parquet(holdings_path, filters=[('report_date', '<=', cutoff),
                                                      ('available_at_utc', '<', public_limit)])
    proxies = pd.read_parquet(proxies_path, filters=[('meeting_date', '<=', cutoff),
                                                   ('available_at_utc', '<', public_limit)])
    quote_fields = ['date', 'ticker', 'source', 'close', 'adj_close']
    price_tickers = signals.provider_ticker.unique().tolist()
    prices = pd.read_parquet(ARCHIVE, columns=quote_fields,
                             filters=[('date', '>=', dates.index[0]), ('date', '<=', cutoff),
                                      ('ticker', 'in', price_tickers)])
    assert not prices.duplicated(['date', 'ticker']).any()
    nontrade = pd.read_csv(NONTRADE, usecols=['date', 'ticker'], parse_dates=['date'])
    nontrade = nontrade.loc[nontrade.date.le(cutoff) & nontrade.ticker.isin(price_tickers)]
    endings = pd.read_csv(SERIES_END, usecols=['label', 'last_day'], parse_dates=['last_day'])
    assert endings.label.is_unique
    endings = endings.loc[endings.last_day.le(cutoff)].set_index('label').last_day.to_dict()
    sources = frozen_manifest['configuration']['candidate_price_sources']
    return dates, signals, baseline, expectations, holdings, proxies, prices, nontrade, endings, sources, input_hashes


class Archive:
    def __init__(self, dates, ticker, prices, nontrade, endings, sources):
        self.dates = dates
        self.ticker_idx = {label: idx for idx, label in enumerate(ticker)}
        self.day_idx = {day: idx for idx, day in enumerate(dates.index)}
        self.endings = endings

        def pivot(frame, field):
            return frame.pivot(index='date', columns='ticker', values=field).reindex(index=dates.index, columns=ticker)

        self.close = pivot(prices, 'close').to_numpy()
        self.adjusted = pivot(prices, 'adj_close').to_numpy()
        source = pivot(prices.assign(source_code=prices.source.map({name: idx for idx, name in enumerate(sources)})),
                       'source_code')
        self.source_code = source.fillna(-1).to_numpy(dtype=np.int8)
        nontrade = nontrade.drop_duplicates(['date', 'ticker']).assign(flag=1)
        self.flagged = pivot(nontrade, 'flag').fillna(0).to_numpy(dtype=bool)
        self.present = pivot(prices.assign(present=1), 'present').fillna(0).to_numpy(dtype=bool)
        self.valid = ((self.source_code >= 0) & ~self.flagged & np.isfinite(self.close) & (self.close > 0)
                      & np.isfinite(self.adjusted) & (self.adjusted > 0))
        self.last_observed = np.max(np.where(self.valid, np.arange(len(dates))[:, None], -1), axis=0)

    def close_day(self, date):
        return int(self.dates.index.searchsorted(date, side='right') - 1)

    def path_problem(self, ticker, col, left, right):
        ending = self.endings.get(ticker)
        if ending is not None and self.dates.index[right] > ending:
            return 'archive_series_ending_terminal_unresolved'
        span = slice(left, right + 1)
        if self.flagged[span, col].any():
            return 'flagged_nontrade_or_no_verified_trade'
        if not self.present[span, col].all():
            if self.last_observed[col] < right:
                return 'archive_series_disappears_before_endpoint'
            return 'missing_close_in_path'
        if not self.valid[span, col].all():
            return 'inadmissible_archive_close_or_source'
        codes = self.source_code[span, col]
        if (codes != codes[0]).any():
            return 'archive_source_changes_in_path'
        return None


def index_records(frame, key):
    records = defaultdict(list)
    for item in frame.itertuples(index=False):
        records[getattr(item, key)].append(item)
    return records


class Evidence:
    def __init__(self, holdings, proxies, config):
        self.max_vanguard_days = config['max_days_to_vanguard_observation']
        self.max_spy_days = config['max_days_to_spy_valuation']
        self.signal_holdings = {(item.accession, item.holding_key): item for item in holdings.itertuples(index=False)}
        self.by_cusip = index_records(proxies, 'cusip')
        self.by_ticker = index_records(proxies, 'ticker')
        clean = holdings.loc[holdings.currency.eq('USD') & np.isfinite(holdings.price_reported)
                             & holdings.price_reported.gt(0)]
        exact = clean.loc[clean.cusip.notna() & ~clean.duplicated(['accession', 'cusip'], keep=False)]
        legacy = clean.loc[clean.cusip.isna() & ~clean.form.str.startswith('NPORT-P')
                           & ~clean.duplicated(['accession', 'issuer_key'], keep=False)]
        self.exact_valuations = index_records(exact, 'cusip')
        self.legacy_valuations = index_records(legacy, 'issuer_key')
        self.unique_names = set(zip(legacy.accession, legacy.holding_key))

    def candidates(self, row, endpoint):
        cusip = row.security_id.removeprefix('CUSIP.')
        holding = self.signal_holdings[(row.membership_accession, row.holding_key)]
        candidates = []
        for item in self.by_cusip[cusip]:
            if item.ticker == row.ticker and 0 <= (item.meeting_date - endpoint).days <= self.max_vanguard_days:
                candidates.append((item.available_at_utc, item.meeting_date, 'vanguard_exact_cusip_ticker', item))
        for item in self.exact_valuations[cusip]:
            if 0 <= (item.report_date - endpoint).days <= self.max_spy_days:
                candidates.append((item.available_at_utc, item.report_date, 'spy_exact_cusip_valuation', item))
        for item in self.legacy_valuations[holding.issuer_key]:
            if 0 <= (item.report_date - endpoint).days <= self.max_spy_days:
                candidates.append((item.available_at_utc, item.report_date, 'spy_legacy_name_valuation', item))
        return sorted(candidates, key=lambda item: (item[0], item[1], item[2], item[3].accession))

    def conflicts(self, row, date, known_at):
        cusip = row.security_id.removeprefix('CUSIP.')
        for item in [*self.by_cusip[cusip], *self.by_ticker[row.ticker]]:
            if (row.ticker_meeting_date <= item.meeting_date <= date and item.available_at_utc <= known_at
                    and (item.ticker != row.ticker or item.cusip != cusip)):
                return True
        return False

    def valuation_error(self, row, item, archive, col):
        start = self.signal_holdings[(row.membership_accession, row.holding_key)]
        cusip = row.security_id.removeprefix('CUSIP.')
        if start.cusip != cusip and (start.accession, start.holding_key) not in self.unique_names:
            return np.inf
        first = archive.close_day(start.report_date)
        last = archive.close_day(item.report_date)
        if first < 0 or not archive.valid[[first, last], col].all():
            return np.inf
        if start.currency != 'USD' or not np.isfinite(start.price_reported) or start.price_reported <= 0:
            return np.inf
        start_scale = archive.close[first, col] / start.price_reported
        end_scale = archive.close[last, col] / item.price_reported
        return abs(end_scale / start_scale - 1)


def outcomes(signals, dates, archive, evidence, matching_tolerance):
    # Per-row calculation gets only its originating signal. The following month's admission is unavailable here.
    monthly = dates.index[dates.is_month_end]
    following = dict(zip(monthly[:-1], monthly[1:]))
    rows = []
    for row in signals.itertuples(index=False):
        endpoint = following.get(row.signal_date)
        result = {'signal_date': row.signal_date, 'security_id': row.security_id,
                  'label_end_date': endpoint, 'label_available_at_utc': pd.NaT,
                  'provider_adjusted_return_proxy': np.nan, 'outcome_status': 'right_censored_development_cutoff',
                  'proof_kind': None, 'proof_accession': None, 'proof_observed_date': pd.NaT,
                  'proof_public_at_utc': pd.NaT, 'proof_scale_error': np.nan}
        rows.append(result)
        if endpoint is None:
            continue
        col = archive.ticker_idx[row.provider_ticker]
        left, right = archive.day_idx[row.signal_date], archive.day_idx[endpoint]
        problem = archive.path_problem(row.provider_ticker, col, left, right)
        if problem is not None:
            result['outcome_status'] = problem
            continue
        rejected = set()
        for known_at, observed_at, kind, item in evidence.candidates(row, endpoint):
            proof_end = archive.close_day(observed_at)
            if evidence.conflicts(row, observed_at, known_at):
                rejected.add('conflicting_dated_cusip_or_ticker')
                continue
            if archive.path_problem(row.provider_ticker, col, left, proof_end) is not None:
                rejected.add('archive_path_gap_before_corroboration')
                continue
            error = np.nan
            if kind != 'vanguard_exact_cusip_ticker':
                error = evidence.valuation_error(row, item, archive, col)
                if error > matching_tolerance:
                    rejected.add('spy_valuation_scale_not_corroborated')
                    continue
            result.update(outcome_status=OBSERVED, proof_kind=kind, proof_accession=item.accession,
                          proof_observed_date=observed_at, proof_public_at_utc=known_at, proof_scale_error=error,
                          label_available_at_utc=max(dates.at[endpoint, 'signal_at_utc'], known_at),
                          provider_adjusted_return_proxy=float(archive.adjusted[right, col] / archive.adjusted[left, col] - 1))
            break
        else:
            result['outcome_status'] = next((status for status in ('conflicting_dated_cusip_or_ticker',
                                                                  'archive_path_gap_before_corroboration',
                                                                  'spy_valuation_scale_not_corroborated')
                                             if status in rejected), 'no_right_hand_identity_corroboration_by_cutoff')
    return pd.DataFrame(rows)


def compare_benchmark(labels, baseline, signals, dates):
    comparison = labels.merge(signals[[*KEY, 'ticker', 'provider_ticker', 'signal_release']],
                              on=KEY, validate='one_to_one')
    previous = baseline.rename(columns={'outcome_status': 'frozen_outcome_status',
                                        'provider_adjusted_return_proxy': 'frozen_return_proxy',
                                        'label_available_at_utc': 'frozen_label_available_at_utc'})
    comparison = comparison.merge(previous, on=[*KEY, 'label_end_date'], how='left', validate='one_to_one')
    original = comparison.signal_release.eq('frozen_s02') & comparison.label_end_date.notna()
    assert comparison.frozen_outcome_status.notna().equals(original)
    old = comparison.frozen_outcome_status.eq(FROZEN_OBSERVED)
    new = comparison.outcome_status.eq(OBSERVED)
    both = comparison.loc[old & new]
    np.testing.assert_allclose(both.provider_adjusted_return_proxy, both.frozen_return_proxy, atol=0, rtol=0)
    comparison['release_comparison'] = np.select(
        (comparison.label_end_date.isna(), comparison.signal_release.eq('early_supplement'), old & new, new, old),
        ('right_censored_development_cutoff', 'early_supplement', 'observed_in_both',
         'newly_corroborated', 'frozen_only_uncorroborated'),
        default='unresolved_in_both')
    next_close = comparison.label_end_date.map(dates.signal_at_utc)
    comparison['proof_delay_days'] = (comparison.label_available_at_utc - next_close).dt.total_seconds() / 86400
    assert comparison.proof_delay_days.dropna().ge(0).all()
    assert comparison.proof_observed_date.loc[new].ge(comparison.label_end_date.loc[new]).all()
    assert comparison.proof_public_at_utc.loc[new].le(comparison.label_available_at_utc.loc[new]).all()
    return comparison


def summarize(comparison, monthly, expectations, dates):
    delay = comparison.proof_delay_days
    coverage = pd.DataFrame({'signal_date': monthly, 'disclosed': expectations.reindex(monthly).to_numpy()})
    old = comparison.frozen_outcome_status.eq(FROZEN_OBSERVED)
    new = comparison.outcome_status.eq(OBSERVED)
    second_end = comparison.label_end_date.map(dict(zip(monthly[:-1], monthly[1:])))
    second_end = second_end.map(dates.signal_at_utc)
    timing = comparison.assign(old=old, known=new, unknown=~new & comparison.label_end_date.notna(),
                               next_signal=delay.eq(0),
                               before_second_month_end=comparison.label_available_at_utc.lt(second_end))
    counts = timing.groupby('signal_date').agg(
        admitted_signals=('signal_release', 'size'), old_proxy=('old', 'sum'), corroborated_proxy=('known', 'sum'),
        unresolved=('unknown', 'sum'), known_at_outcome_end=('next_signal', 'sum'),
        known_before_second_month_end=('before_second_month_end', 'sum'),
    )
    coverage = coverage.join(counts, on='signal_date').fillna(0)
    coverage[counts.columns] = coverage[counts.columns].astype(int)
    coverage['right_censored'] = coverage.admitted_signals - coverage.corroborated_proxy - coverage.unresolved
    coverage['mature_corroborated_share'] = coverage.corroborated_proxy / (coverage.admitted_signals - coverage.right_censored)
    return coverage


def main():
    started = datetime.now(timezone.utc).isoformat()
    config = read_json(OUT / 'protocol.json')
    (dates, signals, baseline, expectations, holdings, proxies, prices,
     nontrade, endings, sources, input_hashes) = read_inputs(config)
    archive = Archive(dates, signals.provider_ticker.unique(), prices, nontrade, endings, sources)
    evidence = Evidence(holdings, proxies, config)
    labels = outcomes(signals, dates, archive, evidence, config['matching_tolerance'])
    comparison = compare_benchmark(labels, baseline, signals, dates)
    known = comparison.outcome_status.eq(OBSERVED)
    assert comparison.provider_adjusted_return_proxy.notna().equals(known)
    assert comparison.label_available_at_utc.notna().equals(known)
    assert comparison.label_end_date.dropna().le(pd.Timestamp(config['last_development_session'])).all()
    assert comparison.label_available_at_utc.dropna().lt(pd.Timestamp(config['last_development_publication_utc'])).all()
    monthly = dates.index[dates.is_month_end]
    coverage = summarize(comparison, monthly, expectations, dates)
    assert coverage.admitted_signals.sum() == len(signals)
    assert coverage.corroborated_proxy.sum() == known.sum()
    statuses = comparison.groupby(['signal_release', 'release_comparison', 'frozen_outcome_status', 'outcome_status'],
                                  dropna=False).size().rename('rows').reset_index()
    samples = comparison.loc[comparison.release_comparison.eq('newly_corroborated'),
                             [*KEY, 'ticker', 'provider_ticker', 'label_end_date', 'proof_kind', 'proof_accession',
                              'proof_observed_date', 'proof_public_at_utc', 'label_available_at_utc', 'frozen_outcome_status']]
    samples = samples.groupby('proof_kind', sort=True).head(5)
    LOCAL.mkdir(parents=True, exist_ok=True)
    files = {'coverage': OUT / 'coverage_by_signal.csv', 'statuses': OUT / 'dispositions.csv',
             'new_examples': OUT / 'corroboration_examples.csv', 'outcomes': LOCAL / 'comparison.parquet'}
    coverage.to_csv(files['coverage'], index=False)
    statuses.to_csv(files['statuses'], index=False)
    samples.to_csv(files['new_examples'], index=False)
    comparison.to_parquet(files['outcomes'], index=False)
    metrics = {
        'calendar_month_ends': len(monthly), 'eligible_rows': len(signals),
        'signals_with_any_admission': int(coverage.admitted_signals.gt(0).sum()),
        'corroborated_rows': int(known.sum()), 'frozen_comparator_observed': int(coverage.old_proxy.sum()),
        'retained_exact_return_parity': int(comparison.release_comparison.eq('observed_in_both').sum()),
        'newly_corroborated_by_frozen_comparator': int(comparison.release_comparison.eq('newly_corroborated').sum()),
        'frozen_only_no_new_corroboration': int(comparison.release_comparison.eq('frozen_only_uncorroborated').sum()),
        'early_supplement_corroborated': int((known & comparison.signal_release.eq('early_supplement')).sum()),
        'unresolved_mature': int(coverage.unresolved.sum()), 'right_censored': int(coverage.right_censored.sum()),
        'corroboration_by_kind': comparison.proof_kind.value_counts().to_dict(),
        'delay_days_quantiles_0_50_90_100': comparison.proof_delay_days.quantile([0, .5, .9, 1]).tolist(),
        'known_at_outcome_end': int(coverage.known_at_outcome_end.sum()),
        'known_before_second_month_end': int(coverage.known_before_second_month_end.sum()),
        'models_fit': 0,
    }
    manifest = read_json(ROOT / 'research/contracts/experiment_template.json')
    manifest.update(run_id=config['id'], status='executed', question_id='S02.2/S02.3', stage='development',
                    reason_for_run='Audit analytical outcomes without subsequent signal eligibility',
                    protocol_id=config['id'], code_version_or_hash=digest(Path(__file__)),
                    data_period=[str(monthly[0].date()), str(monthly[-1].date())], fit_label_cutoff=None,
                    configuration=config, input_hashes=input_hashes, started_at=started,
                    ended_at=datetime.now(timezone.utc).isoformat(), metrics=metrics,
                    outputs={path.relative_to(ROOT).as_posix(): digest(path) for path in files.values()})
    manifest['review']['unresolved'] = ['historical_first_vintage', 'cash and successor rights for terminal events',
                                        'early admissions coverage before 2004', 'timely quote labels for S05']
    write_json(OUT / 'run.json', manifest)
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    main()

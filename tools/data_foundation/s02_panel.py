"""Assemble the continuous S02 panel from dated, checked admission passes."""

from datetime import datetime, timezone
from pathlib import Path
from hashlib import sha256
import json
import platform
import re

import numpy as np
import pandas as pd
import pyarrow


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / 'research/data_foundation/s02'
WORK = ROOT / '.research_work/long_history/data_foundation_s02'
KEY = ['signal_date', 'security_id']
BASE = 'research/stages/s02/final'
FOLLOW = 'research/stages/s02/followup'
SECOND = 'research/stages/s02/secondpass'
FROZEN = 'research/stage_close/s02'
LOCAL_SECOND = '.research_work/long_history/s02_secondpass'
SESSION_FILE = 'data/long_history/market/sessions.csv'
ARCHIVE = '.research_work/long_history/prices/johnbrick_prices.parquet'
NONTRADE = '.research_work/long_history/universe/source/johnbrick_no_trade_days.csv'
EPISODES = 'research/long_history/spy_stress_periods.csv'
VINTAGE = 'data/long_history/prices/member_price_manifest.json'
PUBLISHED = 'observed_saved_snapshot_proxy'
ETRADE = '0001193125-04-147289'
FEATURES = [*(f'momentum_{d}' for d in (21, 63, 126, 252)),
            *(f'volatility_{d}_annualized' for d in (21, 63)), 'drawdown_252']
ADMISSION_FIELDS = [*KEY, 'signal_at_utc', 'membership_cohort', 'membership_accession',
                    'membership_report_date', 'membership_available_at_utc', 'issuer_name', 'issue_title',
                    'currency', 'ticker', 'provider_ticker', 'ticker_evidence_accession', 'ticker_observed_date',
                    'ticker_known_at_utc', 'cusip_evidence_accession', 'cusip_known_at_utc',
                    'warmup_sessions', 'anchor_count', 'oldest_anchor', 'admission_pass', 'source_release']


def read_json(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def checksum(path):
    result = sha256()
    with path.open('rb') as fh:
        for chunk in iter(lambda: fh.read(4 * 1024 * 1024), b''):
            result.update(chunk)
    return result.hexdigest()


class Inputs:
    def __init__(self):
        self.receipts = {}

    def read(self, path, manifest=None, expected_key=None, section='outputs'):
        path = (ROOT / path).resolve()
        key = path.relative_to(ROOT).as_posix()
        expected = None
        if manifest is not None:
            expected = read_json(self.read(manifest))[section][expected_key or key]
        if key not in self.receipts:
            self.receipts[key] = checksum(path)
        current = self.receipts[key]
        if expected is not None and current != expected:
            raise ValueError(f'Input differs from the previous run: {key}')
        return path


def symbol(value):
    return value.upper().strip().replace('.', '-').replace('/', '-')


def issuer(value):
    cleaned = re.sub(r'\(The\)|\*', ' ', value, flags=re.I)
    cleaned = re.sub(r'\(([A-Z])\)', r' CLASS \1 ', cleaned, flags=re.I)
    tokens = re.findall(r'[A-Z0-9]+', re.sub(r'[.,]', '', cleaned.upper()).replace('&', ' AND '))
    suffixes = {'INC', 'CORP', 'CORPORATION', 'CO', 'COMPANY', 'LTD', 'LIMITED', 'PLC'}
    return ' '.join('CLASS' if word == 'CL' else word for word in tokens if word not in suffixes).removeprefix('THE ')


def load_admission_candidates(source):
    history = read_json(source.read(f'{FROZEN}/historical_source_manifest.json'))
    report_dates = {item['accession']: item['report_date'] for item in history['old_spy']}
    base = pd.read_parquet(source.read(f'{BASE}/local/admission_keys.parquet', f'{BASE}/run.json'))
    base['ticker_observed_date'] = base.ticker_meeting_date.fillna(base.ticker_report_date)
    base['cusip_evidence_accession'] = base.ticker_evidence_accession
    base['cusip_known_at_utc'] = base.ticker_known_at_utc
    base['admission_pass'] = 's02_final'
    base['source_release'] = base.release
    candidate_batches = {'s02_final': base}
    files = [
        ('13f', f'{FOLLOW}/local/early_admissions.parquet', f'{FOLLOW}/run.json', 'local/early_admissions.parquet'),
        ('prospectus', f'{LOCAL_SECOND}/pass1_admission.parquet', f'{SECOND}/pass1/run.json', None),
        ('prospectus_1998_anchor', f'{LOCAL_SECOND}/pass2_additions.parquet', f'{SECOND}/pass2/run.json', None),
        *((name, WORK / f'{name}_admission.parquet', OUT / 'sp_archive_run.json', None)
          for name in ('sp_index_archive', 'etrade_13f', 'etrade_sp_index_archive')),
    ]
    for name, path, manifest, key in files:
        frame = pd.read_parquet(source.read(path, manifest, key)).query('analytical_eligible').copy()
        frame = frame.rename(columns={'ticker_accession': 'ticker_evidence_accession',
                                      'ticker_available_at_utc': 'ticker_known_at_utc',
                                      'cusip_accession': 'cusip_evidence_accession',
                                      'cusip_available_at_utc': 'cusip_known_at_utc'})
        if 'cusip_evidence_accession' not in frame:
            frame['cusip_evidence_accession'] = frame.ticker_evidence_accession
            frame['cusip_known_at_utc'] = frame.ticker_known_at_utc
        if 'membership_report_date' not in frame:
            frame['membership_report_date'] = pd.to_datetime(frame.membership_accession.map(report_dates))
        if 'anchor_count' not in frame:
            frame['anchor_count'] = frame.anchor_dates.str.count(r'\|') + 1
        frame['admission_pass'] = name
        frame['source_release'] = name
        frame['issue_title'] = frame.issuer_name
        candidate_batches[name] = frame

    candidates = pd.concat([x.assign(membership_cohort=np.where(x.membership_accession.eq(ETRADE), 'E_TRADE', 'SPY'))[
        ADMISSION_FIELDS] for x in candidate_batches.values()], ignore_index=True)
    assert candidates.security_id.str.fullmatch(r'CUSIP\.[0-9A-Z*@#]{9}').all()
    assert candidates.currency.eq('USD').all() and candidates.warmup_sessions.eq(253).all()
    assert candidates.anchor_count.ge(2).all()
    assert candidates.membership_report_date.le(candidates.signal_date).all()
    assert candidates.ticker_observed_date.fillna(candidates.signal_date).le(candidates.signal_date).all()
    for field in ['membership_available_at_utc', 'ticker_known_at_utc', 'cusip_known_at_utc']:
        assert candidates[field].notna().all() and candidates[field].le(candidates.signal_at_utc).all(), field
    return candidates


def assemble(candidates, config):
    priority = [*config['archive_symbol_priority'], 'etrade_13f', 'etrade_sp_index_archive']
    ordered = candidates.assign(priority=candidates.admission_pass.map({key: i for i, key in enumerate(priority)}))
    assert ordered.priority.notna().all()
    ordered = ordered.sort_values(['signal_date', 'priority', 'security_id'])
    accepted, review = [], []
    for signal, group in ordered.groupby('signal_date', sort=False):
        preferred = group.iloc[0].membership_accession
        seen_by_issuer, seen_by_security, seen_by_provider, seen_by_ticker = {}, {}, {}, {}
        for row in group.itertuples():
            issuer_key, ticker_key = issuer(row.issuer_name), symbol(row.ticker)
            previous = seen_by_security.get(row.security_id)
            symbol_owner = seen_by_ticker.get(ticker_key)
            quote_owner = seen_by_provider.get(row.provider_ticker)
            name_owner = seen_by_issuer.get(issuer_key)
            chosen = None
            if row.membership_accession != preferred:
                decision = 'different_fund_disclosure'
            elif previous is not None:
                chosen = previous
                decision = ('matching_duplicate' if (symbol(previous.ticker) == ticker_key and
                                                      previous.provider_ticker == row.provider_ticker)
                            else 'conflicting_duplicate')
            elif symbol_owner is not None or quote_owner is not None:
                decision = 'ticker_or_archive_series_already_in_use'
                chosen = symbol_owner or quote_owner
            elif name_owner is not None and row.admission_pass != 's02_final':
                decision = 'normalized_holding_name_already_in_use'
                chosen = name_owner
            else:
                accepted.append(row.Index)
                seen_by_security[row.security_id] = row
                seen_by_provider[row.provider_ticker] = row
                seen_by_ticker[ticker_key] = row
                seen_by_issuer[issuer_key] = row
                continue
            review.append((signal, row.security_id, row.ticker, row.provider_ticker, row.admission_pass,
                           row.membership_accession, decision, chosen.security_id if chosen else None,
                           chosen.admission_pass if chosen else None))
    dispositions = ['signal_date', 'security_id', 'ticker', 'provider_ticker', 'admission_pass',
                    'membership_accession', 'decision', 'chosen_security_id', 'chosen_admission_pass']
    admitted = candidates.loc[accepted].sort_values(KEY).reset_index(drop=True)
    assert not admitted.duplicated(KEY).any()
    assert not admitted.duplicated(['signal_date', 'provider_ticker']).any()
    assert admitted.groupby('signal_date').membership_accession.nunique().eq(1).all()
    return admitted, pd.DataFrame(review, columns=dispositions)


def read_calendar(source, config):
    calendar = pd.read_csv(source.read(SESSION_FILE, f'{BASE}/run.json', section='input_hashes'),
                           usecols=['date', 'is_month_end', 'signal_at_utc', 'daily_bar_available_at_utc'],
                           parse_dates=['date']).set_index('date')
    calendar['signal_at_utc'] = pd.to_datetime(calendar.signal_at_utc, utc=True, format='mixed')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    grid = calendar.loc[config['target_start']:config['target_end']].query('is_month_end').copy()
    assert len(grid) == 312 and grid.index.to_period('M').is_unique
    return calendar, grid


def read_price_matrices(source, development, calendar, cut):
    archive = source.read(ARCHIVE, f'{BASE}/run.json', section='input_hashes')
    prices = pd.read_parquet(archive, columns=['date', 'ticker', 'close', 'adj_close', 'source'], filters=[
        ('date', '>=', calendar.index[0]), ('date', '<=', cut), ('ticker', 'in', development.provider_ticker.unique().tolist()),
    ])
    flags = pd.read_csv(source.read(NONTRADE, f'{BASE}/run.json', section='input_hashes'),
                        usecols=['date', 'ticker'], parse_dates=['date']).drop_duplicates()
    allowed = read_json(source.read(f'{FROZEN}/protocol.json'))['candidate_price_sources']
    prices = prices.merge(flags.assign(nontrade=True), on=['date', 'ticker'], how='left', validate='one_to_one')
    valid = prices.nontrade.isna() & prices.source.isin(allowed) & (
        np.isfinite(prices.close) & prices.close.gt(0) & np.isfinite(prices.adj_close) & prices.adj_close.gt(0))
    prices = prices.loc[valid]
    sources = prices.pivot(index='date', columns='ticker', values='source').reindex(calendar.index)
    closing = prices.pivot(index='date', columns='ticker', values='adj_close').reindex(calendar.index)
    return sources, closing


def calculate_features(development, calendar, sources, closing, warmup):
    summaries, tables = [], []
    for signal, rows in development.groupby('signal_date'):
        right = calendar.index.get_loc(signal) + 1
        left = right - warmup
        assert left >= 0 and rows.oldest_anchor.le(calendar.index[left]).all()
        tickers = rows.provider_ticker.tolist()
        prices = closing.iloc[left:right][tickers].to_numpy()
        assert prices.shape == (warmup, len(rows)) and np.isfinite(prices).all()
        fields = rows[KEY].copy()
        for lag in (21, 63, 126, 252):
            fields[f'momentum_{lag}'] = prices[-1] / prices[-1 - lag] - 1
        relative = prices[1:] / prices[:-1] - 1
        for lag in (21, 63):
            fields[f'volatility_{lag}_annualized'] = relative[-lag:].std(ddof=1, axis=0) * np.sqrt(252)
        fields['drawdown_252'] = prices[-1] / prices[-252:].max(axis=0) - 1
        tables.append(fields)
        source_rows = sources.iloc[left:right][tickers].to_numpy()
        statuses = rows[KEY + ['provider_ticker']].copy()
        statuses['signal_quote_source'] = source_rows[-1]
        statuses['warmup_source_switch'] = (source_rows != source_rows[-1:]).any(axis=0)
        statuses['first_warmup_session'] = calendar.index[left]
        statuses['first_vintage_verified'] = False
        statuses['next_session_quote_observed'] = (
            closing.iloc[right][tickers].notna().to_numpy() if right < len(calendar) else pd.NA)
        summaries.append(statuses)
    return pd.concat(tables, ignore_index=True), pd.concat(summaries, ignore_index=True)


def load_development_outcomes(source, development, development_grid, sources, closing):
    base = pd.read_parquet(source.read(f'{BASE}/local/development_proxies.parquet', f'{BASE}/run.json'))
    base = base.rename(columns={'snapshot_status': 'status', 'assumed_available_at_utc': 'available_at_utc'})
    files = [
        ('13f', f'{FOLLOW}/local/early_outcomes.parquet', f'{FOLLOW}/run.json', 'local/early_outcomes.parquet'),
        ('prospectus', f'{LOCAL_SECOND}/pass1_outcomes.parquet', f'{SECOND}/pass1/run.json', None),
        ('prospectus_1998_anchor', f'{LOCAL_SECOND}/pass2_outcomes.parquet', f'{SECOND}/pass2/run.json', None),
        *((name, WORK / f'{name}_outcomes.parquet', OUT / 'sp_archive_run.json', None)
          for name in ('sp_index_archive', 'etrade_13f', 'etrade_sp_index_archive')),
    ]
    frames = [base.assign(admission_pass='s02_final')]
    for name, path, manifest, key in files:
        frame = pd.read_parquet(source.read(path, manifest, key)).rename(
            columns={'label_assumed_at_utc': 'available_at_utc'})
        frames.append(frame.assign(admission_pass=name))
    fields = [*KEY, 'admission_pass', 'provider_ticker']
    outcomes = development[fields].merge(pd.concat(frames, ignore_index=True), on=fields, how='left',
                                         validate='one_to_one', indicator=True)
    assert outcomes._merge.eq('both').all()
    next_signal = dict(zip(development_grid.index[:-1], development_grid.index[1:]))
    assert outcomes.signal_date.map(next_signal).equals(outcomes.label_end_date)
    observed = outcomes.provider_adjusted_return_proxy.notna()
    assert observed.equals(outcomes.available_at_utc.notna())
    for (signal, endpoint), rows in outcomes.loc[observed].groupby(['signal_date', 'label_end_date']):
        path = closing.loc[signal:endpoint, rows.provider_ticker.tolist()].to_numpy()
        assert np.isfinite(path).all()
        src = sources.loc[signal:endpoint, rows.provider_ticker.tolist()].to_numpy()
        assert (src == src[:1]).all()
        np.testing.assert_array_equal(path[-1] / path[0] - 1, rows.provider_adjusted_return_proxy.to_numpy())
    outcomes['outcome_category'] = np.select([observed, outcomes.label_end_date.isna()],
                                             ['observed_archive_proxy', 'right_censored'], default='unknown')
    output = [*fields, 'label_end_date', 'available_at_utc', 'outcome_category', 'status',
              'provider_adjusted_return_proxy', 'positive_late_corroboration', 'prior_corroboration_utc',
              'retro_audit_disputed']
    return outcomes[output]


def coverage_table(source, grid, admissions, outcomes, quotes, config):
    baseline = pd.read_csv(source.read(f'{BASE}/coverage_2000_2025.csv', f'{BASE}/run.json'),
                           parse_dates=['signal_date']).set_index('signal_date')
    old_count = pd.read_csv(source.read(f'{SECOND}/coverage_312.csv'), parse_dates=['signal_date']).set_index('signal_date')
    result = grid[['signal_at_utc']].copy()
    result.index.name = 'signal_date'
    result['expected_spy_positions'] = baseline.expected_disclosed_positions.astype('int64')
    early = pd.read_csv(source.read(f'{FOLLOW}/coverage_by_signal.csv', f'{FOLLOW}/run.json', 'coverage_by_signal.csv'),
                        parse_dates=['signal_date']).set_index('signal_date')['disclosed']
    result['expected_spy_positions'] = result.expected_spy_positions.combine(early, max)
    result['expected_cohort_positions'] = result.expected_spy_positions
    result['membership_cohort'] = 'SPY'
    alt = admissions.loc[admissions.membership_cohort.eq('E_TRADE'), 'signal_date'].unique()
    assert len(alt) == 1 and result.loc[alt, 'expected_spy_positions'].eq(0).all()
    alt_evidence = read_json(source.read(OUT / 'sp_archive_run.json'))['alternate_cohort']
    result.loc[alt, 'expected_cohort_positions'] = alt_evidence['positions']
    result.loc[alt, 'membership_cohort'] = 'E_TRADE'
    result['baseline_spy_admitted'] = old_count.combined_admissions
    result['admitted'] = admissions.groupby('signal_date').size().reindex(grid.index, fill_value=0)
    assert result.admitted.le(result.expected_cohort_positions).all()
    result['unadmitted_disclosed'] = result.expected_cohort_positions - result.admitted
    result['admitted_fraction'] = result.admitted / result.expected_cohort_positions.replace(0, np.nan)
    result['passes_200'] = result.admitted.ge(config['minimum_issue_count_for_wide_coverage'])
    counts = outcomes.groupby(['signal_date', 'outcome_category']).size().unstack(fill_value=0)
    scope = result.index <= config['development_end']
    for field in ['observed_archive_proxy', 'right_censored', 'unknown']:
        result[field] = counts[field].reindex(grid.index, fill_value=0).astype('Int64').where(scope)
    result['next_session_quote_observed'] = quotes.groupby('signal_date').next_session_quote_observed.sum(
        min_count=1).reindex(grid.index).astype('Int64')
    result['mature_proxy_fraction'] = result.observed_archive_proxy / (
        result.observed_archive_proxy + result.unknown).replace(0, np.nan)
    result['passes_development_coverage_diagnostic'] = (result.passes_200 & result.mature_proxy_fraction.ge(
        config['minimum_development_proxy_fraction_for_diagnostics'])).astype('boolean').where(scope)
    result['outcome_scope'] = np.where(scope, 'development', 'coverage_only')
    assert result.loc[scope, ['observed_archive_proxy', 'right_censored', 'unknown']].sum(axis=1).equals(
        result.loc[scope, 'admitted'].astype('Int64'))
    return result


def summarized_coverage(segment):
    labels = segment[['observed_archive_proxy', 'unknown', 'right_censored']].sum(min_count=1)
    return {'months': len(segment), 'months_with_admissions': int(segment.admitted.gt(0).sum()),
            'months_at_least_200': int(segment.passes_200.sum()), 'minimum_admitted': int(segment.admitted.min()),
            'median_admitted': float(segment.admitted.median()), 'maximum_admitted': int(segment.admitted.max()),
            'admitted_total': int(segment.admitted.sum()), 'expected_total': int(segment.expected_cohort_positions.sum()),
            'observed_archive_proxy': labels.observed_archive_proxy, 'unknown': labels.unknown,
            'right_censored': labels.right_censored}


def coverage_blocks(coverage):
    outputs = []
    for series, condition in (
        ('any_SPY_admission', coverage.admitted.gt(0) & coverage.membership_cohort.eq('SPY')),
        ('any_disclosed_cohort_admission', coverage.admitted.gt(0)),
        ('wide_SPY', coverage.passes_200 & coverage.membership_cohort.eq('SPY')),
        ('wide_disclosed_cohort', coverage.passes_200),
        ('wide_and_development_proxy_95pct', coverage.passes_development_coverage_diagnostic.fillna(False)),
    ):
        groups = condition.ne(condition.shift()).cumsum()
        for _, span in coverage.loc[condition].groupby(groups[condition]):
            outputs.append({'series': series, 'first_signal': span.index.min(), 'last_signal': span.index.max(),
                            'months': len(span), 'minimum_admitted': int(span.admitted.min()),
                            'maximum_admitted': int(span.admitted.max())})
    return pd.DataFrame(outputs)


def run():
    started = datetime.now(timezone.utc).isoformat()
    source = Inputs()
    config = read_json(source.read(OUT / 'protocol.json'))
    calendar, grid = read_calendar(source, config)
    candidates = load_admission_candidates(source)
    ordered, review = assemble(candidates, config)
    cut = pd.Timestamp(config['development_end'])
    development = ordered.loc[ordered.signal_date.le(cut)].copy()
    source_vintage = read_json(source.read(VINTAGE))
    dev_calendar = calendar.loc[:cut]
    quote_sources, quote_closes = read_price_matrices(source, development, dev_calendar, cut)
    features, quotes = calculate_features(development, dev_calendar, quote_sources, quote_closes, config['warmup_sessions'])
    outcomes = load_development_outcomes(source, development, grid.loc[:cut], quote_sources, quote_closes)
    coverage = coverage_table(source, grid, ordered, outcomes, quotes, config)
    episodes = pd.read_csv(source.read(EPISODES), parse_dates=['start', 'end'])
    yearly = [{'year': year, **summarized_coverage(frame)} for year, frame in coverage.groupby(coverage.index.year)]
    episodic = [{'episode': row.episode, 'start': row.start, 'end': row.end,
                 **summarized_coverage(coverage.loc[row.start:row.end])} for row in episodes.itertuples(index=False)]
    vintage = quotes.assign(year=quotes.signal_date.dt.year).groupby(['year', 'signal_quote_source']).agg(
        signal_closes=('signal_date', 'size'), warmup_source_switches=('warmup_source_switch', 'sum'),
        first_vintages_verified=('first_vintage_verified', 'sum')).reset_index()
    outputs = {}
    for name, frame in [('admissions', ordered), ('price_features', features), ('development_outcomes', outcomes),
                        ('development_quote_receipts', quotes)]:
        path = OUT / f'{name}.parquet'
        frame.to_parquet(path, index=False)
        outputs[path.relative_to(ROOT).as_posix()] = checksum(path)
    summaries = [('coverage_by_month', coverage.reset_index()), ('coverage_by_year', pd.DataFrame(yearly)),
                 ('coverage_by_episode', pd.DataFrame(episodic)), ('coverage_blocks', coverage_blocks(coverage)),
                 ('price_vintage_by_year', vintage), ('selection_review', review)]
    for name, frame in summaries:
        path = OUT / f'{name}.csv'
        frame.to_csv(path, index=False)
        outputs[path.relative_to(ROOT).as_posix()] = checksum(path)
    receipt = read_json(source.read('research/contracts/experiment_template.json'))
    receipt.update(run_id=config['id'], status='analytical_only', question_id='S02.1-S02.3', protocol_id=config['id'],
                   reason_for_run='Materialize the greatest dated coverage across retained samples and new primary archive evidence',
                   stage='development', configuration=config, seed=None, started_at=started,
                   fit_label_cutoff=config['development_end'],
                   ended_at=datetime.now(timezone.utc).isoformat(), code_version_or_hash=checksum(Path(__file__)),
                   input_hashes=source.receipts, outputs=outputs, data_period=[config['target_start'], config['target_end']],
                   metrics={'candidate_rows': len(candidates), 'admitted_rows': len(ordered),
                            'issue_keys': ordered.security_id.nunique(), 'development_features': len(features),
                            'development_outcomes': outcomes.outcome_category.value_counts().to_dict(),
                            'rows_by_pass': ordered.admission_pass.value_counts().to_dict(),
                            'review_decisions': review.decision.value_counts().to_dict(),
                            'wide_dates': int(coverage.passes_200.sum()),
                            'nonempty_dates': int(coverage.admitted.gt(0).sum()),
                            'post_development_coverage_rows': len(ordered) - len(development),
                            'first_historical_price_vintages_verified': 0,
                            'post_development_outcomes': 0, 'model_fits': 0},
                   archive_audit_started_at_utc=source_vintage['started_at'],
                   archive_source_links=source_vintage['source_links'],
                   runtime={'python': platform.python_version(), 'pandas': pd.__version__, 'pyarrow': pyarrow.__version__})
    (OUT / 'run.json').write_text(json.dumps(receipt, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(receipt['metrics'], indent=2))


if __name__ == '__main__':
    run()

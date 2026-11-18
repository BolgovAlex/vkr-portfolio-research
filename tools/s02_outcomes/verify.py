"""Verify outcome arithmetic, primary documents and publication-time replay."""

import json
import sys

import numpy as np
import pandas as pd

import build as audit


sys.path.insert(0, str(audit.ROOT / 'tools/stage_close/s02'))
from parse_filings import normalize_name, parse_nport, parse_old_spy, parse_proxy


def source_records():
    source = audit.read_json(audit.FROZEN / 'source_manifest.json')
    history = audit.read_json(audit.FROZEN / 'historical_source_manifest.json')
    return {item['accession']: item for item in [*source['nport'], *history['old_spy'], *history['vanguard_500_proxy']]}


def primary_rows(record):
    if record['form'] == 'N-PX':
        return parse_proxy(record)
    if record['form'].startswith('NPORT-P'):
        return parse_nport(record)
    holdings, quality = parse_old_spy(record)
    assert quality['exact_total_match']
    return holdings


def check_actual_rows(sample, prices, holdings, dates, sources, tolerance):
    records = source_records()
    reconstructed = {}
    sources_checked = {}
    sample_archive = prices.loc[prices.ticker.isin(sample.provider_ticker)].set_index(['ticker', 'date']).sort_index()
    signal_holdings = holdings.set_index(['accession', 'holding_key'])
    for row in sample.itertuples(index=False):
        if row.proof_accession not in reconstructed:
            record = records[row.proof_accession]
            reconstructed[row.proof_accession] = primary_rows(record)
            sources_checked[row.proof_accession] = {k: record[k] for k in ('url', 'sha256')}
        proof = reconstructed[row.proof_accession]
        cusip = row.security_id.removeprefix('CUSIP.')
        provider = sample_archive.loc[row.provider_ticker]
        path = provider.reindex(dates.loc[row.signal_date:row.label_end_date].index)
        assert len(path) > 15 and path.source.nunique() == 1 and path.source.iloc[0] in sources
        assert np.isfinite(path[['close', 'adj_close']]).all().all() and (path[['close', 'adj_close']] > 0).all().all()
        assert row.provider_adjusted_return_proxy == path.adj_close.iloc[-1] / path.adj_close.iloc[0] - 1
        if row.proof_kind == 'vanguard_exact_cusip_ticker':
            matching = [item for item in proof if item['cusip'] == cusip and item['ticker'] == row.ticker
                        and item['meeting_date'] == row.proof_observed_date]
            assert matching
        else:
            first = signal_holdings.loc[(row.membership_accession, row.holding_key)]
            if row.proof_kind == 'spy_exact_cusip_valuation':
                matching = [item for item in proof if item['cusip'] == cusip]
            else:
                matching = [item for item in proof if normalize_name(item['issuer_name']) == first.issuer_key]
            assert len(matching) == 1 and matching[0]['report_date'] == row.proof_observed_date
            item = matching[0]
            prior_close = provider.at[dates.index.asof(first.report_date), 'close']
            proof_close = provider.at[dates.index.asof(item['report_date']), 'close']
            scales = [prior_close * first.shares / first.value_usd, proof_close * item['shares'] / item['value_usd']]
            independently_calculated = abs(scales[1] / scales[0] - 1)
            assert independently_calculated <= tolerance
            np.testing.assert_allclose(independently_calculated, row.proof_scale_error, atol=1e-12, rtol=0)
        public_at = matching[0]['available_at_utc']
        assert row.proof_public_at_utc == public_at
        assert row.label_available_at_utc == max(public_at, dates.at[row.label_end_date, 'signal_at_utc'])
    return sources_checked


def check_prefix(cutoff, comparison, signals, dates, holdings, proxies, prices, nontrade, endings,
                 sources, config):
    timestamp = dates.at[cutoff, 'signal_at_utc']
    positive = comparison.loc[comparison.label_available_at_utc.lt(timestamp)]
    sample = positive.groupby('proof_kind', group_keys=False).tail(12)
    # An input consisting solely of these earlier signals tests that no later admission is required.
    sample_signals = signals.merge(sample[audit.KEY], on=audit.KEY, validate='one_to_one')
    sample_tickers = sample_signals.provider_ticker.unique()
    prefix_prices = prices.loc[prices.date.le(cutoff) & prices.ticker.isin(sample_tickers)]
    prefix_holdings = holdings.loc[holdings.available_at_utc.lt(timestamp) & holdings.report_date.le(cutoff)]
    prefix_proxies = proxies.loc[proxies.available_at_utc.lt(timestamp) & proxies.meeting_date.le(cutoff)]
    prefix_archive = audit.Archive(dates.loc[:cutoff], sample_tickers, prefix_prices,
                                   nontrade.loc[nontrade.date.le(cutoff)], endings, sources)
    prefix_proof = audit.Evidence(prefix_holdings, prefix_proxies, config)
    replay = audit.outcomes(sample_signals, dates.loc[:cutoff], prefix_archive, prefix_proof, config['matching_tolerance'])
    order = lambda frame: frame[replay.columns].sort_values(audit.KEY).reset_index(drop=True)
    pd.testing.assert_frame_equal(order(replay), order(sample))

    pending = comparison.loc[comparison.label_end_date.le(cutoff) & comparison.label_available_at_utc.gt(timestamp)].head(24)
    pending_signals = signals.merge(pending[audit.KEY], on=audit.KEY, validate='one_to_one')
    if not pending_signals.empty:
        pending_tickers = pending_signals.provider_ticker.unique()
        pending_archive = audit.Archive(dates.loc[:cutoff], pending_tickers,
                                        prices.loc[prices.date.le(cutoff) & prices.ticker.isin(pending_tickers)],
                                        nontrade.loc[nontrade.date.le(cutoff)], endings, sources)
        pending_replay = audit.outcomes(pending_signals, dates.loc[:cutoff], pending_archive, prefix_proof,
                                        config['matching_tolerance'])
        assert pending_replay.provider_adjusted_return_proxy.isna().all()
        assert pending_replay.label_available_at_utc.isna().all()
    return {'cutoff': str(cutoff.date()), 'released_before_cutoff': len(replay),
            'published_after_cutoff_and_withheld': len(pending_signals)}


def check_terminal(comparison):
    path = audit.OUT / 'terminal_cases.csv'
    cases = pd.read_csv(path, parse_dates=['signal_date', 'label_end_date', 'effective_date'])
    checked = cases.merge(comparison[[*audit.KEY, 'label_end_date', 'provider_ticker', 'outcome_status',
                                      'provider_adjusted_return_proxy']],
                          on=[*audit.KEY, 'label_end_date', 'provider_ticker'], validate='one_to_one')
    assert len(cases) == len(checked)
    assert checked.signal_date.lt(checked.effective_date).all() and checked.effective_date.le(checked.label_end_date).all()
    assert checked.outcome_status.isin(['archive_series_ending_terminal_unresolved',
                                        'archive_series_disappears_before_endpoint']).all()
    assert checked.provider_adjusted_return_proxy.isna().all()
    return len(checked)


def describe_recovered(comparison, dates):
    eligibility = pd.read_parquet(audit.FROZEN / 'local/eligibility.parquet',
                                  columns=[*audit.KEY, 'status'],
                                  filters=[('signal_date', '<=', dates.index.max())])
    next_key = ['label_end_date', 'security_id']
    eligibility = eligibility.rename(columns={'signal_date': 'label_end_date'})
    next_status = eligibility.groupby(next_key).status.agg(lambda values: '|'.join(sorted(set(values))))
    recovered = comparison.loc[comparison.release_comparison.eq('newly_corroborated')]
    recovered = recovered.join(next_status.rename('next_status'), on=next_key)
    assert len(recovered) == comparison.release_comparison.eq('newly_corroborated').sum()
    return recovered.next_status.fillna('no_resolved_same_cusip_row_at_next_frozen_signal').value_counts().to_dict()


def main():
    config = audit.read_json(audit.OUT / 'protocol.json')
    run = audit.read_json(audit.OUT / 'run.json')
    assert run['code_version_or_hash'] == audit.digest(audit.OUT.parents[1] / 'tools/s02_outcomes/build.py')
    for name, checksum in run['outputs'].items():
        assert audit.digest(audit.ROOT / name) == checksum
    (dates, signals, baseline, _, holdings, proxies, prices, nontrade, endings,
     sources, input_hashes) = audit.read_inputs(config)
    assert run['input_hashes'] == input_hashes
    comparison = pd.read_parquet(audit.LOCAL / 'comparison.parquet')
    assert len(comparison) == len(signals) == run['metrics']['eligible_rows']
    pd.testing.assert_frame_equal(comparison[audit.KEY], signals[audit.KEY])
    selected = comparison.loc[comparison.outcome_status.eq(audit.OBSERVED)]
    sample = selected.groupby(['proof_kind', 'release_comparison'], group_keys=False).head(6)
    sample = sample.merge(signals[[*audit.KEY, 'membership_accession', 'holding_key']], on=audit.KEY, validate='one_to_one')
    receipts = check_actual_rows(sample, prices, holdings, dates, sources, config['matching_tolerance'])
    replay = [check_prefix(pd.Timestamp(day), comparison, signals, dates, holdings, proxies, prices, nontrade,
                           endings, sources, config) for day in ('2008-12-31', '2014-12-31', '2020-12-31', '2021-11-30')]
    terminal = check_terminal(comparison)
    frozen_parity = comparison.loc[comparison.release_comparison.eq('observed_in_both')]
    check = frozen_parity.merge(baseline, on=[*audit.KEY, 'label_end_date'], suffixes=('_new', '_old'), validate='one_to_one')
    assert check.provider_adjusted_return_proxy_new.eq(check.provider_adjusted_return_proxy_old).all()
    assert comparison.loc[comparison.label_end_date.isna(), 'signal_date'].eq(dates.index.max()).all()
    report = {'status': 'passed', 'original_admission_rows_unchanged': len(signals),
              'case_replays': replay, 'raw_edgar_sample_rows': len(sample), 'reparsed_edgar_documents': receipts,
              'old_and_new_close_return_exact_match': len(check), 'primary_terminal_cases_without_imputed_returns': terminal,
              'prior_gate_statuses_for_recovered_rows': describe_recovered(comparison, dates),
              'verification_code_sha256': audit.digest(audit.Path(__file__)),
              'run_sha256': audit.digest(audit.OUT / 'run.json'),
              'terminal_source_register_sha256': audit.digest(audit.OUT / 'terminal_cases.csv')}
    audit.write_json(audit.OUT / 'verification.json', report)
    print(json.dumps({k: v for k, v in report.items() if k != 'reparsed_edgar_documents'}, indent=2))


if __name__ == '__main__':
    main()

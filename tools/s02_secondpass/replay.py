"""Build dated ticker/CUSIP bridges and replay early S02 without changing its baseline."""

import json
import re
from datetime import datetime, timezone

import numpy as np
import pandas as pd
from pandas.testing import assert_frame_equal

from collect_prospectus import LOCAL, OUT, ROOT, download, json_file
from audit_13f import combine_anchors, digest, frozen, label_paths, normalize_name, read_reports


TOK = r'[A-Z][A-Z0-9.\-/]{0,9}'
SHARE = r'\d[\d,]*'
USD = r'\$?\s*([\d,]+(?:\.\d+)?)'
AMOUNTS = rf'\s{{2,}}\d+(?:\.\d+)?%?\s+{USD}\s{{2,}}{USD}(?:\s+\S+)?\s*$'
FIRST_TRUST = re.compile(rf'^\s*({SHARE})\s+({TOK})\s+(.+?)' + AMOUNTS)
PAREN_TICKER = re.compile(rf'^\s*({SHARE})\s+(.+?)\s+\(({TOK})\)(?:\(\d+\))*' + AMOUNTS)
DEPOSIT = re.compile(r'Initial Date of Deposit\s*[-,]?\s*([A-Z][a-z]+\s+\d{1,2},\s*\d{4})', re.I)
KEYS = ['signal_date', 'security_id']


def read_json(path):
    return json.loads(path.read_bytes())


def issue_key(value):
    value = re.sub(r'\(\d{1,2}\)(?=\s|$|\()', ' ', value)
    # Preserve explicit stock-class suffixes before the common legacy normalization.
    value = re.sub(r'\(([A-Z])\)', r' CLASS \1 ', value)
    return normalize_name(value).removeprefix('THE ')


def clock(record, raw):
    envelope = re.search(r'^<SEC-DOCUMENT>[^\n]+:\s*(\d{8})', raw, re.M)
    header_date = re.search(r'^FILED AS OF DATE:\s*(\d{8})', raw, re.M)
    accepted = re.search(r'^<ACCEPTANCE-DATETIME>(\d{14})', raw, re.M)
    assert header_date, record['accession']
    filed = pd.Timestamp(record['filing_date'])
    assert filed == pd.Timestamp(header_date[1]), record['accession']
    latest_date = max(filed, pd.Timestamp(envelope[1]) if envelope else filed)
    result = (latest_date + pd.Timedelta(days=1)).tz_localize('America/New_York')
    if accepted:
        result = max(result, pd.to_datetime(accepted[1], format='%Y%m%d%H%M%S').tz_localize('America/New_York'))
    return result.tz_convert('UTC')


def parse_prospectus(record):
    path = ROOT / record['file']
    if not path.exists():
        path.parent.mkdir(exist_ok=True, parents=True)
        download(record['url'], path)
    assert digest(path) == record['sha256'], record['accession']
    raw = path.read_text(encoding='latin1')
    available = clock(record, raw)
    lines = raw.splitlines()
    rows = []
    for table in re.finditer(r'<TABLE>(.*?)</TABLE>', raw, re.I | re.S):
        if not re.search(r'Ticker\s+Symbol', table[1], re.I):
            continue
        first = raw.count('\n', 0, table.start())
        nearest = list(DEPOSIT.finditer('\n'.join(lines[max(0, first - 100):first])))
        if not nearest:
            continue
        deposit = pd.Timestamp(nearest[-1][1])
        if not 0 <= (pd.Timestamp(record['filing_date']) - deposit).days <= 7:
            continue
        for offset, raw_line in enumerate(table[0].splitlines(), start=first + 1):
            match = FIRST_TRUST.fullmatch(raw_line)
            if match:
                shares, ticker, issuer, price, value = match.groups()
            elif match := PAREN_TICKER.fullmatch(raw_line):
                shares, issuer, ticker, price, value = match.groups()
            else:
                continue
            quantity = int(shares.replace(',', ''))
            valuation = float(price.replace(',', ''))
            cost = float(value.replace(',', ''))
            increments = 10 ** (-len(price.split('.')[-1])) if '.' in price else 1
            if quantity <= 0 or valuation <= 0 or abs(quantity * valuation - cost) > 1.5 + quantity * increments / 2:
                continue
            rows.append({'accession': record['accession'], 'line_no': offset, 'report_date': deposit,
                         'available_at_utc': available, 'ticker': ticker, 'ticker_key': frozen.symbol_key(ticker),
                         'issuer_name': issuer.strip(), 'issuer_key': issue_key(issuer), 'quantity': quantity,
                         'price_on_schedule': valuation, 'position_value_usd': cost, 'price_anchor_eligible': False})
    return rows


def load_inputs():
    sources = read_json(OUT / 'source_manifest.json')
    audit_manifest = ROOT / 'research/stages/s02/followup/source_manifest.json'
    reports, fund, _, _ = read_reports(read_json(audit_manifest), '2002-05-31')
    for frame in (reports, fund):
        frame['issuer_key'] = frame.issuer_name.map(issue_key)
    reports['ticker_key'] = reports.ticker.map(frozen.symbol_key, na_action='ignore')
    parsed = {row['accession']: parse_prospectus(row) for row in sources['filings'] if 'file' in row}
    alias = pd.DataFrame(item for rows in parsed.values() for item in rows)
    assert not alias.duplicated(['accession', 'line_no']).any()
    filing_stats = pd.DataFrame({'accession': list(parsed), 'rows': [len(rows) for rows in parsed.values()]})
    return reports, fund, alias, filing_stats


def build_signal(signal, reports, fund, alias, calendar, quotes, providers, settings):
    cutoff = calendar.at[signal, 'signal_at_utc']
    known_reports = reports.loc[reports.available_at_utc.le(cutoff)]
    known_fund = fund.loc[fund.available_at_utc.le(cutoff)]
    latest = known_fund.loc[known_fund.report_date.eq(known_fund.report_date.max())]
    assert latest.accession.nunique() == 1 and (signal - latest.report_date.iat[0]).days <= settings['legacy_schedule_max_age_days']
    window = pd.Timedelta(days=settings['fresh_proxy_max_age_days_from_publication'])
    known_alias = alias.loc[alias.available_at_utc.le(cutoff) & alias.available_at_utc.ge(cutoff - window)]
    alias_by_name = dict(tuple(known_alias.groupby('issuer_key')))
    symbols = known_alias.groupby('ticker_key').issuer_key.nunique()
    recent_reports = known_reports.loc[known_reports.report_date.ge(signal - window)]
    by_name = dict(tuple(recent_reports.groupby('issuer_key')))
    by_cusip = dict(tuple(known_reports.groupby('cusip')))
    by_fund_name = dict(tuple(known_fund.groupby('issuer_key')))
    warmup = settings['warmup_sessions_including_signal']
    first_idx = calendar.index.get_loc(signal) - warmup + 1
    first_bar = calendar.index[max(0, first_idx)]
    tolerance = settings['matching_relative_tolerance']
    rows = []
    for holding in latest.itertuples(index=False):
        result = {'signal_date': signal, 'signal_at_utc': cutoff, 'issuer_name': holding.issuer_name,
                  'issuer_key': holding.issuer_key, 'membership_accession': holding.accession,
                  'membership_available_at_utc': holding.available_at_utc, 'currency': 'USD',
                  'analytical_eligible': False, 'status': 'no_current_exact_prospectus_symbol'}
        rows.append(result)
        tickers = alias_by_name.get(holding.issuer_key)
        if tickers is None:
            continue
        if latest.issuer_key.eq(holding.issuer_key).sum() != 1 or tickers.ticker_key.nunique() != 1:
            result['status'] = 'ambiguous_spy_name_or_prospectus_symbol'
            continue
        explicit = tickers.sort_values(['report_date', 'available_at_utc', 'accession', 'line_no']).iloc[-1]
        if symbols.at[explicit.ticker_key] != 1:
            result['status'] = 'known_prospectus_symbol_used_for_other_name'
            continue
        bridges = by_name.get(holding.issuer_key)
        if bridges is None or bridges.cusip.nunique() != 1:
            result['status'] = 'no_unique_known_13f_cusip'
            continue
        accompanying = bridges.loc[bridges.report_date.sub(explicit.report_date).abs().le(pd.Timedelta(days=120))]
        if accompanying.empty:
            result['status'] = '13f_cusip_observation_too_far_from_ticker_proof'
            continue
        identity = accompanying.sort_values(['report_date', 'available_at_utc', 'accession', 'line_no']).iloc[-1]
        seen = recent_reports.loc[recent_reports.ticker.notna()]
        if (seen.loc[seen.ticker_key.eq(explicit.ticker_key), 'cusip'].ne(identity.cusip).any() or
                seen.loc[seen.cusip.eq(identity.cusip), 'ticker_key'].ne(explicit.ticker_key).any()):
            result['status'] = 'known_conflicting_13f_identity'
            continue
        result.update(security_id=f'CUSIP.{identity.cusip}', ticker=explicit.ticker,
                      ticker_key=explicit.ticker_key, ticker_observed_date=explicit.report_date,
                      ticker_available_at_utc=explicit.available_at_utc, ticker_accession=explicit.accession,
                      ticker_line=int(explicit.line_no), cusip_accession=identity.accession,
                      cusip_line=int(identity.line_no), cusip_available_at_utc=identity.available_at_utc)
        candidates = [name for name in providers.get(explicit.ticker_key, ())
                      if pd.notna(quotes['close'].at[signal, name])]
        if not candidates:
            result['status'] = 'no_usable_signal_close'
            continue
        anchors, reason = combine_anchors(by_fund_name[holding.issuer_key], by_cusip[identity.cusip], identity,
                                          calendar, first_bar, tolerance)
        if reason:
            result['status'] = reason
            continue
        days, values, accessions, errors = zip(*anchors)
        scale = quotes['close'].loc[list(days), candidates].to_numpy() / np.asarray(values)[:, None]
        deviation = np.max(np.abs(scale / scale[0] - 1), axis=0)
        good = np.flatnonzero(deviation <= tolerance)
        if len(good) != 1:
            result['status'] = 'no_unique_consistent_archive_price_series'
            continue
        provider = candidates[good[0]]
        adjusted = quotes['adj_close'].loc[first_bar:signal, provider].to_numpy()
        if len(adjusted) != warmup or not np.isfinite(adjusted).all():
            result['status'] = 'insufficient_consecutive_closes'
            continue
        result.update(analytical_eligible=True, status='admitted', provider_ticker=provider,
                      max_relative_anchor_error=float(deviation[good[0]]), max_relative_primary_error=max(errors),
                      first_warmup_bar=first_bar, warmup_sessions=len(adjusted), oldest_anchor=days[-1],
                      anchor_dates='|'.join(str(day.date()) for day in days),
                      anchor_nominal_prices='|'.join(map(str, values)),
                      anchor_accessions='|'.join('+'.join(items) for items in accessions))
        for lag in (21, 63, 126, 252):
            result[f'momentum_{lag}'] = float(adjusted[-1] / adjusted[-lag - 1] - 1)
        for lag in (21, 63):
            result[f'volatility_{lag}_annualized'] = float(np.std(adjusted[-lag:] / adjusted[-lag - 1:-1], ddof=1) * np.sqrt(252))
        result['drawdown_252'] = float(adjusted[-1] / max(adjusted[-252:]) - 1)
    panel = pd.DataFrame(rows)
    accepted = panel.loc[panel.analytical_eligible]
    if not accepted.empty:
        conflicts = accepted.loc[accepted.duplicated('security_id', keep=False) |
                                 accepted.duplicated('provider_ticker', keep=False)].index
        panel.loc[conflicts, 'analytical_eligible'] = False
        panel.loc[conflicts, 'status'] = 'conflict_between_same_date_admissions'
        panel.loc[conflicts, frozen.FEATURES] = np.nan
    return panel


def verify_prefix(signal, panel, reports, fund, alias, calendar, quotes, providers, settings):
    clock_utc = calendar.at[signal, 'signal_at_utc']
    prefix_inputs = [item.loc[item.available_at_utc.le(clock_utc)] for item in (reports, fund, alias)]
    keep = quotes['close'].loc[:signal].notna().any()
    live = set(keep.index[keep])
    past_providers = {key: tuple(ticker for ticker in options if ticker in live) for key, options in providers.items()}
    cropped_quotes = {name: frame.loc[:signal, keep] for name, frame in quotes.items()}
    prefix = build_signal(signal, *prefix_inputs, calendar.loc[:signal], cropped_quotes, past_providers, settings)
    assert_frame_equal(panel, prefix)
    changed_inputs = []
    for frame, past in zip((reports, fund, alias), prefix_inputs):
        future = frame.loc[frame.available_at_utc.gt(clock_utc)].assign(issuer_key='NO_MATCH')
        changed_inputs.append(pd.concat([past, future]))
    changed_quotes = {name: frame.mask(frame.index.to_series().gt(signal), -1, axis=0) for name, frame in quotes.items()}
    changed = build_signal(signal, *changed_inputs, calendar, changed_quotes, providers, settings)
    assert_frame_equal(panel, changed)


def run():
    started = datetime.now(timezone.utc).isoformat()
    config = read_json(OUT / 'protocol.json')
    reports, fund, alias, filing_stats = load_inputs()
    # The archive reader is bounded to the development horizon even for the outcome table.
    calendar = frozen.load_calendar().loc[:config['path_end']]
    settings = frozen.load_json('protocol.json')
    quotes, providers = frozen.load_quotes(calendar, alias, settings)
    target = calendar.loc[config['signal_start']:config['signal_end']]
    dates = target.index[target.is_month_end]
    panels = []
    for signal in dates:
        item = build_signal(signal, reports, fund, alias, calendar, quotes, providers, settings)
        verify_prefix(signal, item, reports, fund, alias, calendar, quotes, providers, settings)
        panels.append(item)
    panel = pd.concat(panels, ignore_index=True)
    admission = panel.loc[panel.analytical_eligible].copy()
    prior_path = ROOT / 'research/stages/s02/followup/local/early_admissions.parquet'
    prior = pd.read_parquet(prior_path, columns=KEYS + ['analytical_eligible'],
                            filters=[('signal_date', '<=', dates.max())]).query('analytical_eligible')
    assert not prior.duplicated(KEYS).any() and not admission.duplicated(KEYS).any()
    labels = label_paths(admission, reports, calendar, quotes)
    admission = admission.merge(prior.assign(prior_admission=True)[KEYS + ['prior_admission']], on=KEYS, how='left')
    admission['prior_admission'] = admission.prior_admission.eq(True)
    additions = admission.loc[~admission.prior_admission]
    new_outcomes = labels.merge(additions[KEYS], on=KEYS)
    coverage = pd.DataFrame(index=dates.rename('signal_date'))
    counts = {
        'prior_admissions': prior, 'prospectus_path_admissions': admission, 'added_admissions': additions,
        'new_observed_proxies': new_outcomes.loc[new_outcomes.provider_adjusted_return_proxy.notna()],
        'new_unknown_proxies': new_outcomes.loc[new_outcomes.provider_adjusted_return_proxy.isna()],
    }
    for name, data in counts.items():
        coverage[name] = data.groupby('signal_date').size().reindex(dates, fill_value=0)
    coverage['combined_admissions'] = coverage.prior_admissions + coverage.added_admissions
    result = OUT / 'pass1'
    result.mkdir(exist_ok=True)
    LOCAL.mkdir(exist_ok=True, parents=True)
    csv = {'coverage.csv': coverage.reset_index(), 'prospectus_rows.csv': filing_stats,
           'dispositions.csv': panel.groupby(['signal_date', 'status'], as_index=False).size()}
    parquet = {'pass1_aliases.parquet': alias, 'pass1_admission.parquet': admission, 'pass1_outcomes.parquet': labels}
    for name, frame in csv.items():
        frame.to_csv(result / name, index=False)
    for name, frame in parquet.items():
        frame.to_parquet(LOCAL / name, index=False)
    sources = [OUT / 'protocol.json', OUT / 'source_manifest.json', frozen.ARCHIVE, frozen.SESSIONS,
               frozen.NONTRADE, prior_path, ROOT / 'research/stages/s02/followup/source_manifest.json',
               frozen.OUT / 'historical_source_manifest.json', frozen.OUT / 'protocol.json',
               ROOT / 'tools/s02_followup/audit_13f.py', ROOT / 'tools/stage_close/s02/build.py',
               ROOT / 'tools/stage_close/s02/parse_filings.py', ROOT / 'tools/stage_close/s02_early/audit.py']
    outputs = [*(result / name for name in csv), *(LOCAL / name for name in parquet)]
    metrics = {'signal_dates': len(dates), 'prospectus_rows': len(alias), 'prospectus_files_with_rows': alias.accession.nunique(),
               'parsed_prospectus_files': len(filing_stats), 'prefix_checks': len(dates), 'mutated_future_checks': len(dates),
               'newly_nonempty_dates': int((coverage.prior_admissions.eq(0) & coverage.added_admissions.gt(0)).sum()),
               'new_admissions': len(additions), 'new_issues': int(additions.security_id.nunique()),
               'new_observed_proxies': int(coverage.new_observed_proxies.sum()),
               'new_unknown_proxies': int(coverage.new_unknown_proxies.sum()),
               'combined_passes_200': int(coverage.combined_admissions.ge(200).sum()),
               'maximum_combined_on_one_date': int(coverage.combined_admissions.max()), 'model_fits': 0}
    template = read_json(ROOT / 'research/contracts/experiment_template.json')
    template.update(run_id='s02-first-trust-ticker-bridge-pass1', status='completed_analytical_audit',
                    question_id='S02', protocol_id=config['id'], reason_for_run=config['purpose'], stage='development',
                    started_at=started, ended_at=datetime.now(timezone.utc).isoformat(),
                    data_period={'start': config['signal_start'], 'end': config['signal_end']},
                    code_version_or_hash=digest(ROOT / 'tools/s02_secondpass/replay.py'), configuration=config,
                    input_hashes={path.relative_to(ROOT).as_posix(): digest(path) for path in sources},
                    outputs={path.relative_to(ROOT).as_posix(): digest(path) for path in outputs}, metrics=metrics)
    json_file(result / 'run.json', template)
    print(json.dumps(metrics, indent=2))


if __name__ == '__main__':
    run()

"""Reconcile the documented terminal rights with S02/S04 2010-2021 inputs."""

from datetime import date, datetime
from decimal import Decimal, ROUND_DOWN
import json
from pathlib import Path

import pandas as pd

from tools.data_foundation.s04_terminal_cta import OUTPUT, run as cta_run
from tools.data_foundation.sources_cta_summary import ROOT, file_sha256


KEY = ['signal_date', 'security_id']
SCREEN = ROOT / 'research/stages/s02/final/terminal_screen.csv'
OUTCOMES = ROOT / 'research/data_foundation/s02/development_outcomes.parquet'
LABELS = ROOT / 'research/data_foundation/s04/development_holder_labels.parquet'
PATHS = ROOT / 'research/data_foundation/s04/development_daily_paths.parquet'
ENTRIES = ROOT / 'research/data_foundation/s04/scheduled_close_candidates.parquet'
VENDOR = ROOT / 'data/release_v1/prices/daily_panel.parquet'
SCHEDULE = ROOT / 'data/release_v1/market_inputs/sessions.csv'
TERMS = OUTPUT / 'terms.json'
GAPS = OUTPUT / 'bar_gap_evidence.json'
END = '2021-12-31'


def exchange_claim(quantity, branch):
    ratio = Decimal(branch['share_ratio'])
    total_shares = quantity * ratio
    share_count = int(total_shares)
    fraction = total_shares - share_count
    cash = quantity * Decimal(branch['cash_per_share_usd'])
    fraction_cash = None
    if fraction == 0:
        fraction_cash = Decimal('0.00')
    elif branch.get('cash_in_lieu_rate_usd') is not None:
        assert branch['cash_in_lieu_rounding'] == 'down_to_cent'
        fraction_cash = (fraction * Decimal(branch['cash_in_lieu_rate_usd'])).quantize(Decimal('0.01'), rounding=ROUND_DOWN)
    return {
        'shares': share_count,
        'fraction': str(fraction),
        'base_cash_claim_usd': str(cash.quantize(Decimal('0.01'))),
        'fraction_cash_claim_usd': str(fraction_cash) if fraction_cash is not None else None,
        'total_cash_claim_usd': str(cash + fraction_cash) if fraction_cash is not None else None,
    }


def generate_claims(screen, terms, cta):
    claims = []
    schedule = pd.read_csv(SCHEDULE, usecols=['session_date', 'open_at_utc'], index_col='session_date')
    opens = pd.to_datetime(schedule.open_at_utc, utc=True).dt.tz_convert('America/New_York')
    next_open = opens.shift(-1)
    for term in terms:
        issue = term['old_id']
        match = screen.loc[screen.security_id.eq(issue)].squeeze()
        event = term['effective_date']
        last_session = term['last_trading_session']
        inactive_session = term['first_inactive_regular_session']
        assert match.signal_date.date() < date.fromisoformat(event) <= match.label_end_date.date()
        assert next_open[last_session].date() == date.fromisoformat(inactive_session)
        assert not match.is_s04_label_key
        witness = term['status_document_asof_et'] or term.get('completion_filing_accepted_et')
        if witness:
            heard_at = datetime.fromisoformat(witness)
            assert date.fromisoformat(event) <= heard_at.date() <= match.label_end_date.date()
        else:
            heard_at = next_open[term['published_completion_date']]
        old_close = cta.get((last_session, term['symbol']), {})
        next_close = cta.get((inactive_session, term['symbol']), {})
        if old_close:
            assert old_close['cta_consolidated_close_usd'] == old_close['cta_primary_close_usd']
            assert next_close['cta_consolidated_close_usd'] is None
            assert datetime.strptime(next_close['cta_consolidated_prev_close_date'], '%m/%d/%Y').date().isoformat() == last_session
        branches = {'ordinary_holder': term}
        if term.get('election_ordinary_share_ratio'):
            branches = {
                'default_ads': term,
                'ordinary_share_election': dict(term, share_ratio=term['election_ordinary_share_ratio'],
                                                successor_symbol='AZN ordinary', successor_id=None),
            }
        for branch_name, branch in branches.items():
            terminal_mark = cta.get((match.label_end_date.date().isoformat(), branch['successor_symbol']), {})
            claim = exchange_claim(100, branch)
            claim_value = None
            if claim['total_cash_claim_usd'] is not None:
                if claim['shares'] == 0:
                    claim_value = Decimal(claim['total_cash_claim_usd'])
                elif terminal_mark:
                    assert terminal_mark['cta_consolidated_close_usd'] == terminal_mark['cta_primary_close_usd']
                    claim_value = (Decimal(claim['total_cash_claim_usd']) +
                                   claim['shares'] * Decimal(terminal_mark['cta_consolidated_close_raw']))
            claims.append({
                'signal_date': str(match.signal_date.date()),
                'label_end_date_s02': str(match.label_end_date.date()),
                'security_id': issue,
                'symbol': term['symbol'],
                'branch': branch_name,
                'old_listing_mic': term['mic'],
                'effective_date': event,
                'last_trading_session': last_session,
                'first_inactive_regular_session': inactive_session,
                'marketplace_suspension_date': term['marketplace_suspension_date'],
                'last_cta_close_usd': old_close.get('cta_consolidated_close_usd'),
                'last_cta_summary_url': old_close.get('source_url'),
                'first_inactive_cta_previous_close_date': next_close.get('cta_consolidated_prev_close_date'),
                'first_inactive_cta_url': next_close.get('source_url'),
                'last_regular_trade_exact_timestamp': None,
                'completion_evidence_usable_at_et': heard_at.isoformat(),
                'publication_precision': 'edgar_accepted_second' if witness else 'dated_completion_conservatively_next_open',
                'broker_cash_available_at': term['broker_cash_available_at'],
                'broker_delivery_at': term['broker_delivery_at'],
                'cash_available_for_reuse': False,
                'successor_symbol': branch['successor_symbol'],
                'successor_id': branch['successor_id'],
                'holder_quantity_for_example': 100,
                **claim,
                's02_horizon_gross_merger_claim_value_usd': str(claim_value.quantize(Decimal('0.01'))) if claim_value is not None else None,
                's02_horizon_successor_price_url': terminal_mark.get('source_url'),
                'cash_in_lieu_rate_known_for_branch': branch.get('cash_in_lieu_rate_usd') is not None,
                'full_horizon_net_return': None,
                'strict_s04_money_admission': False,
                'disposition': 'recognized_claim_quarantined_for_broker_state',
            })
    return pd.DataFrame(claims)


def main():
    cta = {(row['session'], row['source_symbol']): row for row in cta_run(offline=True)}
    terms = json.loads(TERMS.read_text(encoding='utf-8'))
    documented = {row['old_id'] for row in terms}
    screen = pd.read_csv(SCREEN, parse_dates=['signal_date', 'label_end_date'])
    screen = screen.loc[screen.signal_date.ge('2010-01-01') & screen.label_end_date.le(END)].copy()
    assert len(screen) == screen.security_id.nunique() == 72 and documented <= set(screen.security_id)
    signal_outcomes = pd.read_parquet(OUTCOMES, columns=KEY + ['outcome_category', 'status'])
    screen = screen.merge(signal_outcomes[signal_outcomes.signal_date.le(END)], on=KEY, validate='one_to_one')
    assert len(screen) == 72 and screen.outcome_category.eq('unknown').all()
    labels = pd.read_parquet(LABELS)
    screen = screen.merge(labels[KEY].assign(is_s04_label_key=True), on=KEY, how='left', validate='one_to_one')
    screen['is_s04_label_key'] = screen.is_s04_label_key.eq(True)
    assert not screen.is_s04_label_key.any()
    screen['verified_in_this_run'] = screen.security_id.isin(documented)
    screen.to_csv(OUTPUT / 's02_screen_2010_2021.csv', index=False)
    claims = generate_claims(screen, terms, cta)
    claims.to_csv(OUTPUT / 'verified_claims.csv', index=False)

    gaps = pd.DataFrame(json.loads(GAPS.read_text(encoding='utf-8')))
    gaps['date'] = pd.to_datetime(gaps.date)
    daily = pd.read_parquet(PATHS)
    invalid = daily.loc[daily.quote_status.eq('invalid_or_missing_archive_bar')]
    missing = invalid.merge(gaps, on=['date', 'security_id'], validate='one_to_one')
    missing = missing.merge(pd.read_parquet(ENTRIES, columns=KEY + ['source_symbol']), on=KEY, validate='many_to_one')
    assert len(missing) == len(invalid) == len(gaps)
    previous_future_quotes = daily.loc[daily.nominal_close_candidate_usd.notna(), KEY + ['date']]
    all_quotes = missing.merge(previous_future_quotes.rename(columns={'date': 'valid_date'}), on=KEY, validate='one_to_many')
    latest_before = all_quotes.loc[all_quotes.valid_date.lt(all_quotes.date)].groupby(KEY).valid_date.max().rename('previous_valid_session')
    earliest_after = all_quotes.loc[all_quotes.valid_date.gt(all_quotes.date)].groupby(KEY).valid_date.min().rename('next_valid_session')
    missing = missing.merge(latest_before, on=KEY).merge(earliest_after, on=KEY)
    assert len(missing) == len(invalid)
    vendor = pd.read_parquet(VENDOR, columns=['date', 'source_symbol', 'open_provider', 'high_provider',
                                            'low_provider', 'close_provider', 'volume'],
                             filters=[('source_kind', '==', 'yahoo_1d'), ('date', '<=', END)])
    vendor['date'] = pd.to_datetime(vendor.date)
    missing = missing.merge(vendor, on=['date', 'source_symbol'], validate='one_to_one')
    assert len(missing) == len(invalid) and missing.volume.eq(0).all()
    assert missing[['open_provider', 'high_provider', 'low_provider', 'close_provider']].nunique(axis=1).eq(1).all()
    prior_prices = vendor[['source_symbol', 'date', 'close_provider']].rename(
        columns={'date': 'previous_valid_session', 'close_provider': 'previous_close_provider'})
    missing = missing.merge(prior_prices, on=['source_symbol', 'previous_valid_session'], validate='one_to_one')
    assert missing.close_provider.eq(missing.previous_close_provider).all()
    missing['cta_consolidated_close_usd'] = [cta.get((day.isoformat(), symbol), {}).get('cta_consolidated_close_usd')
                                            for day, symbol in zip(missing.date.dt.date, missing.source_symbol)]
    missing['cta_source_url'] = [cta.get((day.isoformat(), symbol), {}).get('source_url')
                                 for day, symbol in zip(missing.date.dt.date, missing.source_symbol)]
    assert missing.cta_consolidated_close_usd.notna().sum() == 1
    recoverable = missing.loc[missing.cta_consolidated_close_usd.notna(), KEY + ['date', 'cta_consolidated_close_usd']]
    checks = recoverable.merge(labels, on=KEY, validate='one_to_one')
    assert checks.unpriced_days.eq(1).all() and checks.blocked_events.eq(0).all()
    assert (checks.entry.lt(checks.date) & checks.date.lt(checks.end)).all()
    checks['conditional_holder_return_after_gap_price'] = (
        (checks.units_at_exit * checks.exit_close_usd + checks.cash_per_entry_unit) / checks.entry_close_usd - 1)
    missing = missing.merge(checks[KEY + ['conditional_holder_return_after_gap_price']], on=KEY, how='left', validate='one_to_one')
    missing.to_csv(OUTPUT / 's04_nonterminal_bar_gaps.csv', index=False)

    assert exchange_claim(100, next(term for term in terms if term['symbol'] == 'FLIR')) == {
        'shares': 7, 'fraction': '0.1800', 'base_cash_claim_usd': '2800.00',
        'fraction_cash_claim_usd': '70.19', 'total_cash_claim_usd': '2870.19',
    }
    assert claims.broker_cash_available_at.isna().all() and claims.broker_delivery_at.isna().all()
    assert claims.full_horizon_net_return.isna().all() and not claims.strict_s04_money_admission.any()
    outputs = [OUTPUT / name for name in ['cta_prices.csv', 's02_screen_2010_2021.csv', 'verified_claims.csv', 's04_nonterminal_bar_gaps.csv']]
    audit = {
        'development_end': END,
        'reserved_outcomes_read': False,
        's02_terminal_screen_rows': len(screen),
        's02_screen_evidence_types': screen.prior_evidence_status.value_counts().to_dict(),
        's02_screen_overlap_current_s04': int(screen.is_s04_label_key.sum()),
        's02_screen_new_primary_terminals': len(documented),
        's02_screen_other_cases_this_run': len(screen) - len(documented),
        's04_label_rows': len(labels),
        's04_daily_observations': len(daily),
        's04_daily_no_price_status_count': daily.loc[daily.nominal_close_candidate_usd.isna()].quote_status.value_counts().to_dict(),
        's04_nonterminal_gap_cta_price_count': int(missing.cta_consolidated_close_usd.notna().sum()),
        's04_conditional_holder_path_recovery_candidates': len(checks),
        's04_strict_new_broker_admissions': int(claims.strict_s04_money_admission.sum()),
        'outputs_sha256': {output.name: file_sha256(output) for output in outputs},
        'inputs_sha256': {str(path.relative_to(ROOT).as_posix()): file_sha256(path)
                          for path in [SCREEN, OUTCOMES, LABELS, PATHS, ENTRIES, VENDOR, SCHEDULE, TERMS, GAPS]},
        'code_sha256': file_sha256(Path(__file__)),
    }
    (OUTPUT / 'verification.json').write_text(json.dumps(audit, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(json.dumps(audit, ensure_ascii=False))


if __name__ == '__main__':
    main()

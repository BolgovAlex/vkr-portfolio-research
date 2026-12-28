"""Value two fixed merger claims as locked receivables for an S02 diagnostic."""

import argparse
from decimal import Decimal
from pathlib import Path

import numpy as np
import pandas as pd

from tools.data_foundation import s02_panel as base
from tools.stage_close.s03 import save_json


ROOT = base.ROOT
OUT = ROOT / 'research/stages/s02/terminal_diagnostic'
TERMINAL = ROOT / 'research/stages/s04/close_acceptance/terminal'
ARCHIVE = ROOT / base.ARCHIVE
CALENDAR = ROOT / base.SESSION_FILE
NONTRADE = ROOT / base.NONTRADE
LABELS = base.OUT / 'development_outcomes.parquet'
ADMISSIONS = base.OUT / 'admissions.parquet'
RETURN = 'provider_adjusted_return_proxy'


def input_receipts():
    parents = [base.OUT / 'run.json', TERMINAL / 'verification.json']
    s02, s04 = map(base.read_json, parents)
    files = [*parents, ARCHIVE, CALENDAR, NONTRADE, LABELS, ADMISSIONS, OUT / 'protocol.json',
             TERMINAL / 'verified_claims.csv', TERMINAL / 'terms.json', TERMINAL / 'cta_prices.csv']
    hashes = {file.relative_to(ROOT).as_posix(): base.checksum(file) for file in files}
    expected = s02['input_hashes'] | s02['outputs'] | s04['inputs_sha256']
    terminal_prefix = TERMINAL.relative_to(ROOT).as_posix()
    expected.update({f'{terminal_prefix}/{path}': digest for path, digest in s04['outputs_sha256'].items()})
    for key in hashes.keys() & expected.keys():
        assert hashes[key] == expected[key], key
    return hashes


def evaluate(protocol, start, issue, ticker, row, terms, cta, sessions, no_trade):
    assert start.date().isoformat() in [case[0] for case in protocol['keys']]
    assert terms['old_id'] == issue and terms['symbol'] == ticker
    first_inactive = pd.Timestamp(terms['first_inactive_regular_session'])
    last = pd.Timestamp(terms['last_trading_session'])
    as_of = pd.Timestamp(row.completion_evidence_usable_at_et).tz_convert('UTC')
    end = pd.Timestamp(row.label_end_date_s02)
    calendar = sessions.index
    assert end in calendar
    assert start < last < first_inactive <= as_of.tz_localize(None) <= end
    assert calendar[calendar.get_loc(last) + 1] == first_inactive
    assert first_inactive == pd.Timestamp(terms['effective_date']) == pd.Timestamp(terms['marketplace_suspension_date'])
    assert terms['effective_time_qualifier_et'] == 'before_regular_open'
    if terms['status_document_asof_et'] is None:
        assert row.publication_precision == 'dated_completion_conservatively_next_open'
        published = pd.Timestamp(terms['published_completion_date'])
        assert as_of == sessions.open_at_utc.iloc[calendar.get_loc(published) + 1]
    else:
        assert row.publication_precision == 'edgar_accepted_second'
        assert as_of == pd.Timestamp(terms['status_document_asof_et'])
    assert row.branch == 'ordinary_holder' and terms['share_ratio'] == '0'
    assert not row.strict_s04_money_admission and not row.cash_available_for_reuse
    assert pd.isna(row.broker_cash_available_at) and terms['broker_cash_available_at'] is None
    assert pd.isna(row.broker_delivery_at) and terms['broker_delivery_at'] is None
    assert pd.isna(row.full_horizon_net_return)

    last_quote = cta.loc[(last, ticker)]
    inactive = cta.loc[(first_inactive, ticker)]
    assert last_quote.cta_consolidated_close_usd == last_quote.cta_primary_close_usd == row.last_cta_close_usd
    assert last_quote.cta_primary_listing_market == 'NYSE' and pd.isna(last_quote.cta_consolidated_prev_close_date)
    assert last_quote.cta_consolidated_volume > 0 and last_quote.cta_primary_volume > 0
    assert pd.isna(inactive.cta_consolidated_close_usd) and pd.isna(inactive.cta_primary_close_usd)
    assert pd.Timestamp(inactive.cta_consolidated_prev_close_date) == last

    label = pd.read_parquet(LABELS, filters=[('signal_date', '==', start), ('security_id', '==', issue)])
    assert len(label) == 1
    label = label.iloc[0]
    assert label.provider_ticker == ticker and label.label_end_date == end
    assert label.outcome_category == 'unknown' and label.status == 'missing_endpoint_quote'
    assert pd.isna(label[RETURN]) and pd.isna(label.available_at_utc)
    admission = pd.read_parquet(ADMISSIONS, filters=[('signal_date', '==', start), ('security_id', '==', issue)])
    assert len(admission) == 1 and admission.provider_ticker.iat[0] == ticker
    assert admission.currency.iat[0] == 'USD' and admission.signal_at_utc.iat[0] < as_of

    archive = pd.read_parquet(ARCHIVE, columns=['date', 'source', 'close', 'adj_close', 'dividends', 'stock_splits'],
                              filters=[('ticker', '==', ticker), ('date', '>=', start), ('date', '<=', end)])
    archive = archive.set_index('date').sort_index()
    archive.index = archive.index.as_unit('ns')
    expected_sessions = calendar[(calendar >= start) & (calendar <= last)]
    pd.testing.assert_index_equal(archive.index, expected_sessions)
    assert archive.source.eq(protocol['source']).all() and archive[['close', 'adj_close']].gt(0).all(axis=None)
    assert not any((day, ticker) in no_trade for day in archive.index)
    assert protocol['require_no_interim_cash_or_splits']
    assert archive.dividends.eq(0).all() and archive.stock_splits.eq(1).all()
    np.testing.assert_allclose(archive.adj_close, archive.close, rtol=0, atol=protocol['tolerance_absolute'])
    nominal = Decimal(str(last_quote.cta_consolidated_close_usd))
    assert nominal == Decimal(str(archive.close.iloc[-1]))
    holder_quantity = Decimal(str(row.holder_quantity_for_example))
    claim = Decimal(terms['cash_per_share_usd'])
    assert Decimal(str(row.total_cash_claim_usd)) / holder_quantity == claim
    assert Decimal(str(row.s02_horizon_gross_merger_claim_value_usd)) / holder_quantity == claim

    start_close = Decimal(str(archive.adj_close.iloc[0]))
    gross_to_last = Decimal(str(archive.adj_close.iloc[-1])) / start_close
    gross_claim = claim / nominal
    gross = gross_to_last * gross_claim
    chained = (1 + archive.adj_close.pct_change().dropna()).prod()
    assert abs(chained - float(gross_to_last)) < protocol['tolerance_absolute']
    assert abs(gross - claim / start_close) < Decimal(str(protocol['tolerance_absolute']))
    return {
        'signal_date': start.date().isoformat(),
        'security_id': issue,
        'provider_ticker': ticker,
        'label_end_date': end.date().isoformat(),
        'last_regular_session': last.date().isoformat(),
        'first_inactive_regular_session': first_inactive.date().isoformat(),
        'completion_evidence_usable_at_utc': as_of.isoformat(),
        'signal_date_adjusted_close_usd': float(start_close),
        'archive_sessions_through_last_regular_close': len(archive),
        'last_regular_nominal_close_usd': float(nominal),
        'fixed_locked_claim_usd': float(claim),
        'archive_gross_to_last_close': float(gross_to_last),
        'gross_claim_over_last_nominal_close': float(gross_claim),
        'gross_economic_return_without_reinvestment': float(gross - 1),
        'parent_outcome_status': label.status,
        'parent_outcome_category': label.outcome_category,
        'parent_outcome_available_at_utc': None,
        'broker_cash_available_at': None,
        'cash_available_for_reuse': False,
        'official_last_regular_close': last_quote.source_url,
        'official_first_inactive_session': inactive.source_url,
        'official_status': terms['status_document'],
        'official_completion_terms': terms['legal_document'],
    }


def run(check):
    protocol = base.read_json(OUT / 'protocol.json')
    receipts = input_receipts()
    rows = pd.read_csv(TERMINAL / 'verified_claims.csv')
    terms = {item['old_id']: item for item in base.read_json(TERMINAL / 'terms.json')}
    cta = pd.read_csv(TERMINAL / 'cta_prices.csv', parse_dates=['session']).set_index(['session', 'source_symbol'])
    sessions = pd.read_csv(CALENDAR, usecols=['date', 'open_at_utc'], parse_dates=['date']).set_index('date')
    sessions = sessions.loc[:protocol['development_end']]
    sessions['open_at_utc'] = pd.to_datetime(sessions.open_at_utc, utc=True, format='mixed')
    flags = pd.read_csv(NONTRADE, usecols=['date', 'ticker'], parse_dates=['date'])
    no_trade = set(flags.itertuples(index=False, name=None))
    cases = []
    for signal, issue, ticker in protocol['keys']:
        select = rows.signal_date.eq(signal) & rows.security_id.eq(issue) & rows.symbol.eq(ticker)
        assert select.sum() == 1
        cases.append(evaluate(protocol, pd.Timestamp(signal), issue, ticker, rows.loc[select].iloc[0],
                              terms[issue], cta, sessions, no_trade))
    result = {'id': protocol['id'], 'stage': 'development_diagnostic', 'seed': protocol['seed'],
              'scope': protocol['scope'], 'rule': protocol['rule'], 'replaced_parent_rows': 0,
              'cases': cases, 'input_hashes': receipts, 'code_version_or_hash': base.checksum(Path(__file__))}
    if check:
        assert base.read_json(OUT / 'result.json') == result
    else:
        save_json(OUT / 'result.json', result)
    for row in cases:
        print(f"{row['provider_ticker']}: {row['gross_economic_return_without_reinvestment']:+.8%}")


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    run(parser.parse_args().check)

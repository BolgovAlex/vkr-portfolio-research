"""Verify dated round-two terms against frozen development prices and replay stops."""

from decimal import Decimal as D
from pathlib import Path

import pandas as pd

from tools.data_foundation.s04_close_paths import KEY, mark_paths, planned_paths, sources
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


CASES = ROOT / 'research/stages/s04/cash_continuity/cases'
CASH = CASES / 'cash_terms_round2.csv'
SHARES = CASES / 'share_actions_round2.json'
REPLAY = ROOT / 'research/stages/s04/close_acceptance/replay.json'
BASELINE = ROOT / 'research/data_foundation/s04/development_path_events.parquet'
CTA = ROOT / 'research/data_foundation/sources/cta_summary_all_rows.csv.gz'
EVENT_KEY = ['source_symbol', 'date', 'event_type']


def main():
    signals, bars, events, calendar, special, identities, known_terms, cutoff = sources()
    cases = pd.read_csv(CASH, dtype=str, keep_default_na=False)
    for field in ('event_date', 'record_date', 'pay_date', 'announced_date'):
        cases[field] = pd.to_datetime(cases[field])
        assert cases[field].le(cutoff).all()
    assert cases.announced_date.lt(cases.event_date).all()
    assert cases.event_date.le(cases.record_date).all()
    assert cases.record_date.le(cases.pay_date).all()
    assert not cases.duplicated(['security_id', 'event_date']).any()
    cases['date'] = cases.event_date

    share_terms = load_json(SHARES)
    assert share_terms['development_cutoff'] == cutoff.date().isoformat()
    vno, aph = share_terms['actions']
    for action in (vno, aph):
        assert action['announced_date'] < action['record_date'] < action['security_distribution_date']
        assert action['security_distribution_date'] < action['ex_date'] <= share_terms['development_cutoff']
        assert action['ex_date_publicly_documented_by'] < action['ex_date']
    paths_symbols = set(cases.source_symbol) | {aph['source_symbol']}
    cohort = signals.loc[signals.source_symbol.isin(paths_symbols)]
    aph_term = pd.DataFrame([{
        'source_symbol': aph['source_symbol'], 'event_type': 'splits',
        'date': pd.Timestamp(aph['ex_date']), 'amount_or_ratio': aph['old_share_quantity_factor'],
        'source_url': aph['sources']['issuer_8k_item_8_01'],
    }])
    terms = pd.concat([known_terms, cases[known_terms.columns], aph_term], ignore_index=True)
    assert not terms.duplicated(EVENT_KEY).any()
    paths = mark_paths(planned_paths(cohort, calendar), bars, events, calendar, special, identities,
                       terms, cutoff)
    assert paths.date.max() <= cutoff
    baseline = pd.read_parquet(BASELINE, columns=[*KEY, 'date', 'basis_failure', 'cash_failure'])
    matched = paths.merge(cases[['security_id', *EVENT_KEY]], on=['security_id', *EVENT_KEY],
                          validate='many_to_one').merge(baseline, on=[*KEY, 'date'], validate='one_to_one',
                                                       suffixes=('', '_original'))
    confirmed = matched.loc[~matched.cash_failure & matched.nominal_close_candidate_usd.notna()]
    assert confirmed.cash_failure_original.all()
    assert (confirmed.cash_usd - pd.to_numeric(confirmed.amount_or_ratio)).abs().lt(1e-12).all()
    assert confirmed.payable_on.eq(pd.to_datetime(confirmed.pay_date)).all()

    stopped = [r['unknown'] for r in load_json(REPLAY)['runs'] if r['unknown'] is not None]
    affected_cash = {(row.key, row.day) for row in pd.DataFrame(stopped).itertuples()
                     if row.reason == 'unresolved_cash_amount_or_payment'}
    confirmed_keys = {(row.security_id, row.date.date().isoformat()) for row in confirmed.itertuples()}
    assert len(affected_cash & confirmed_keys) == 7
    rows = [{
        'source_symbol': row.source_symbol, 'date': row.date.date().isoformat(),
        'cash_usd_per_share': f'{row.cash_usd:.3f}',
        'provider_amount_scaled_usd': f'{row.scaled_provider_cash_usd:.8f}',
        'issuer_pay_date': row.payable_on.date().isoformat(),
        'broker_credit_date': None,
    } for row in confirmed.sort_values(['date', 'source_symbol']).itertuples()]

    aph_dates = ['2021-03-01', '2021-03-04', aph['ex_date'], '2021-03-08']
    aph_path = paths.loc[paths.security_id.eq(aph['security_id']) &
                         paths.signal_date.eq(pd.Timestamp('2021-02-26')) &
                         paths.date.isin(pd.to_datetime(aph_dates))].set_index('date')
    aph_prices = {date: D(str(aph_path.at[pd.Timestamp(date), 'nominal_close_candidate_usd']))
                  for date in aph_dates}
    assert aph_prices == dict(zip(aph_dates, map(D, ('129.96', '120.08', '61.56', '61.34'))))
    tape = pd.read_csv(CTA, dtype=str, usecols=['next_scheduled_session', 'security_id',
                                               'cta_consolidated_close_usd'])
    aph_tape = tape.loc[tape.security_id.eq(aph['security_id']) & tape.next_scheduled_session.eq(aph_dates[0])]
    assert len(aph_tape) == 1 and D(aph_tape.iloc[0].cta_consolidated_close_usd) == aph_prices[aph_dates[0]]
    aph_on_ex = aph_path.loc[pd.Timestamp(aph['ex_date'])]
    assert aph_on_ex.event_status == 'quantity_split_with_document' and aph_on_ex.split_ratio == 2
    aph_units = {D(item['held_units']) for item in stopped if item['key'] == aph['security_id'] and
                 item['day'] == aph['ex_date']}
    assert aph_units == {D(19)}

    vno_on_ex = paths.loc[paths.security_id.eq(vno['security_id']) & paths.date.eq(vno['ex_date'])].iloc[0]
    assert vno_on_ex.basis_failure and vno_on_ex.event_type == 'splits'
    assert D(str(vno_on_ex.provider_ratio)) == D(vno['provider_price_scale_event'])
    vno_inferred_close = (D(str(vno_on_ex.close_provider)) * D(str(vno_on_ex.provider_to_nominal_scale)) /
                          D(vno['provider_price_scale_event'])).quantize(D('0.01'))
    assert vno_inferred_close == D(vno['first_close_usd']['VNO'])
    vno_units = {int(item['held_units']) for item in stopped if item['key'] == vno['security_id'] and
                 item['day'] == vno['ex_date']}
    assert vno_units == {29}
    vno_units = vno_units.pop()
    whole, fraction_numerator = divmod(vno_units * vno['new_security_quantity_numerator'],
                                        vno['new_security_quantity_denominator'])
    ue_fraction = D(fraction_numerator) / D(vno['new_security_quantity_denominator'])
    assert whole == 14 and ue_fraction == D('0.5') and vno['cash_in_lieu']['pay_date'] is None

    save_json(CASES / 'round2_verification.json', {
        'development_cutoff': share_terms['development_cutoff'],
        'cash_terms': len(cases),
        'cash_terms_matching_existing_path_event': len(matched),
        'cash_path_events_cleared_by_existing_scale_checks': len(confirmed),
        'distinct_initial_cash_blockers_mapped': len(affected_cash & confirmed_keys),
        'cash_path_event_rows': rows,
        'aph': {
            'pre_split_cta_close_usd': [aph_dates[0], str(aph_prices[aph_dates[0]])],
            'conditional_close_usd': {key: str(price) for key, price in aph_prices.items()},
            'position_units_before': str(aph_units.pop()), 'position_units_after': '38',
        },
        'vno': {
            'split_code_invalid_as_share_multiplier': True,
            'post_action_price_scale_point_agrees_with_issuer_close': True,
            'vno_units_before_and_after': vno_units, 'whole_ue_units': whole,
            'ue_fraction_for_cash_in_lieu': str(ue_fraction),
            'indicative_fraction_mark_usd': str(ue_fraction * D(vno['first_close_usd']['UE'])),
            'actual_cash_in_lieu_usd': None, 'actual_broker_credit_date': None,
        },
        'inputs': [file_info(path) for path in (CASH, SHARES, REPLAY, BASELINE, CTA)],
        'code': file_info(Path(__file__)),
    })


if __name__ == '__main__':
    main()

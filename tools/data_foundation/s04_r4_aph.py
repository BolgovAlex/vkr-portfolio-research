"""Restore APH carried marks with the published March 2021 split."""

from argparse import ArgumentParser
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from math import isclose
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_paths as paths
from tools.data_foundation import s04_replay_continuity as r2
from tools.data_foundation import sources_cta_summary as cta
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/evidence_r4/aph'
OVERLAY = OUT / 'carried_marks.csv'
CASES = r2.CASES.with_name('share_actions_round2.json')
CTA_INDEX = cta.OUT / 'cta_index_development.csv'
SECURITY = 'CUSIP.032095101'
SYMBOL = 'APH'
SIGNAL = pd.Timestamp('2021-02-26')
SPLIT = pd.Timestamp('2021-03-05')
FIRST = pd.Timestamp('2021-04-05')
LAST = pd.Timestamp('2021-06-01')
NOMINAL = 'nominal_close_candidate_usd'
STATUS = 'carried_nominal_close_after_documented_split'
WITNESSES = tuple(map(date.fromisoformat, ('2021-02-26', '2021-03-04', '2021-03-05',
                                          '2021-04-01', '2021-04-05', '2021-05-03', '2021-06-01')))


def load_case(cutoff):
    packet = load_json(CASES)
    assert pd.Timestamp(packet['development_cutoff']) == cutoff and LAST <= cutoff
    case, = [item for item in packet['actions'] if item['security_id'] == SECURITY]
    terms = pd.read_csv(r2.SPLITS, dtype=str, keep_default_na=False)
    terms = terms.loc[terms.source_symbol.eq(SYMBOL)].copy()
    assert len(terms) == 1
    term = terms.iloc[0]
    assert case['source_symbol'] == term.source_symbol == SYMBOL
    assert pd.Timestamp(case['ex_date']) == pd.Timestamp(term.event_date) == SPLIT
    assert term.event_type == 'splits' and term.amount_or_ratio == case['old_share_quantity_factor'] == '2'
    assert pd.Timestamp(case['announced_date']) <= SIGNAL
    assert pd.Timestamp(case['ex_date_publicly_documented_by']) < SPLIT
    assert case['security_distribution_date'] == term.pay_date and pd.Timestamp(term.pay_date) < SPLIT
    terms['date'] = SPLIT
    terms['source_url'] = case['sources']['occ_48325_effective_date_and_cusip']
    return case, terms


def build_overlay():
    signals, bars, events, calendar, special, identity, terms, cutoff = paths.sources()
    case, split = load_case(cutoff)
    terms = pd.concat([terms, split], ignore_index=True)
    assert not terms.duplicated(['source_symbol', 'date', 'event_type']).any()
    anchor = signals.loc[signals.security_id.eq(SECURITY) & signals.signal_date.eq(SIGNAL)]
    assert len(anchor) == 1
    signal = anchor.iloc[0]
    anchor_scale = signal.provider_to_nominal_scale
    assert signal.source_symbol == SYMBOL and isclose(anchor_scale, 8, rel_tol=1e-6)
    published = pd.Timestamp(signal.latest_anchor_published_at_utc)
    assert published <= pd.Timestamp(signal.signal_at_utc) and published.date() < SPLIT.date()
    planned = paths.planned_paths(anchor, calendar)
    assert planned.end.tolist() == [pd.Timestamp('2021-04-01')]
    provider = signal.v1_security_id

    def replay_until(end):
        local_bars = bars.loc[bars.v1_security_id.eq(provider) & bars.date.between(SIGNAL, end)]
        local_events = events.loc[events.v1_security_id.eq(provider) & events.date.gt(SIGNAL) & events.date.le(end)]
        local_calendar = calendar.loc[calendar.date.le(end)]
        local_terms = terms.loc[terms.source_symbol.eq(SYMBOL) & terms.date.le(end)]
        return paths.mark_paths(planned.assign(end=end), local_bars, local_events, local_calendar,
                                special, identity, local_terms, end).set_index('date', verify_integrity=True)

    rerun = replay_until(LAST)
    assert rerun.loc[SPLIT, 'event_status'] == 'quantity_split_with_document'
    assert rerun.loc[rerun.split_ratio.ne(1)].index.tolist() == [SPLIT]
    assert not rerun.basis_failure.any() and not rerun.identity_failure.any()
    assert rerun.loc[rerun.index >= SPLIT, 'share_factor_from_anchor'].eq(2).all()
    carried = rerun.loc[FIRST:LAST]
    assert len(carried) == 41 and carried.event_status.eq('no_recorded_event').all()
    assert carried.bar_ok.all() and carried[NOMINAL].gt(0).all()
    assert carried[NOMINAL].eq((carried.close_provider * (anchor_scale / 2)).round(2)).all()
    pd.testing.assert_frame_equal(rerun.loc[:FIRST].drop(columns='end'), replay_until(FIRST).drop(columns='end'))
    inherited = pd.read_csv(r2.MARKS, parse_dates=['date', 'signal_date'])
    inherited = inherited.loc[inherited.security_id.eq(SECURITY) & inherited.signal_date.eq(SIGNAL)]
    inherited = inherited.set_index('date', verify_integrity=True)
    assert inherited.index.tolist() == carried.index.tolist()
    assert inherited.provider_to_nominal_scale.eq(anchor_scale).all() and inherited.identity_for_exit.all()
    assert inherited.v1_security_id.eq(provider).all() and inherited.source_symbol.eq(SYMBOL).all()
    assert pd.to_datetime(inherited.latest_anchor_published_at_utc, utc=True).eq(published).all()
    assert inherited.share_factor_from_anchor.eq(1).all() and inherited[NOMINAL].isna().all()
    assert inherited.quote_status.eq('unresolved_price_basis').all()
    assert not inherited.basis_failure.any() and not inherited.cash_failure.any()

    anchor_bar, = bars.loc[bars.v1_security_id.eq(provider) & bars.source_symbol.eq(SYMBOL)
                           & bars.date.eq(SIGNAL)].itertuples(index=False)
    assert anchor_bar.bar_ok
    witness_prices = {SIGNAL.date(): round(anchor_bar.close_provider * signal.provider_to_nominal_scale, 2)}
    witness_prices.update({day: rerun.at[pd.Timestamp(day), NOMINAL] for day in WITNESSES[1:]})
    overlay = carried.reset_index()[['date', 'security_id', 'signal_date', 'source_symbol',
                                     'close_provider', 'share_factor_from_anchor', NOMINAL]].rename(
        columns={NOMINAL: 'nominal_close_usd'})
    overlay['anchor_published_at_utc'] = published
    overlay['anchor_scale'] = signal.provider_to_nominal_scale
    overlay['expected_old_share_factor'] = 1.0
    overlay['expected_old_quote_status'] = 'unresolved_price_basis'
    overlay['effective_scale'] = signal.provider_to_nominal_scale / overlay.share_factor_from_anchor
    return overlay, witness_prices, case


def verify_cta(expected, *, fetch_missing=False):
    folder = OUT / 'cta'
    folder.mkdir(parents=True, exist_ok=True)
    index = pd.read_csv(CTA_INDEX, index_col='session')

    def check(day):
        name, size = index.loc[str(day), ['published_filename', 'file_size_bytes']]
        receipt, (row,) = cta.audit_day(day, {SYMBOL}, name, int(size), folder, not fetch_missing)
        assert receipt['url'] == cta.INDEX + name and row['source_symbol'] == SYMBOL
        assert row['cta_primary_listing_market'] == 'NYSE'
        assert row['cta_consolidated_prev_close_date'] == ''
        assert int(row['cta_consolidated_volume']) > 0 and int(row['cta_primary_volume']) > 0
        assert row['cta_consolidated_close_usd'] == row['cta_primary_close_usd'] == expected[day]
        return {'date': str(day), 'nominal_close_usd': expected[day], 'url': receipt['url'],
                'consolidated_volume': int(row['cta_consolidated_volume']),
                'consolidated_line': row['cta_consolidated_source_line'],
                'nyse_line': row['cta_primary_source_line']}

    with ThreadPoolExecutor(max_workers=3) as pool:
        return list(pool.map(check, WITNESSES))


def apply_aph(marks, actions):
    """Replace the 41 frozen held marks after verifying the already posted split."""
    overlay = pd.read_csv(OVERLAY, parse_dates=['date', 'signal_date']).set_index(r2.KEY, verify_integrity=True)
    assert len(overlay) == 41 and overlay.index.get_level_values('date').min() == FIRST
    assert overlay.index.get_level_values('date').max() == LAST
    assert overlay.index.get_level_values('security_id').unique().tolist() == [SECURITY]
    assert overlay.signal_date.eq(SIGNAL).all() and overlay.source_symbol.eq(SYMBOL).all()
    assert overlay.anchor_scale.sub(8).abs().lt(1e-6).all()
    assert overlay.effective_scale.eq(overlay.anchor_scale / overlay.share_factor_from_anchor).all()
    assert overlay.share_factor_from_anchor.eq(2).all() and overlay.nominal_close_usd.gt(0).all()
    assert overlay.nominal_close_usd.eq((overlay.close_provider * overlay.effective_scale).round(2)).all()
    split = actions[SPLIT.date()][SECURITY]
    assert split.source_symbol == SYMBOL and split.event_type == 'splits'
    assert split.event_status == 'quantity_split_with_document' and split.split_ratio == 2
    assert not split.basis_failure and not split.cash_failure
    assert not any(SECURITY in actions.get(day.date(), {}) for day in overlay.index.get_level_values('date'))
    previous = marks.loc[overlay.index]
    assert previous.signal_date.eq(overlay.signal_date).all() and previous[NOMINAL].isna().all()
    assert previous.quote_status.eq(overlay.expected_old_quote_status).all()
    assert previous.share_factor_from_anchor.eq(overlay.expected_old_share_factor).all()
    assert not previous.basis_failure.any() and not previous.cash_failure.any()
    marks.loc[overlay.index, NOMINAL] = overlay.nominal_close_usd
    marks.loc[overlay.index, 'share_factor_from_anchor'] = overlay.share_factor_from_anchor
    marks.loc[overlay.index, 'quote_status'] = STATUS
    return {'restored_held_marks': len(overlay), 'first_date': str(FIRST.date()), 'last_date': str(LAST.date()),
            'security_id': SECURITY, 'anchor_signal': str(SIGNAL.date()), 'split_ratio': split.split_ratio}


def main():
    parser = ArgumentParser(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    output.add_argument('--build', action='store_true')
    output.add_argument('--fetch-missing', action='store_true')
    args = parser.parse_args()
    overlay, expected, case = build_overlay()
    witnesses = verify_cta(expected, fetch_missing=args.fetch_missing)
    serialized = overlay.to_csv(index=False, lineterminator='\n')
    if args.build or args.fetch_missing:
        OVERLAY.write_bytes(serialized.encode('utf-8'))
        save_json(OUT / 'verification.json', {
            'security_id': SECURITY, 'symbol': SYMBOL, 'restored_held_marks': len(overlay),
            'signal_date': str(SIGNAL.date()), 'split_date': str(SPLIT.date()),
            'split_publicly_documented_by': case['ex_date_publicly_documented_by'],
            'anchor_scale': overlay.anchor_scale.iat[0], 'effective_scale': overlay.effective_scale.iat[0],
            'cta_witnesses': witnesses,
            'first_mark_unchanged_when_later_bars_and_events_omitted': True,
            'inputs': [file_info(path) for path in (paths.MARKS, paths.BARS, paths.EVENTS, paths.SESSIONS,
                       paths.DISTRIBUTIONS, paths.IDENTITIES, paths.TERMS, paths.PROTOCOL,
                       r2.MARKS, r2.SPLITS, CASES, CTA_INDEX)],
            'overlay': file_info(OVERLAY), 'code': file_info(Path(__file__)),
        })
    else:
        assert OVERLAY.read_text(encoding='utf-8') == serialized
        metadata = load_json(OUT / 'verification.json')
        assert metadata['cta_witnesses'] == witnesses and metadata['restored_held_marks'] == len(overlay)
        assert metadata['overlay'] == file_info(OVERLAY)
    print(f'APH: {len(overlay)} carried marks and {len(witnesses)} matched CTA sessions')


if __name__ == '__main__':
    main()

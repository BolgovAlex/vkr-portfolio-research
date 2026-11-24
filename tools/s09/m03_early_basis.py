"""Build valuation-only nominal marks for three early M03 splits and MET/BHF rights evidence."""

import argparse
from datetime import date
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_paths as series
from tools.s09 import m03_long_entry_probe as entry
from tools.s09.s04_economic_rights import RightsTape, SpinOff
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


MARK = 'nominal_close_candidate_usd'
ACTION = 'unresolved_basis_distribution_or_multiple_actions'
SPLITS = (
    ('HSIC', 'CUSIP.806407102', date(2017, 9, 15), 2, '2017-09-01', '2017-09-14', 161.15, 82.88,
     'https://www.sec.gov/Archives/edgar/data/1000228/000119312517259156/d442301dex991.htm',
     'https://www.miaxglobal.com/sites/default/files/alert-files/HSIC_Split_41708.pdf'),
    ('ISRG', 'CUSIP.46120E602', date(2017, 10, 6), 3, '2017-09-29', '2017-10-05', 1089.68, 361.47,
     'https://www.sec.gov/Archives/edgar/data/1035267/000103526717000139/a20170930ex-991.htm',
     'https://infomemo.theocc.com/infomemos?number=41919'),
    ('FISV', 'CUSIP.337738108', date(2018, 3, 20), 2, '2018-03-05', '2018-03-19', 147.24, 73.46,
     'https://investors.fiserv.com/node/42886/ixbrl-viewer', 'https://infomemo.theocc.com/infomemos?number=42704'),
)
MET, BHF = 'CUSIP.59156R108', 'CUSIP.10922N103'
BHF_RIGHT = 'CUSIP.10922N103:MET-2017-08-07-LOCKED'
OUT = ROOT / 'research/completion/m03_long_common/early_basis.json'
BHF_EVENTS = ROOT / 'data/release_v1/prices/raw/events_BHF.json'
SEPARATION = date(2017, 8, 7)
MET_NOTICE = 'https://www.sec.gov/Archives/edgar/data/1099219/000119312517252880/d392580d8k.htm'
TERMS = 'https://s201.q4cdn.com/280976757/files/doc_brighthouse/METBHCombined-Executed-Form-8937-Attachment-(1).pdf'


def provider_prices(symbol, key, low, high):
    columns = ['date', 'close_provider', 'open_provider', 'high_provider', 'low_provider', 'source_kind',
               'source_split_normalization_factor', 'ohlc_quality_valid']
    frame = pd.read_parquet(series.BARS, columns=columns, filters=[('source_symbol', '==', symbol),
                                                                   ('security_id', '==', key),
                                                                   ('date', '>=', low), ('date', '<=', high)])
    assert frame.source_kind.eq('yahoo_1d').all()
    assert frame.ohlc_quality_valid.all() and frame.close_provider.gt(0).all()
    assert frame.close_provider.between(frame.low_provider, frame.high_provider).all()
    assert frame.open_provider.between(frame.low_provider, frame.high_provider).all()
    return frame.set_index('date', verify_integrity=True).sort_index()


def missing_mark_rows(marks, problem, day):
    dates = marks.index.get_level_values('date')
    matches = marks.index.get_level_values('security_id') == problem.security_id
    rows = marks.loc[matches & (dates >= pd.Timestamp(day)) & marks.signal_date.eq(problem.signal_date)
                    & marks.quote_status.eq('unresolved_price_basis') & marks[MARK].isna()]
    assert len(rows) and rows.index[0] == (pd.Timestamp(day), problem.security_id)
    assert rows.basis_failure.sum() == 1 and rows.iloc[0].basis_failure
    return rows


def bridge(inputs, symbol, key, day, ratio, first_nominal, prior_nominal):
    marks, actions, _, clocks = inputs[:4]
    original = actions[day][key]
    assert original.event_status == ACTION and original.split_ratio == 1 and original.event_type == 'splits'
    assert original.basis_failure and not original.cash_failure and not original.cash_usd
    assert original.source_symbol == symbol
    signal = pd.read_parquet(series.MARKS, columns=['provider_to_nominal_scale', 'nominal_mark_admitted'],
                             filters=[('signal_date', '==', original.signal_date), ('security_id', '==', key)])
    assert len(signal) == 1 and signal.nominal_mark_admitted.iat[0]
    old_scale = float(signal.provider_to_nominal_scale.iat[0])
    prev = max(d for d in clocks if d < day)
    rows = missing_mark_rows(marks, original, day)
    prices = provider_prices(symbol, original.v1_security_id, str(prev), str(rows.index.get_level_values('date').max().date()))
    new_scale = old_scale / ratio
    assert abs(float(prices.at[str(prev), 'source_split_normalization_factor']) - old_scale) < 1e-6
    assert prices.loc[str(day):].source_split_normalization_factor.sub(new_scale).abs().max() < 1e-6
    assert round(float(prices.at[str(prev), 'close_provider']) * old_scale, 2) == prior_nominal == marks.at[(pd.Timestamp(prev), key), MARK]
    dates = rows.index.get_level_values('date').strftime('%Y-%m-%d')
    result = (prices.loc[dates].close_provider * new_scale).round(2)
    assert float(result.iloc[0]) == first_nominal
    return original, rows, result, old_scale, new_scale


def split_overlay(inputs):
    marks, events, decisions, clocks, releases, reference, halts, trade_keys, universe, sources = inputs
    marks = marks.copy()
    actions = dict(events)
    valuation_only = set()
    receipts = []
    for symbol, key, day, ratio, record, pay, prior, first, issuer, official in SPLITS:
        event, rows, values, before, after = bridge(inputs, symbol, key, day, ratio, first, prior)
        actions[day] = {**actions[day], key: event._replace(
            basis_failure=False, split_ratio=ratio, event_status='quantity_split_with_document',
            event_evidence=f'{issuer} | {official}',
        )}
        marks.loc[rows.index, MARK] = values.to_numpy()
        marks.loc[rows.index, 'quote_status'] = 'issuer_split_basis_valuation_only'
        marks.loc[rows.index, 'share_factor_from_anchor'] = rows.share_factor_from_anchor * ratio
        marks.at[(pd.Timestamp(day), key), 'basis_failure'] = False
        valuation_only.update((stamp.date(), key) for stamp, key in rows.index)
        receipts.append({'ticker': symbol, 'security_id': key, 'ex_date': str(day), 'record_date': record,
                         'pay_date': pay, 'split_new_for_old': ratio, 'known_prior_nominal_close_usd': prior,
                         'reconstructed_ex_nominal_close_usd': first, 'old_provider_to_nominal_scale': before,
                         'new_provider_to_nominal_scale': after, 'valuation_marks': len(values),
                         'last_restored_mark': values.index[-1], 'issuer_evidence': issuer, 'exchange_evidence': official})
    known = trade_keys & valuation_only
    gated_trade_keys = trade_keys - valuation_only
    assert not gated_trade_keys & valuation_only and gated_trade_keys <= trade_keys
    final = (marks, actions, decisions, clocks, releases, reference, halts, gated_trade_keys, universe, sources)
    return final, {'source': 'released_as_of_fund_scale_divided_by_verified_quantity_split',
                   'restored': receipts, 'valuation_only_marks': len(valuation_only), 'new_trade_keys': 0,
                   'removed_existing_positive_volume_keys_at_valuation_only_marks': len(known)}


def met_packet(inputs):
    marks, events, _, clocks = inputs[:4]
    original = events[SEPARATION][MET]
    assert original.basis_failure and original.event_type == 'splits' and original.cash_usd == 0
    before = max(day for day in clocks if day < SEPARATION)
    rows = missing_mark_rows(marks, original, SEPARATION)
    parent = provider_prices('MET', original.v1_security_id, str(before), str(rows.index.get_level_values('date').max().date()))
    child = provider_prices('BHF', 'US.CIK0001685040.COMMON', str(SEPARATION), str(max(clocks)))
    assert abs(float(parent.at[str(before), 'source_split_normalization_factor']) - 1.122) < 1e-6
    assert parent.loc[str(SEPARATION):].source_split_normalization_factor.eq(1).all() and child.source_split_normalization_factor.eq(1).all()
    assert round(float(parent.at[str(before), 'close_provider']) * 1.122, 2) == marks.at[(pd.Timestamp(before), MET), MARK] == 53.92
    available = parent.loc[str(SEPARATION):].close_provider.round(2)
    locked = child.close_provider.round(2)
    assert available.iat[0] == 48.53 and locked.iat[0] == 61.72
    assert set(locked.index) == {str(day) for day in clocks if day >= SEPARATION}
    assert not load_json(BHF_EVENTS)['chart']['result'][0].get('events')
    native = marks.xs(BHF, level='security_id')[MARK].dropna()
    for stamp, price in native.items():
        day = stamp.date().isoformat()
        if day in locked:
            assert price == locked.at[day]
    return {'parent': 'MET', 'child': 'BHF', 'parent_id': MET, 'child_id': BHF, 'locked_child_id': BHF_RIGHT,
            'record_date': '2017-07-19', 'distribution': '2017-08-04', 'ex_date': str(SEPARATION), 'ratio': [1, 11],
            'parent_units_unchanged': True, 'child_units_locked': True, 'fractional_price_mark_only': True,
            'cash_in_lieu_amount_or_date_proven': False, 'parent_prior_close_usd': 53.92, 'issuer_parent_ex_close_usd': 48.53,
            'issuer_child_ex_close_usd': 61.72, 'parent_and_right_ex_value_per_held_share_usd': round(48.53 + 61.72 / 11, 8),
            'parent_marks_valuation_only_usd': available.to_dict(), 'child_marks_valuation_only_usd': locked.to_dict(),
            'new_trade_keys': 0, 'cash_book_delta_at_event_usd': 0, 'terms': TERMS, 'issuer_notice': MET_NOTICE}



def prepare(inputs):
    """Apply integer splits and register a separately locked MET distribution."""
    original = inputs
    inputs, splits = split_overlay(inputs)
    packet = met_packet(inputs)
    marks, actions, signals, clocks, releases, reference, halts, trades, universe, sources = inputs
    actions = {**actions, SEPARATION: {key: event for key, event in actions[SEPARATION].items() if key != MET}}
    parent_points = [(pd.Timestamp(day), MET) for day in packet['parent_marks_valuation_only_usd']]
    parent_prices = list(packet['parent_marks_valuation_only_usd'].values())
    assert marks.loc[parent_points, MARK].isna().all()
    marks.loc[parent_points, MARK] = parent_prices
    marks.loc[parent_points, 'quote_status'] = 'issuer_spin_off_basis_valuation_only'
    marks.at[(pd.Timestamp(SEPARATION), MET), 'basis_failure'] = False
    child_prices = packet['child_marks_valuation_only_usd']
    index = pd.MultiIndex.from_tuples([(pd.Timestamp(day), BHF_RIGHT) for day in child_prices], names=marks.index.names)
    child_marks = pd.DataFrame({MARK: list(child_prices.values()), 'quote_status': 'locked_spinoff_valuation_only',
                                'basis_failure': False, 'cash_failure': False}, index=index)
    marks = pd.concat([marks, child_marks], verify_integrity=True).sort_index()
    valuation_only = frozenset((day.date(), key) for day, key in [*parent_points, *index])
    rights = RightsTape(spin_offs={(SEPARATION, MET): SpinOff(BHF_RIGHT, 1, 11)}, valuation_only=valuation_only)
    prepared = rights.prepare((marks, actions, signals, clocks, releases, reference, halts, trades, universe, sources))
    assert prepared[2] is original[2] and prepared[3] is original[3]
    assert prepared[7] <= original[7] and not prepared[7] & valuation_only
    assert {pair for pair in prepared[7] if pair[1] == BHF} == {pair for pair in original[7] if pair[1] == BHF}
    evidence = {'splits': splits, 'met_spin_off_evidence': packet, 'original_bhf_signal_rows_preserved':
                sum(int(frame.security_id.eq(BHF).sum()) for frame in signals.values()), 'new_trade_keys': 0,
                'positive_volume_keys_removed': len(original[7] - prepared[7]),
                'inputs': [file_info(path) for path in (series.BARS, series.MARKS, BHF_EVENTS, Path(entry.__file__))]}
    return prepared, rights, evidence


def run():
    _, inputs = entry.stage_inputs()
    _, _, evidence = prepare(inputs)
    return evidence


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--output', type=Path, default=OUT)
    cli.add_argument('--check', action='store_true')
    args = cli.parse_args()
    data = run()
    if args.check:
        assert load_json(args.output) == data
    else:
        save_json(args.output, data)
    print(data['splits'])
    print('MET', len(data['met_spin_off_evidence']['parent_marks_valuation_only_usd']),
          len(data['met_spin_off_evidence']['child_marks_valuation_only_usd']))


if __name__ == '__main__':
    main()

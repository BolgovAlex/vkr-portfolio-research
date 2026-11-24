"""Supply valuation-only ISRG closes after the last released S04 position mark."""

import argparse
from datetime import date
from decimal import Decimal, ROUND_HALF_UP
import gzip
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pandas as pd

from tools.s09 import m03_early_basis as early
from tools.s09 import m03_long_all_events as actions
from tools.s09 import m03_long_entry_probe as entry
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_s01_monthly_replay_r2'
REPORT = OUT / 'isrg_basis.json'
ARCHIVE = OUT / 'nasdaq_isrg_frozen.csv.gz'
EVENTS = ROOT / 'data/release_v1/prices/raw/events_ISRG.json'
ADMISSIONS = entry.released.ADMISSIONS
CUSIP = 'CUSIP.46120E602'
PROVIDER_ID = 'US.CIK0001035267.COMMON'
SYMBOL = 'ISRG'
FIRST_MISSING = date(2018, 1, 3)
ANCHOR = date(2018, 1, 2)
END = date(2019, 4, 1)
BLOB_SHA1 = 'fec1546e37404d5bce80e17be53dee5df3091140'
BLOB_SHA256 = 'ec96d800d365069cc57e1380ab0cf409c1ac6fc994fbeb9e3edd7c7cd295da29'
SUBSET_SHA256 = '8601a9dd56cb0cbb83db4f214f19aeac7053aefb6cb70d7052198da10648338b'
ARCHIVE_URL = ('https://github.com/dieperdev/nasdaq-stock-data/blob/'
               '0352380b59129a878249aedbb1723696c893f920/data/ISRG.csv')
IDENTITY_URL = 'https://www.sec.gov/Archives/edgar/data/102909/000093247119006087/intuitivesurgicalinc.htm'
CENT = Decimal('.01')


def archived_nasdaq():
    data = gzip.decompress(ARCHIVE.read_bytes())
    assert sha256(data).hexdigest() == SUBSET_SHA256
    price = pd.read_csv(BytesIO(data), dtype=str)
    price.index = pd.to_datetime(price.Date, format='%m/%d/%Y').dt.strftime('%Y-%m-%d')
    assert price.index.is_unique and price.index.is_monotonic_decreasing
    return price.sort_index()


def apply(tape):
    marks, events, signals, clocks, releases, cta, halts, trade, universe, files = tape
    _, _, split, ratio, _, _, _, split_nominal, issuer, clearing = next(
        terms for terms in early.SPLITS if terms[1] == CUSIP)
    assert max(clocks) == END
    action = events[split][CUSIP]
    assert action.source_symbol == SYMBOL and action.v1_security_id == PROVIDER_ID
    assert action.split_ratio == ratio == 3 and not action.basis_failure and not action.cash_failure
    prior_signal = pd.read_parquet(early.series.MARKS, columns=['provider_to_nominal_scale', 'nominal_mark_admitted'],
                                  filters=[('signal_date', '==', action.signal_date), ('security_id', '==', CUSIP)])
    assert len(prior_signal) == 1 and prior_signal.nominal_mark_admitted.iat[0]
    anchor_scale = float(prior_signal.provider_to_nominal_scale.iat[0]) / ratio
    scale = Decimal(3)
    assert abs(anchor_scale - float(scale)) < 1e-6
    official = pd.read_parquet(ADMISSIONS, columns=['signal_date', 'ticker', 'provider_ticker', 'signal_at_utc',
                                                  'ticker_known_at_utc', 'cusip_known_at_utc'],
                              filters=[('security_id', '==', CUSIP), ('signal_date', '>=', action.signal_date),
                                       ('signal_date', '<=', pd.Timestamp(END))])
    assert len(official) and official.ticker.eq(SYMBOL).all() and official.provider_ticker.eq(SYMBOL).all()
    for col in ('ticker_known_at_utc', 'cusip_known_at_utc'):
        assert official[col].le(official.signal_at_utc).all()
    assert all(CUSIP not in set(frame.security_id) for day, frame in signals.items() if day >= ANCHOR)
    raw, = load_json(EVENTS)['chart']['result']
    assert raw['meta']['symbol'] == SYMBOL and raw['meta']['exchangeTimezoneName'] == 'America/New_York'
    action_dates = {
        kind: sorted((pd.to_datetime(item['date'], unit='s', utc=True).tz_convert('America/New_York').date(),
                      item.get('splitRatio')) for item in detail.values())
        for kind, detail in raw.get('events', {}).items()
    }
    assert tuple(action_dates) == ('splits',)
    assert (split, '3:1') in action_dates['splits']
    assert not any(FIRST_MISSING <= day <= END for day, _ in action_dates['splits'])
    assert all(CUSIP not in rows for day, rows in events.items() if FIRST_MISSING <= day <= END)
    provider = early.provider_prices(SYMBOL, PROVIDER_ID, str(split), str(END))
    assert provider.source_split_normalization_factor.eq(float(scale)).all()
    all_days = [str(day) for day in clocks if split <= day <= END]
    assert provider.index.tolist() == all_days
    compared = archived_nasdaq()
    assert compared.index.equals(provider.index)
    assert compared.Volume.str.replace(',', '', regex=False).astype(int).gt(0).all()
    expected = compared.Close.str.removeprefix('$').map(
        lambda raw_close: (Decimal(raw_close) * scale).quantize(CENT, rounding=ROUND_HALF_UP))
    nominal = (provider.close_provider * float(scale)).round(2)
    assert nominal.map(lambda value: Decimal(str(value))).equals(expected)
    existing = marks.xs(CUSIP, level='security_id')[early.MARK].dropna().loc[str(split):str(END)]
    assert nominal.loc[str(split)] == split_nominal and nominal.loc[str(ANCHOR)] == 375.25
    assert nominal.loc[str(FIRST_MISSING)] == 383.82 and nominal.loc[str(END)] == 575.54
    assert len(existing) and existing.index.max() == pd.Timestamp(ANCHOR)
    assert existing.tolist() == nominal.loc[existing.index.strftime('%Y-%m-%d')].tolist()
    values = nominal.loc[str(FIRST_MISSING):str(END)]
    restored, keys = actions.add_marks(marks, values, CUSIP)
    assert len(keys) == len(values) == 312
    assert keys == {(day, CUSIP) for day in clocks if FIRST_MISSING <= day <= END}
    updated = restored, events, signals, clocks, releases, cta, halts, trade - keys, universe, files
    assert not updated[7] & keys and updated[7] <= trade
    return updated, {
        'security_id': CUSIP, 'ticker': SYMBOL, 'provider_security_id': PROVIDER_ID,
        'last_existing_mark': str(ANCHOR), 'first_missing_close': str(FIRST_MISSING), 'last_added_close': str(END),
        'last_existing_close_usd': '375.25', 'first_added_close_usd': '383.82', 'last_added_close_usd': '575.54',
        'valuation_only_marks': len(values), 'cash_events_added': 0, 'trade_keys_added': 0,
        'existing_trade_keys_suppressed': len(trade & keys),
        'issuer_split_effective': str(split), 'issuer_split_new_for_old': ratio, 'issuer_split_source': issuer,
        'clearing_split_source': clearing, '2018_year_end_same_cusip_source': IDENTITY_URL,
        's02_same_symbol_admissions': len(official),
        'new_provider_to_nominal_scale': str(scale), 's04_scale_after_issuer_ratio': anchor_scale,
        'nasdaq_cent_agreement_sessions': len(expected),
        'nasdaq_original_archive_url': ARCHIVE_URL, 'nasdaq_git_blob_sha1': BLOB_SHA1,
        'nasdaq_full_blob_sha256_verified_at_extraction': BLOB_SHA256,
        'nasdaq_scoped_uncompressed_sha256': SUBSET_SHA256,
        'nasdaq_scoped_dates': [str(split), str(END)],
        'provider_action_events_in_scope': 0, 'scope': 'Incumbent NAV marks only, no roster change or order execution.',
        'inputs': list(map(file_info, (ARCHIVE, EVENTS, ADMISSIONS, early.series.BARS, early.series.MARKS,
                                      Path(early.__file__), Path(actions.__file__), Path(__file__)))),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    _, original = entry.stage_inputs()
    prepared, _, _ = actions.prepare(original)
    _, evidence = apply(prepared)
    if args.check:
        assert load_json(REPORT) == evidence
    else:
        save_json(REPORT, evidence)
    print(evidence['first_missing_close'], evidence['valuation_only_marks'], evidence['nasdaq_cent_agreement_sessions'])


if __name__ == '__main__':
    main()

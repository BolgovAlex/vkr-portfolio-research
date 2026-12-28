"""Prepare the time-stamped S02 price roster and causal annual-report candidates."""

import argparse
import json
import re

import numpy as np
import pandas as pd

from tools.data_foundation.s03_edgar import OUT, ROOT, digest, read_indexes
from tools.s03_bridge import BRIDGE, CUTOFF, FACTS, KEYS, PRICE_FIELDS


LOCAL = OUT / 'local'
S02_FINAL = ROOT / 'research/stages/s02/final'
S02_CURRENT = ROOT / 'research/data_foundation/s02'
S02_BASE = ROOT / 'research/stage_close/s02'
S03_BASE = ROOT / 'research/stage_close/s03'
SCAFFOLD = ROOT / 'data/long_history/market/monthly_signals.csv'
ROSTER = S02_CURRENT / 'admissions.parquet'
PRICES = S02_CURRENT / 'price_features.parquet'
ADJUDICATIONS = S02_FINAL / 'identity_adjudications.csv'
KEY = ['signal_date', 'security_id']
PRICE_KEY = [*KEY, *PRICE_FIELDS]
IDENTITY_FIELDS = ['issuer_name', 'ticker', 'membership_accession', 'membership_available_at_utc', 'signal_at_utc']
DATE_LIMIT = pd.Timestamp(CUTOFF)


def file_info(path):
    return {'path': path.relative_to(ROOT).as_posix(), 'sha256': digest(path.read_bytes()), 'bytes': path.stat().st_size}


def dataset_receipts():
    hashes = json.loads((S02_FINAL / 'run.json').read_bytes())
    expected = {**hashes['input_hashes'], **hashes['outputs'],
                **json.loads((S02_BASE / 'build_manifest.json').read_bytes())['outputs'],
                **json.loads((S02_CURRENT / 'run.json').read_bytes())['outputs'],
                **{row['path']: row['sha256'] for row in
                   json.loads((S03_BASE / 'long_manifest.json').read_bytes())['inputs']}}
    receipts = [file_info(path) for path in (ROSTER, PRICES, BRIDGE, FACTS, SCAFFOLD, ADJUDICATIONS)]
    for receipt in receipts:
        if receipt['path'] in expected and expected[receipt['path']] != receipt['sha256']:
            raise ValueError(f"Changed frozen input {receipt['path']}")
    return receipts


def normalize_name(value):
    # Remove EDGAR registration-state annotations and ordinary corporate endings.
    value = re.sub(r'(?:\s*/[A-Z]{2,4}/?)+\s*$', '', value.upper().strip(' *'))
    value = re.sub(r'\([A-Z]{1,2}\)|\*', ' ', value)
    value = value.replace('&', ' AND ').replace("'", '').replace('.', '')
    words = re.findall(r'[A-Z0-9]+', value)
    if words[:1] == ['THE']:
        words.pop(0)
    if words[-1:] == ['THE']:
        words.pop()
    while words and words[-1] in {'INC', 'INCORPORATED', 'CORP', 'CORPORATION', 'CO', 'COMPANY', 'LTD', 'LIMITED', 'PLC'}:
        words.pop()
    return ' '.join(words)


def roster():
    filters = [('signal_date', '<=', DATE_LIMIT)]
    base = pd.read_parquet(ROSTER, columns=[*KEYS, *IDENTITY_FIELDS, 'source_release'], filters=filters)
    prices = pd.read_parquet(PRICES, columns=PRICE_KEY, filters=filters)
    canonical = prices.merge(base, on=KEY, how='left', validate='one_to_one', indicator=True)
    assert canonical._merge.eq('both').all() and len(canonical) == len(base)
    result = canonical.drop(columns='_merge').sort_values(KEY).reset_index(drop=True)
    assert not result.duplicated(KEY).any()
    assert result.signal_date.max() <= DATE_LIMIT and result.membership_available_at_utc.le(result.signal_at_utc).all()
    assert np.isfinite(result[PRICE_FIELDS]).all().all()
    result['signal_date'] = result.signal_date.dt.strftime('%Y-%m-%d')
    result['name_key'] = result.issuer_name.map(normalize_name)
    return result


def bridge():
    result = pd.read_parquet(BRIDGE, columns=[*KEY, 'issuer_cik', 'issuer_link_valid_from', 'issuer_link_valid_to_exclusive'])
    for field in ('signal_date', 'issuer_link_valid_from', 'issuer_link_valid_to_exclusive'):
        result[field] = result[field].dt.strftime('%Y-%m-%d')
    adjudications = pd.read_csv(ADJUDICATIONS, dtype=str)
    for row in adjudications.itertuples(index=False):
        blocked = (result.security_id.eq(row.security_id) & result.issuer_cik.eq(row.frozen_comparator_cik)
                   & result.signal_date.lt(row.end_date_exclusive))
        result = result.loc[~blocked]
    return result


def asof_edgar_names(prices, annual_index):
    names = prices.loc[prices.name_key.str.len().ge(3), [*KEY, 'name_key']]
    filings = annual_index.assign(name_key=annual_index.edgar_name.map(normalize_name))
    candidates = names.merge(filings, on='name_key', validate='many_to_many')
    days = (pd.to_datetime(candidates.signal_date) - pd.to_datetime(candidates.filed)).dt.days
    return candidates.loc[days.between(1, 550) & candidates.form.isin(['10-K', '10-K405'])].copy()


def collectable_reports(prices, index):
    structured = pd.read_parquet(FACTS, columns=['cik', 'available_date', 'period_end'],
                                 filters=[('available_date', '<=', CUTOFF)])
    date_cik = asof_edgar_names(prices, index)
    date_cik = date_cik.loc[date_cik.groupby(KEY).cik.transform('nunique').eq(1)]
    by_cik = {cik: tuple(group[['available_date', 'period_end']].itertuples(index=False, name=None))
              for cik, group in structured.groupby('cik')}
    need = set()
    for signal, cik in date_cik[['signal_date', 'cik']].drop_duplicates().itertuples(index=False, name=None):
        minimum = (pd.Timestamp(signal) - pd.Timedelta(days=550)).date().isoformat()
        if not any(available <= signal and period >= minimum for available, period in by_cik.get(cik, ())):
            need.add((signal, cik))
    needs = pd.DataFrame(sorted(need), columns=['signal_date', 'cik'])
    scores = date_cik.merge(needs, on=['signal_date', 'cik'], validate='many_to_one')
    scores = scores.groupby('archive').agg(potential_rows=('signal_date', 'size'), first_signal=('signal_date', 'min')).reset_index()
    selected = index.merge(scores, on='archive', validate='many_to_one')
    # Prioritize broad gains while interleaving years to avoid concentrating all recovery in one cohort.
    selected['filing_year'] = selected.filed.str[:4]
    selected = selected.sort_values(['potential_rows', 'filed', 'archive'], ascending=[False, True, True])
    selected['rank_in_filing_year'] = selected.groupby('filing_year').cumcount()
    return selected.sort_values(['rank_in_filing_year', 'potential_rows', 'archive'], ascending=[True, False, True])


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--last-year', type=int, default=2021)
    args = cli.parse_args()
    LOCAL.mkdir(parents=True, exist_ok=True)
    dataset_receipts()
    prices = roster()
    index = read_indexes(last_year=args.last_year)
    index = index.drop_duplicates(['cik', 'form', 'filed', 'archive'])
    candidates = collectable_reports(prices, index)
    candidates.to_parquet(LOCAL / 'annual_report_candidates.parquet', index=False)
    index.to_parquet(LOCAL / 'edgar_annual_index.parquet', index=False)
    print(f'{len(prices)} S02 rows across {prices.signal_date.nunique()} months; {len(index)} EDGAR index rows')
    print(candidates.groupby('filing_year').size().to_string())


if __name__ == '__main__':
    main()

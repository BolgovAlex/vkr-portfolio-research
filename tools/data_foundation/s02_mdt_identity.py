"""Date the change of listing identity behind the reused MDT ticker."""

from pathlib import Path

import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, save_json


OUT = ROOT / 'research/stages/s02/mdt_identity'
ADMISSIONS = ROOT / 'research/data_foundation/s02/admissions.parquet'
WINDOWS = ROOT / 'research/data_foundation/s02_daily/development_signal_windows.parquet'
OLD = 'CUSIP.585055106'
NEW = 'CUSIP.G5960L103'
NEW_SESSION = pd.Timestamp('2015-01-27')
KNOWN_BY = pd.Timestamp('2015-01-28T00:00:00Z')
END = pd.Timestamp('2021-12-31')


def build():
    dated = pd.read_parquet(ADMISSIONS, filters=[('provider_ticker', '==', 'MDT'), ('signal_date', '<=', END)],
        columns=['signal_date', 'signal_at_utc', 'security_id', 'issuer_name', 'membership_accession',
                 'cusip_evidence_accession'])
    assert set(dated.security_id) == {OLD, NEW} and not dated.signal_date.duplicated().any()
    mask = dated.security_id.eq(OLD) & dated.signal_at_utc.ge(KNOWN_BY)
    affected = dated.loc[mask].sort_values('signal_date').assign(
        status='quarantine_old_cusip_after_documented_exchange',
        effective_new_listing_date=NEW_SESSION.date().isoformat(), successor_security_id=NEW)
    assert affected.signal_date.min() >= NEW_SESSION
    assert (dated.loc[~mask & dated.security_id.eq(OLD), 'signal_date'] < NEW_SESSION).all()
    windows = pd.read_parquet(WINDOWS,
        filters=[('security_id', '==', NEW), ('provider_ticker', '==', 'MDT'), ('signal_date', '<=', END)])
    earlier_mask = windows.first_session.le(affected.signal_date.max())
    reviewed = windows.loc[earlier_mask].copy()
    assert len(reviewed) == 12 and reviewed.first_session.ge(NEW_SESSION).all()
    checked = {(x.signal_date.date().isoformat(), x.first_session.date().isoformat())
               for x in reviewed.itertuples(index=False)}
    assert len(checked) == len(reviewed)
    OUT.mkdir(parents=True, exist_ok=True)
    disposition = OUT / 'quarantine_keys.csv'
    affected.to_csv(disposition, index=False)
    result = {'ticker': 'MDT', 'old': OLD, 'successor': NEW, 'successor_listing': str(NEW_SESSION.date()),
              'old_listing_ended_before_this_signal_clock': KNOWN_BY.isoformat(), 'conversion_ratio': '1:1',
              'quarantined_old_admission_rows': len(affected),
              'first_quarantine_date': str(affected.signal_date.min().date()),
              'last_quarantine_date': str(affected.signal_date.max().date()),
              'reviewed_successor_windows': [{'signal': day, 'first_session': first} for day, first in sorted(checked)],
              'release_rows_changed': 0, 'automatic_membership_rekey_admitted': False,
              'sources': {
                  'completed_exchange': 'https://www.sec.gov/Archives/edgar/data/64670/000119312515020704/d860001d8k.htm',
                  'filed_date_receipt': 'https://www.sec.gov/Archives/edgar/data/64670/000119312515020704/0001193125-15-020704-index.htm',
                  'first_new_listing': 'https://www.sec.gov/Archives/edgar/data/1613103/000119312515021837/d859367dex991.htm',
                  'successor_cusip': 'https://www.sec.gov/Archives/edgar/data/902219/000090221916000911/SEC13G_Filing.htm',
              },
              'inputs': [file_info(ADMISSIONS), file_info(WINDOWS)], 'output': file_info(disposition),
              'code': file_info(Path(__file__))}
    save_json(OUT / 'result.json', result)
    print(len(affected), len(reviewed))


if __name__ == '__main__':
    build()

"""Add issuer cash terms and compare them against the frozen S04 price basis."""

import argparse
from datetime import datetime, timezone
from hashlib import sha256
import re
from urllib.request import Request, urlopen

import pandas as pd

from tools.data_foundation.s04_close_paths import KEY, OUT as BASE, mark_paths, planned_paths, sources
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/stages/s04/close_acceptance'
TERMS = OUT / 'dividend_terms.csv'
SOURCES = OUT / 'dividend_source_receipts.json'
OUTPUT = OUT / 'dividend_corrections.parquet'
CTA = ROOT / 'research/data_foundation/sources/cta_summary_all_rows.csv.gz'
ATT = 'https://investors.att.com/stock-information/historical-stock-information/historical-common-dividends/att-inc'
MERCK = 'https://www.merck.com/investor-relations/stock-info/'
ATT_PATTERN = r'<td[^>]*>\s*(\d{2}-\d{2}-\d{2})\s*</td>\s*<td[^>]*>\s*(\d{2}-\d{2}-\d{2})\s*</td>\s*<td[^>]*>\s*\$([\d.]+)\s*</td>'
MERCK_PATTERN = (r'Ex-Dividend\s*</div>\s*(\d{2}/\d{2}/\d{4})</p>.*?Record\s*</div>\s*'
                 r'(\d{2}/\d{2}/\d{4})</p>.*?Payable\s*</div>\s*(\d{2}/\d{2}/\d{4})</p>.*?'
                 r'Amount\s*</div>\s*\$([\d.]+)\s*</p>.*?Type\s*</div>\s*Cash\s*</p>')
KEYS = [*KEY, 'date']
MANUAL = [
    ('FTV', '2018-02-22', '2018-02-23', '2018-03-29', '.07', '2018-01-23',
     'https://investors.fortive.com/sec-filings/all-sec-filings/content/0001659166-18-000129/a20180330-10q.htm',
     '10-Q confirms paid amount and record date'),
    ('ROL', '2020-05-08', '2020-05-11', '2020-06-10', '.08', '2020-04-28',
     'https://www.rollins.com/investor-relations/sec-filings/quarterly-reports/content/0001171200-20-000327/0001171200-20-000327.pdf',
     '10-Q confirms nominal cash before later split'),
    ('NI', '2014-04-28', '2014-04-30', '2014-05-20', '.25', '2014-03-25',
     'https://www.sec.gov/Archives/edgar/data/1111711/000111171115000008/R33.htm',
     '10-K quarterly table gives nominal amount; dates from https://investors.nisource.com/stock-performance/historical-dividends/default.aspx'),
    ('ETR', '2019-02-13', '2019-02-14', '2019-03-01', '.91', '',
     'https://cdn.entergy.com/userfiles/content/investor_relations/pdfs/2019_Annual_Report.pdf',
     'Annual report gives Q1 nominal gross cash; March 1 payment in issuer 2019 Form 8937; non-dividend distribution'),
]


def collect(calendar):
    receipts = []
    bodies = []
    for url in (ATT, MERCK):
        req = Request(url, headers={'User-Agent': 'Mozilla/5.0'})
        with urlopen(req, timeout=30) as response:
            data = response.read()
            bodies.append(data.decode('utf-8'))
            receipts.append({'url': url, 'http_status': response.status, 'sha256': sha256(data).hexdigest(),
                             'bytes': len(data), 'retrieved_at_utc': datetime.now(timezone.utc).isoformat()})
    rows = list(MANUAL)
    day_list = pd.DatetimeIndex(calendar.date)
    for paid, recorded, cash in re.findall(ATT_PATTERN, bodies[0]):
        paid = datetime.strptime(paid, '%m-%d-%y').date()
        recorded = pd.Timestamp(datetime.strptime(recorded, '%m-%d-%y').date())
        if not 2010 <= paid.year <= 2021 or recorded not in day_list:
            continue
        lag = 2 if recorded < pd.Timestamp('2017-09-07') else 1
        date_ex = day_list[day_list.get_loc(recorded) - lag].date()
        rows.append(('T', date_ex.isoformat(), str(recorded.date()), str(paid), cash, '', ATT,
                     'Issuer amount and payable date; regular ex-date inferred and required to agree with archive'))
    for ex, recorded, paid, cash in re.findall(MERCK_PATTERN, bodies[1], flags=re.S):
        ex, recorded, paid = [datetime.strptime(value, '%m/%d/%Y').date() for value in (ex, recorded, paid)]
        if 2010 <= ex.year <= 2021 and paid.year <= 2021:
            rows.append(('MRK', str(ex), str(recorded), str(paid), cash, '', MERCK, 'Issuer explicit ex-date and payable'))
    table = pd.DataFrame(rows, columns=['source_symbol', 'event_date', 'record_date', 'pay_date',
                                       'amount_or_ratio', 'announced_date', 'source_url', 'evidence_scope'])
    assert table.source_symbol.value_counts().loc[['T', 'MRK']].ge(40).all()
    table['event_type'] = 'dividends'
    table.sort_values(['source_symbol', 'event_date']).to_csv(TERMS, index=False)
    save_json(SOURCES, {'sources': receipts, 'terms': file_info(TERMS)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--download', action='store_true')
    args = parser.parse_args()
    signals, bars, events, calendar, special, identity, terms, cutoff = sources()
    if args.download:
        collect(calendar)
    assert load_json(SOURCES)['terms'] == file_info(TERMS)
    extra = pd.read_csv(TERMS, dtype=str, keep_default_na=False)
    extra['date'] = pd.to_datetime(extra.event_date)
    terms = pd.concat([terms, extra], ignore_index=True)
    assert not terms.duplicated(['source_symbol', 'date', 'event_type']).any()
    cohort = signals.loc[signals.source_symbol.isin(extra.source_symbol)]
    paths = mark_paths(planned_paths(cohort, calendar), bars, events, calendar, special, identity, terms, cutoff)
    baseline = pd.read_parquet(BASE / 'development_path_events.parquet')
    changed = paths.merge(baseline[KEYS + ['cash_failure']], on=KEYS, validate='one_to_one',
                          suffixes=('', '_baseline'))
    # For T the issuer's unadjusted cash history and the archive's normalization differ.
    # Replace an unresolved amount only with a separate CTA check of the pre-event price scale.
    tape = pd.read_csv(CTA, usecols=['signal_date', 'security_id', 'source_symbol', 'cta_consolidated_close_usd'],
                       parse_dates=['signal_date'])
    references = paths.loc[paths.date.eq(paths.entry) & paths.source_symbol.eq('T'),
                            [*KEY, 'date', 'source_symbol', 'nominal_close_candidate_usd']].merge(
        tape, on=[*KEY, 'source_symbol'], how='inner', validate='one_to_one')
    reliable = references.loc[(references.cta_consolidated_close_usd -
                               references.nominal_close_candidate_usd).abs().round(6).le(.01)]
    t_refs = pd.MultiIndex.from_frame(reliable[KEY])
    att_benefits = (pd.MultiIndex.from_frame(changed[KEY]).isin(t_refs) & changed.source_symbol.eq('T')
                    & changed.cash_failure_baseline & changed.entry.lt(changed.date)
                    & ~changed.basis_failure & changed.nominal_close_candidate_usd.notna()
                    & changed.source_url.eq(ATT))
    pay = pd.to_datetime(changed.pay_date, errors='coerce')
    assert pay[att_benefits].le(cutoff).all() and pay[att_benefits].ge(changed.loc[att_benefits, 'date']).all()
    changed.loc[att_benefits, 'cash_usd'] = pd.to_numeric(changed.loc[att_benefits, 'amount_or_ratio'])
    changed.loc[att_benefits, 'payable_on'] = pay[att_benefits]
    changed.loc[att_benefits, 'cash_failure'] = False
    changed.loc[att_benefits, 'event_status'] = 'primary_cash_and_cta_supported_price_basis'
    changed.loc[att_benefits, 'event_evidence'] = ATT
    applicable = changed.cash_failure_baseline & changed.cash_usd.gt(0) & ~changed.cash_failure
    corrected = changed.loc[applicable, baseline.columns].copy()
    assert len(corrected) and not corrected.basis_failure.any() and corrected.split_ratio.eq(1).all()
    corrected.to_parquet(OUTPUT, index=False)
    summary = {'unique_distributions': len(corrected.drop_duplicates(['security_id', 'date'])),
               'path_event_rows_corrected': len(corrected), 'corrected_by_symbol': corrected.source_symbol.value_counts().to_dict(),
               'att_scales_checked_against_cta': int(att_benefits.sum()),
               'inputs': [file_info(path) for path in (TERMS, SOURCES, CTA, BASE / 'development_path_events.parquet')],
               'output': file_info(OUTPUT)}
    save_json(OUT / 'dividend_verification.json', summary)
    print({key: value for key, value in summary.items() if key not in ('inputs', 'output')})


if __name__ == '__main__':
    main()

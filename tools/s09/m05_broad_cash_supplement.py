"""Reconcile exact-issue M05 pre-origin cash terms and synchronized donor support."""

import argparse
from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal
from functools import cache
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from tools.s09 import m05_broad_source_audit as price_audit


ROOT = price_audit.ROOT
ORIGIN = price_audit.ORIGIN
OUT = ROOT / 'research/completion/m05_broad_cash_supplement'
REVIEWED = OUT / 'reviewed_terms.csv'
V1 = price_audit.EVENTS
S04 = ROOT / 'research/data_foundation/s04/development_path_events.parquet'
S04_RECEIPT = S04.with_name('verification.json')
QUARANTINE = ROOT / 'data/release_v1/dividends/paydate_quarantine.csv'
MARKET_SENSITIVITY = 'issuer_aggregate_and_independent_market_dates_sensitivity'
TWO_VENDOR = 'two_secondary_vendors_agree_not_primary_certification'
EXCHANGE = 'exchange_API_nominal_cash'
PRIMARY = 'issuer_nominal_record_and_pay_archive_ex'


@dataclass(frozen=True)
class Terms:
    amount_usd: str
    pay_date: str
    evidence_grade: str
    source_path: Path
    source_url: str = ''
    declared_date: str = ''
    record_date: str = ''
    ex_date_source: str = ''
    identity_source: str = ''
    contemporaneous_pay_source: bool = False


@cache
def receipt(path):
    return price_audit.file_info(path)


def csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False, low_memory=False)


def exact_events(coverage, start):
    keys = coverage[['security_id', 'ticker', 'provider_ticker', 'v1_security_id']]
    events = csv(V1)
    events = events.loc[events.event_date.gt(start) & events.event_date.le(ORIGIN)]
    events = events.rename(columns={'security_id': 'v1_security_id'})
    events = keys.merge(events, left_on=['v1_security_id', 'ticker', 'provider_ticker'],
                       right_on=['v1_security_id', 'source_symbol', 'provider_symbol'],
                       validate='one_to_many')
    assert set(events.event_type) == {'dividends'}
    assert not events.duplicated(['security_id', 'event_date']).any()
    assert set(events.cash_match) == {'True', 'False'}
    return events.sort_values(['event_date', 'security_id'])


def accepted_s04(events):
    expected = {row['path']: row for row in price_audit.load_json(S04_RECEIPT)['outputs']}
    info = receipt(S04)
    assert info == expected[info['path']]
    keys = set(zip(events.security_id, events.v1_security_id, events.ticker, events.event_date,
                   strict=True))
    path_events = pd.read_parquet(S04, filters=[
        ("date", ">=", pd.Timestamp(events.event_date.min())),
        ("date", "<=", pd.Timestamp(ORIGIN)),
    ])
    permitted = path_events.loc[~path_events.basis_failure & ~path_events.cash_failure
                                & path_events.event_type.eq('dividends') & path_events.cash_usd.gt(0)]
    out = defaultdict(list)
    for row in permitted.itertuples(index=False):
        ex = row.date.date().isoformat()
        identity = row.security_id, row.v1_security_id, row.source_symbol, ex
        if identity not in keys:
            continue
        key = row.security_id, ex
        dates = row.payable_on.date().isoformat()
        source = str(row.event_evidence)
        candidate = Terms(str(row.cash_usd), dates, row.cash_source_grade, S04,
                          source if source.startswith('https://') else '',
                          ex_date_source=source)
        if candidate not in out[key]:
            out[key].append(candidate)
    assert all(len({(Decimal(t.amount_usd), t.pay_date) for t in candidates}) == 1
               for candidates in out.values())
    return out


def reviewed_terms(events):
    v1_rows = {(row.security_id, row.event_date): row for row in events.itertuples(index=False)}
    by_symbol = {(row.ticker, row.event_date): row for row in v1_rows.values()}

    def add(path, ticker, ex, amount, pay, grade, url, *, security='', record='', declared='',
            witness='', identity='', contemporaneous=False):
        row = by_symbol.get((ticker, ex))
        if row is None or not amount or not pay:
            return
        if security:
            assert row.security_id == security, (ticker, ex, row.security_id, security)
        assert (not declared or declared < ex) and ex < pay
        assert not record or ex <= record <= pay
        assert url.startswith('https://'), (path, ticker, ex)
        result[(row.security_id, ex)].append(Terms(
            amount, pay, grade, path, url, declared, record, witness, identity, contemporaneous))

    result = defaultdict(list)
    quarantine = csv(QUARANTINE).set_index(['provider_symbol', 'ex_date'], verify_integrity=True)
    for row in csv(REVIEWED).itertuples(index=False):
        assert (row.security_id, row.ex_date) in v1_rows
        original = v1_rows[(row.security_id, row.ex_date)]
        witness = f'https://stockscan.io/stocks/{row.ticker}/dividend-history'
        if row.evidence_grade == MARKET_SENSITIVITY:
            source = quarantine.loc[(original.provider_symbol, row.ex_date)]
            assert source.digrin_pay_dates == row.pay_date
            assert Decimal(source.digrin_amount_diagnostic) == Decimal(row.amount_usd)
            assert receipt(ROOT / source.digrin_source_file)['sha256'] == source.digrin_sha256
        else:
            assert (not original.payment_date or original.payment_date == row.pay_date)
        add(REVIEWED, row.ticker, row.ex_date, row.amount_usd, row.pay_date,
            row.evidence_grade, row.source_url, security=row.security_id, record=row.record_date,
            declared=row.declared_date, witness=witness, identity=row.identity_source,
            contemporaneous=row.evidence_grade == PRIMARY)

    path = price_audit.CASH_OVERLAY
    for row in csv(path).itertuples(index=False):
        add(path, row.ticker, row.ex_date, row.amount_usd, row.pay_date,
            'issuer_nominal_and_dated_market_ex', row.issuer_source, security=row.security_id,
            record=row.record_date, declared=row.declared_date, witness=row.ex_date_source)

    path = ROOT / 'research/stages/s04/cash_continuity/issuer/dividend_terms.csv'
    for row in csv(path).itertuples(index=False):
        add(path, row.symbol, row.event_date, row.amount_usd, row.pay_date,
            row.evidence_grade, row.source_url, record=row.record_date,
            declared=row.announced_date)

    path = ROOT / 'research/stages/s04/close_acceptance/dividend_terms.csv'
    for row in csv(path).itertuples(index=False):
        if row.event_type == 'dividends':
            add(path, row.source_symbol, row.event_date, row.amount_or_ratio, row.pay_date,
                'issuer_nominal_reviewed_s04', row.source_url, record=row.record_date,
                declared=row.announced_date)

    path = ROOT / 'research/stages/s04/evidence_r3/cash/cash_overlay.csv'
    for row in csv(path).itertuples(index=False):
        add(path, row.symbol, row.date, row.amount_usd, row.pay_date,
            row.evidence_grade, row.source_url, security=row.security_id,
            record=row.record_date, witness=row.additional_source_url)

    path = ROOT / 'research/completion/m03_wide_development/long_actions/cash_terms_extended.csv'
    for row in csv(path).itertuples(index=False):
        if row.tier == 'issuer_terms_with_dated_ex':
            add(path, row.ticker, row.ex_date, row.amount_usd, row.pay_date,
                row.tier, row.primary_url, security=row.security_id, record=row.record_date,
                declared=row.declared_date, witness=row.ex_date_witness)

    path = S04.with_name('primary_event_terms.csv')
    for row in csv(path).itertuples(index=False):
        if row.event_type == 'dividends':
            add(path, row.symbol, row.event_date, row.amount_or_ratio, row.pay_date,
                'issuer_nominal_reviewed_s04', row.source_url, record=row.record_date,
                declared=row.announced_date)
    return result


def v1_candidate(event):
    if event.cash_match == 'False':
        return []
    assert event.cash_currency_independent == 'USD'
    assert event.cash_source_tier in (EXCHANGE, TWO_VENDOR)
    return [Terms(event.cash_amount_independent, event.payment_date, event.cash_source_tier,
                  V1, event.cash_primary_url, event.declaration_date, event.record_date)]


def source_rows(events, sessions):
    reviews = reviewed_terms(events)
    s04 = accepted_s04(events)
    out = []
    for event in events.itertuples(index=False):
        key = event.security_id, event.event_date
        native = v1_candidate(event)
        carried = s04.get(key, []) if not native else []
        terms = [*reviews.get(key, []), *native, *carried]
        assert len({(Decimal(row.amount_usd), row.pay_date) for row in terms}) <= 1, (key, terms)
        selected = next(iter(terms), None)
        assert selected is not None, (key, 'No reviewed amount and pay date')
        amount = Decimal(selected.amount_usd)
        assert amount.is_finite() and amount > 0
        assert key[1] < selected.pay_date
        pay_index = sessions.searchsorted(selected.pay_date)
        ex_index = sessions.get_loc(event.event_date)
        assert ex_index < pay_index < len(sessions)
        cross_origin = selected.pay_date > ORIGIN
        pre_origin_primary = any(row.contemporaneous_pay_source and row.declared_date
                                 and row.declared_date < event.event_date for row in terms)
        sensitivity_only = selected.evidence_grade == MARKET_SENSITIVITY
        archival = not sensitivity_only and (not cross_origin or pre_origin_primary)
        original_source = event.cash_source_file
        original_sha = event.cash_source_sha256
        if selected.evidence_grade == MARKET_SENSITIVITY:
            original_source = 'data/release_v1/dividends/raw/digrin_PVH.html'
            original_sha = receipt(ROOT / original_source)['sha256']
        for source, declared_hash in ((original_source, original_sha),
                                      (event.cash_second_source_file, event.cash_second_source_sha256)):
            if source:
                assert receipt(ROOT / source)['sha256'] == declared_hash, (source, key)
        if selected.evidence_grade == EXCHANGE:
            basis = 'exchange_nominal_common_usd'
        elif selected.source_url:
            basis = 'issuer_nominal_common_usd'
        else:
            basis = 'archive_nominal_cash_reconciled_to_2019_issue'
        out.append({
            'security_id': event.security_id, 'ticker': event.ticker,
            'provider_ticker': event.provider_ticker, 'v1_security_id': event.v1_security_id,
            'ex_date': event.event_date, 'amount_usd': format(amount.normalize(), 'f'),
            'pay_date': selected.pay_date, 'declared_date': selected.declared_date,
            'record_date': selected.record_date, 'pay_session': sessions[pay_index],
            'pay_lag_sessions': pay_index - ex_index, 'basis_grade': basis,
            'evidence_grade': selected.evidence_grade, 'source_path': receipt(selected.source_path)['path'],
            'source_sha256': receipt(selected.source_path)['sha256'], 'source_url': selected.source_url,
            'ex_date_source': selected.ex_date_source or event.source_file,
            'v1_ex_event_path': event.source_file, 'v1_ex_event_sha256': event.source_sha256,
            'identity_source': selected.identity_source,
            'v1_cash_evidence_path': original_source, 'v1_cash_evidence_sha256': original_sha,
            'v1_second_cash_evidence_path': event.cash_second_source_file,
            'v1_second_cash_evidence_sha256': event.cash_second_source_sha256,
            'pay_date_after_origin': cross_origin,
            'contemporaneous_primary_pay_schedule': pre_origin_primary,
            'donor_primary_archival': archival, 'donor_sensitivity': True,
            'v1_cash_match': event.cash_match == 'True',
        })
    return pd.DataFrame(out)


def donor_rows(cash, close_dates):
    archival_blockers = set(cash.loc[~cash.donor_primary_archival, 'ex_date'])
    sensitivity_blockers = set(cash.loc[~cash.donor_sensitivity, 'ex_date'])
    out = []
    for width in (21, 63, 252):
        for index in range(len(close_dates) - width):
            dates = set(close_dates[index + 1:index + width + 1])
            out.append({
                'width': width, 'base_close': close_dates[index], 'first_return': close_dates[index + 1],
                'last_return': close_dates[index + width],
                'archival_supported': not dates & archival_blockers,
                'sensitivity_supported': not dates & sensitivity_blockers,
            })
    return pd.DataFrame(out)


def build():
    coverage, pricing = price_audit.build(price_audit.CASH_OVERLAY)
    published_coverage = csv(price_audit.OUT / 'coverage.csv')
    assert coverage.astype(str).equals(published_coverage)
    sessions = csv(price_audit.CALENDAR).date
    assert sessions.is_unique and sessions.is_monotonic_increasing
    sessions = pd.Index(sessions)
    close_dates = sessions[sessions <= ORIGIN][-price_audit.CLOSES:]
    events = exact_events(coverage, close_dates[0])
    cash = source_rows(events, sessions)
    assert len(cash) == pricing['cash_events'] == 905
    assert (~cash.v1_cash_match).sum() == pricing['cash_events_without_v1_match'] == 135
    donors = donor_rows(cash, close_dates)
    exclusions = cash.loc[~cash.donor_primary_archival]
    rollup = {
        'origin': ORIGIN, 'exact_issue_roster': len(coverage), 'source_close_sessions': len(close_dates),
        'source_return_sessions': len(close_dates) - 1,
        'provider_dividend_events': len(cash),
        'provider_basis_events_in_window': pricing['in_window_provider_basis_events'],
        'v1_cash_match_rows': int(cash.v1_cash_match.sum()),
        'v1_unmatched_rows_with_archived_or_reviewed_terms': int((~cash.v1_cash_match).sum()),
        'archival_eligible_cash_events': int(cash.donor_primary_archival.sum()),
        'sensitivity_eligible_cash_events': int(cash.donor_sensitivity.sum()),
        'issuer_aggregate_and_market_only_rows': cash.loc[
            cash.evidence_grade.eq(MARKET_SENSITIVITY), ['security_id', 'ticker', 'ex_date']
        ].to_dict('records'),
        'cross_origin_pay_date_rows': int(cash.pay_date_after_origin.sum()),
        'cross_origin_rows_with_contemporaneous_primary_schedule': int((
            cash.pay_date_after_origin & cash.contemporaneous_primary_pay_schedule).sum()),
        'archival_excluded_rows': exclusions[
            ['security_id', 'ticker', 'ex_date', 'pay_date', 'evidence_grade']
        ].to_dict('records'),
        'cash_events_by_evidence_grade': dict(sorted(Counter(cash.evidence_grade).items())),
        'donor_start_counts': {
            str(width): {
                'all_price_starts': len(group),
                'archival_supported': int(group.archival_supported.sum()),
                'sensitivity_supported': int(group.sensitivity_supported.sum()),
                'first_archival_start': group.loc[group.archival_supported, 'base_close'].min()
                if group.archival_supported.any() else None,
            } for width, group in donors.groupby('width')
        },
        'limits': [
            'Archival donor status permits archived reconciled cash, including explicitly graded two-vendor terms.',
            'PVH market dates and post-origin payable terms without contemporaneous primary publication are sensitivity only.',
            'The post-origin exchange calendar is used only to map confirmed or diagnostic payment lags, with no 2020 prices or labels.',
            'Synthetic-use evidence does not certify broker settlement, issuer terms for every row, held rights or trade admission.',
            'Provider Close is nominalized by the existing pre-origin S04 issue anchors and excludes dividend reinvestment.',
        ],
    }
    return cash, donors, rollup


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    cash, donors, summary = build()
    summary['inputs'] = price_audit.source_inputs() + [
        receipt(path) for path in (
            Path(__file__), Path(price_audit.__file__), price_audit.OUT / 'coverage.csv',
            price_audit.OUT / 'verification.json', QUARANTINE, S04_RECEIPT,
        )
    ] + [
        receipt(ROOT / path) for path in sorted(set(cash.source_path) - {receipt(V1)['path']})
    ]
    outputs = {
        'cash_events.csv': cash.to_csv(index=False, lineterminator='\n').encode(),
        'donor_starts.csv': donors.to_csv(index=False, lineterminator='\n').encode(),
    }
    summary['output_sha256'] = {name: sha256(data).hexdigest() for name, data in outputs.items()}
    outputs['verification.json'] = (json.dumps(summary, indent=2, ensure_ascii=False) + '\n').encode()
    for name, payload in outputs.items():
        path = OUT / name
        if args.check:
            assert path.read_bytes() == payload, path
        else:
            path.write_bytes(payload)
    print(summary['provider_dividend_events'], summary['archival_eligible_cash_events'],
          summary['donor_start_counts'])


if __name__ == '__main__':
    main()

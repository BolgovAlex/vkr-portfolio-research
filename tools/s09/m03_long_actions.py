"""Inventory dated S04 action evidence and build explicit cash overlays."""

import argparse
from collections import Counter
from datetime import date
from decimal import Decimal
from gzip import GzipFile
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path

import pandas as pd

from tools.s09 import m03_long_entry_probe as entry
from tools.stage_close.s03 import ROOT, file_info


OUT = ROOT / 'research/completion/m03_wide_development/long_actions'
TERMS = OUT / 'cash_terms.csv'
EXTENDED_TERMS = OUT / 'cash_terms_extended.csv'
BASIS_TERMS = OUT / 'basis_terms.csv'
DIVIDENDS = ROOT / 'data/release_v1/dividends'
CONSENSUS = DIVIDENDS / 'paydates_consensus.csv'
QUARANTINE = DIVIDENDS / 'paydate_quarantine.csv'
EXITS = ROOT / 'research/stages/s02/followup/terminal_terms.csv'
CLAIMS = ROOT / 'research/stages/s04/close_acceptance/terminal/verified_claims.csv'
GAPS = ROOT / 'research/stages/s04/close_acceptance/terminal/s04_nonterminal_bar_gaps.csv'
LONG_EXITS = tuple(sorted(path for path in (ROOT / 'research/stages/s09/wide_1990').glob('verified_exit*.csv')
                          if 'prices' not in path.name))
ISSUER = 'issuer_terms_with_dated_ex'
MARKET = 'market_date_sensitivity'


def read_rows(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def cash_terms(path=TERMS):
    rows = read_rows(path)
    rows = pd.concat([pd.DataFrame([{
        'security_id': row['security_id'], 'ticker': row['ticker'], 'ex_date': row['ex_date'],
        'amount_usd': row['amount'], 'declared_date': row['declared_date'], 'record_date': row['record_date'],
        'pay_date': row['pay_date'], 'tier': ISSUER, 'primary_url': row['issuer_notice'],
        'ex_date_witness': row.get('issuer_ex_date') or row.get('archive_ex_date'),
    } for row in entry.ISSUER_CONFIRMED_TERMS]), rows], ignore_index=True).fillna('')
    if rows.duplicated(['ex_date', 'security_id']).any():
        raise ValueError('duplicate dated cash term')
    return tuple(rows.sort_values(['ex_date', 'security_id']).itertuples(index=False))


def apply_cash_overlay(actions, terms, *, include_market=False):
    """Copy only affected dates. Leave nominations, prices and all other outcomes unchanged."""
    overlay = dict(actions)
    used = set()
    for row in terms:
        ex, record, pay = (date.fromisoformat(value) for value in (row.ex_date, row.record_date, row.pay_date))
        declaration = date.fromisoformat(row.declared_date) if row.declared_date else None
        amount = Decimal(row.amount_usd)
        if (row.tier not in (ISSUER, MARKET) or not ex <= record <= pay
                or (declaration is not None and declaration > ex)
                or not amount.is_finite() or amount <= 0 or not row.primary_url.startswith('https://')
                or not row.ex_date_witness):
            raise ValueError(f'invalid cash evidence for {row.security_id} on {ex}')
        key = ex, row.security_id
        if key in used:
            raise ValueError(f'duplicate cash evidence for {key}')
        used.add(key)
        if row.tier == MARKET and not include_market:
            continue
        event = overlay.get(ex, {}).get(row.security_id)
        if event is None or event.source_symbol != row.ticker or event.event_type != 'dividends':
            raise ValueError(f'cash evidence cannot match the dated S04 event {key}')
        exact_pay = pd.Timestamp(pay)
        if event.basis_failure or event.split_ratio != 1:
            raise ValueError(f'cash evidence cannot change a security distribution or basis event {key}')
        if not event.cash_failure:
            if Decimal(str(event.cash_usd)) != amount or event.payable_on != exact_pay:
                raise ValueError(f'cash evidence would overwrite an existing term {key}')
            continue
        if event.event_status != 'unresolved_cash_amount_or_payment' or event.cash_usd or pd.notna(event.payable_on):
            raise ValueError(f'inconsistent unresolved cash event {key}')
        overlay[ex] = {**overlay[ex], row.security_id: event._replace(
            cash_failure=False, cash_usd=float(amount), payable_on=exact_pay,
            event_status='long_development_' + row.tier,
            event_evidence=row.primary_url, cash_source_grade=row.tier,
        )}
    return overlay


def overlay_for_replay(tape, *, include_market=False, terms_path=TERMS):
    terms = cash_terms(terms_path)
    actions = apply_cash_overlay(tape[1], terms, include_market=include_market)
    receipts = [row._asdict() for row in terms if include_market or row.tier == ISSUER]
    return (*tape[:1], actions, *tape[2:]), {
        'receipt': file_info(terms_path), 'include_market': include_market, 'cash_terms': receipts,
    }


def classify(event):
    if event.basis_failure:
        return 'unresolved_basis_or_distribution'
    if event.cash_failure:
        return 'unresolved_cash'
    if event.split_ratio != 1:
        return 'split'
    return 'cash' if event.cash_usd else 'other_observed_action'


def first_possible_fills(inputs):
    rosters, _ = entry.nominations(inputs[2])
    first = {}
    for signal, ids in rosters.items():
        following = pd.Timestamp(inputs[2][signal].next_scheduled_session.iloc[0]).date()
        for key in ids:
            first.setdefault(key, following)
    return first


def indexed_rows(path, columns):
    return read_rows(path).set_index(columns, verify_integrity=True).to_dict('index')


def observe_actions(actions, first_fill, reviewed, basis_reviews):
    consensus = indexed_rows(CONSENSUS, ['provider_symbol', 'ex_date'])
    quarantine = indexed_rows(QUARANTINE, ['provider_symbol', 'ex_date'])
    for day, events in sorted(actions.items()):
        if not entry.START <= day <= entry.END:
            continue
        day_text = day.isoformat()
        for key, event in sorted(events.items()):
            first = first_fill.get(key)
            if first is None or first > day:
                continue
            witness_key = event.source_symbol, day_text
            witness = consensus.get(witness_key) or quarantine.get(witness_key) or {}
            review = reviewed.get((day_text, key))
            basis = basis_reviews.get((day_text, key), {})
            yield {
                'event_date': day_text, 'security_id': key, 'ticker': event.source_symbol,
                'first_possible_fill': first.isoformat(), 'could_hold_before_event': first < day,
                's04_kind': classify(event), 's04_status': event.event_status, 's04_source': event.event_evidence,
                'operation': event.event_type, 's04_split_ratio': event.split_ratio,
                's04_cash_usd': event.cash_usd or '', 's04_pay_date': (
                    event.payable_on.date().isoformat() if pd.notna(event.payable_on) else ''),
                'local_witness': ('pay_date_agreement' if witness_key in consensus else
                                  'quarantine' if witness_key in quarantine else ''),
                **{field: witness.get(field, '') for field in ('digrin_pay_dates', 'dividendhistory_pay_dates',
                    'digrin_amount_diagnostic', 'dividendhistory_amount_diagnostic',
                    'digrin_source_file', 'dividendhistory_source_file', 'digrin_sha256', 'dividendhistory_sha256')},
                'reviewed_cash_tier': review.tier if review else '',
                'basis_review_source': basis.get('primary_url', ''),
                'basis_review_operation': basis.get('operation', ''),
            }


def possible_records(rows, first_fill, date_field):
    first = rows.security_id.map({key: day.isoformat() for key, day in first_fill.items()}).fillna('9999-12-31')
    return rows.loc[rows[date_field].between(first, entry.END.isoformat())]


def long_exit_witnesses(first_fill):
    # A longer-history exit record uses provider aliases. Attach it only by exact
    # dated provider alias and retain unattached rows as separate source evidence.
    admissions = pd.read_parquet(entry.released.ADMISSIONS,
                                 columns=['signal_date', 'provider_ticker', 'security_id'])
    admissions = admissions.loc[admissions.signal_date.between(pd.Timestamp(entry.START), pd.Timestamp(entry.END))]
    for path in LONG_EXITS:
        for row in read_rows(path).itertuples(index=False):
            if not entry.START.isoformat() <= row.effective_date <= entry.END.isoformat():
                continue
            effective = date.fromisoformat(row.effective_date)
            matched = admissions.loc[admissions.provider_ticker.eq(row.old_ticker)
                                     & admissions.signal_date.lt(pd.Timestamp(effective))]
            keys = sorted(matched.security_id.unique())
            possible = [key for key in keys if key in first_fill and first_fill[key] < effective]
            yield {
                'event_id': row.event_id, 'effective_date': row.effective_date,
                'archive_alias': row.old_ticker, 'event_type': row.key_kind,
                'cash_per_share': row.cash_per_share, 'successor_ticker': row.successor_ticker,
                'successor_ratio': row.successor_ratio, 'source_url': row.source_url,
                'source_rows': str(path.relative_to(ROOT)), 'exact_dated_alias_ids': '|'.join(keys),
                'potential_holders_by_exact_alias': '|'.join(possible),
            }


def observed_mark_gaps(marks, first_fill):
    scoped = marks.loc[pd.IndexSlice[pd.Timestamp(entry.START):pd.Timestamp(entry.END), :], :]
    missing = scoped.loc[scoped.nominal_close_candidate_usd.isna(), ['quote_status']].reset_index()
    first = missing.security_id.map(first_fill)
    eligible = pd.to_datetime(first).le(missing.date)
    return missing.loc[eligible].sort_values(['date', 'security_id'])


def run(terms_path=EXTENDED_TERMS):
    _, inputs = entry.stage_inputs()
    terms = cash_terms(terms_path)
    first_fill = first_possible_fills(inputs)
    reviewed = {(row.ex_date, row.security_id): row for row in terms}
    basis = indexed_rows(BASIS_TERMS, ['event_date', 'security_id'])
    actions = inputs[1]
    issuer = apply_cash_overlay(actions, terms)
    broader = apply_cash_overlay(actions, terms, include_market=True)
    def changes(updated):
        return sum(updated[day][key] != actions[day][key] for day in updated for key in updated[day])

    observed = pd.DataFrame(observe_actions(actions, first_fill, reviewed, basis))
    terminal = possible_records(read_rows(EXITS), first_fill, 'effective_date')
    claims = possible_records(read_rows(CLAIMS), first_fill, 'effective_date')
    gaps = possible_records(read_rows(GAPS), first_fill, 'date')
    archive_exits = pd.DataFrame(long_exit_witnesses(first_fill)).sort_values(['effective_date', 'event_id'])
    mark_gaps = observed_mark_gaps(inputs[0], first_fill)
    packages = {'actions.csv.gz': observed, 'terminal_terms.csv': terminal,
                'terminal_claims.csv': claims, 'marked_gap_candidates.csv': gaps,
                'archive_exit_witnesses.csv': archive_exits, 'observed_unpriced_marks.csv': mark_gaps}
    unresolved = observed.loc[observed.s04_kind.str.startswith('unresolved')]
    inputs_list = [terms_path, BASIS_TERMS, CONSENSUS, QUARANTINE, EXITS, CLAIMS, GAPS, *LONG_EXITS, entry.CFO_PROVENANCE,
                   ROOT / 'research/stages/s04/long_3bp/result.json', entry.released.ADMISSIONS,
                   entry.released.WINDOWS, entry.released.BARS, entry.released.MANIFEST]
    summary = {
        'scope': 'Potential holders from 25 dated rosters. Action and quote inventories do not prove actual ownership, execution or settlement.',
        'first_signal': entry.START.isoformat(), 'last_audit_session': entry.END.isoformat(),
        'possible_issues': len(first_fill), 'actions': len(observed),
        's04_action_states': dict(sorted(Counter(observed.s04_kind).items())),
        'unresolved_cash_witnesses': dict(sorted(Counter(
            unresolved.loc[unresolved.s04_kind.eq('unresolved_cash'), 'local_witness'].replace('', 'none')).items())),
        'issuer_overlay_changes': changes(issuer), 'additional_market_overlay_changes': changes(broader) - changes(issuer),
        'basis_terms_with_source_rows': len(basis),
        'terminal_term_rows': len(terminal), 'terminal_claim_rows': len(claims),
        'long_archive_terminal_witnesses': len(archive_exits),
        'terminal_witnesses_with_exact_possible_holder': int(archive_exits.potential_holders_by_exact_alias.ne('').sum()),
        'marked_gap_candidates': len(gaps), 'unpriced_observed_mark_rows': len(mark_gaps),
        'inputs': list(map(file_info, inputs_list)),
        'code': [file_info(Path(__file__)), file_info(Path(entry.__file__))],
    }
    payloads = {}
    for path, frame in packages.items():
        payload = frame.to_csv(index=False, lineterminator='\n').encode()
        if path.endswith('.gz'):
            stream = BytesIO()
            with GzipFile(fileobj=stream, mode='wb', mtime=0) as archive:
                archive.write(payload)
            payload = stream.getvalue()
        payloads[path] = payload
    summary['outputs'] = {path: {'sha256': sha256(payload).hexdigest(), 'bytes': len(payload)}
                          for path, payload in payloads.items()}
    return {**payloads, 'summary.json': (json.dumps(summary, indent=2) + '\n').encode()}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--terms', default=EXTENDED_TERMS, type=Path)
    args = parser.parse_args()
    for relative, payload in run(args.terms).items():
        path = OUT / relative
        if args.check:
            assert path.read_bytes() == payload, path
        else:
            path.write_bytes(payload)
    if args.check:
        print('PASS: original long S04 action inventory and evidence tiers reproduced')


if __name__ == '__main__':
    main()

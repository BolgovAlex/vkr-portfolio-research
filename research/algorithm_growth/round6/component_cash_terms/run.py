"""Reconcile announced dividend components and a confirmed forward split in S09."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
import csv
from decimal import Decimal
import io
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.intuitive_splits import run as intuitive


HERE = Path(__file__).resolve().parent
COMPONENTS = HERE / 'components.csv'
TERMS = HERE / 'terms.csv'
SPLIT = HERE / 'forward_split.csv'
BEFORE = intuitive.HERE / 'result.json'
ROOT = intuitive.ROOT

TERM_FIELDS = ('date', 'security_id', 'symbol', 'pay_date', 'amount_usd', 'source_url',
               'evidence_grade', 'record_date', 'legal_security_id')


def component_terms(components_path=COMPONENTS):
    groups = defaultdict(list)
    with components_path.open(newline='') as stream:
        for row in csv.DictReader(stream):
            groups[row['date'], row['security_id']].append(row)
    terms = []
    for (day, issue), rows in sorted(groups.items()):
        first = rows[0]
        assert len({row['component'] for row in rows}) == len(rows)
        assert all(row['component'] in ('regular', 'special', 'fixed', 'variable') for row in rows)
        assert all(row[field] == first[field] for row in rows for field in ('symbol', 'record_date', 'pay_date'))
        assert all(row['source_url'].startswith('https://') for row in rows)
        amounts = [Decimal(row['amount_usd']) for row in rows]
        assert all(amount.is_finite() and amount > 0 for amount in amounts)
        terms.append({
            'date': day, 'security_id': issue, 'symbol': first['symbol'], 'pay_date': first['pay_date'],
            'amount_usd': str(sum(amounts)), 'source_url': first['source_url'],
            'evidence_grade': 'issuer_components_with_aligned_record_pay_and_dated_ex',
            'record_date': first['record_date'], 'legal_security_id': issue,
        })
    return terms, {issue: len(rows) for issue, rows in groups.items()}


def csv_payload(terms):
    with io.StringIO() as stream:
        writer = csv.DictWriter(stream, fieldnames=TERM_FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(terms)
        return stream.getvalue()


def audit():
    terms, component_counts = component_terms()
    assert TERMS.read_text() == csv_payload(terms)
    later = intuitive.later
    followup = later.followup
    terms_by_symbol = followup.check_terms(TERMS)
    assert terms_by_symbol == dict(sorted(Counter(row['symbol'] for row in terms).items()))
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    previous = json.loads(BEFORE.read_text())
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS)
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS, later.reused.TERMS, later.TERMS)
    before = coverage.run(ROOT, protocol, valuation_paths=valuation, identity_path=bridge.MOVES,
                          additional_terms=cash, split_terms=intuitive.TERMS)
    after = coverage.run(ROOT, protocol, valuation_paths=valuation, identity_path=bridge.MOVES,
                         additional_terms=(*cash, TERMS), split_terms=(intuitive.TERMS, SPLIT))
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare(before, after, tuple(path.relative_to(ROOT).as_posix() for path in (TERMS, SPLIT)), len(terms))
    for group in ('unique_unresolved_rights', 'window_gates'):
        assert all(counts['before'] == previous[group][key]['after'] for key, counts in changes[group].items())
    split = intuitive.arithmetic_witnesses(SPLIT)
    missing = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert missing['before'] - missing['after'] == len(terms) + len(split)
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (COMPONENTS, TERMS, SPLIT, followup.SESSIONS, followup.NO_SETTLEMENT,
                                       bridge.dated.MARKS, intuitive.TERMS)},
        'term_rows_by_symbol': terms_by_symbol,
        'verified_dividend_components': sum(component_counts.values()),
        'combined_dividend_terms': sum(count > 1 for count in component_counts.values()),
        'nominal_inventory_witnesses': split,
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()

"""Compare daily holding coverage with the verified subset of the CTA plan."""

from argparse import ArgumentParser
from collections import Counter
import csv
from io import StringIO
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.cta_hold_marks import sources
from research.algorithm_growth.round6.valuation_only import run as prior
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
MARKS = HERE / 'valuation_marks.csv'
FIELDS = ('date', 'security_id', 'ticker', 'nominal_close_usd', 'scope', 'execution_allowed', 'source_url',
          'source_sha256', 'consolidated_line', 'primary_line')


def accepted_prices(rows):
    accepted, rejected = [], Counter()
    for row in rows:
        consolidated = row['cta_consolidated_close_usd']
        primary = row['cta_primary_close_usd']
        if row['cta_primary_listing_market'] != 'NYSE':
            rejected['no_confirmed_nyse_listing'] += 1
        elif consolidated is None or primary is None:
            rejected['no_two_fresh_closes'] += 1
        elif consolidated != primary:
            rejected['close_mismatch'] += 1
        else:
            accepted.append({
                'date': row['date'], 'security_id': row['security_id'], 'ticker': row['ticker'],
                'nominal_close_usd': row['cta_consolidated_close_raw'],
                'scope': 'valuation_only', 'execution_allowed': False,
                'source_url': row['source_url'], 'source_sha256': row['source_sha256'],
                'consolidated_line': row['cta_consolidated_source_line'],
                'primary_line': row['cta_primary_source_line'],
            })
    return sorted(accepted, key=lambda row: (row['date'], row['security_id'])), rejected


def price_payload(rows):
    output = StringIO()
    writer = csv.DictWriter(output, fieldnames=FIELDS, lineterminator='\n')
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue()


def audit(write_marks):
    targets = sources.read_targets()
    outcomes = sources.capture_outcomes(targets)
    rows = sources.price_rows()
    accepted, rejected = accepted_prices(rows)
    before_paths = (prior.M03, prior.COURT, prior.wiki_source.EARLY)
    cash_paths = (prior.fortive.TERMS, prior.issuer.TERMS)
    previous_result = prior.HERE / 'result.json'
    reference = json.loads(previous_result.read_text())
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    before = coverage.run(ROOT, protocol, additional_terms=cash_paths, valuation_paths=before_paths,
                          include_missing_hold_marks=True)

    assert len(before['windows']) == reference['windows']
    assert all(before['source_sha256'][name] == sha for name, sha in reference['sources_sha256'].items())
    check_baseline = before['counts_by_layers'][prior.LAYER]
    for name, expected in reference['wiki_early']['unique_missing_marks'].items():
        assert check_baseline['unique_missing_keys'][name] == expected['after']
    for gate, expected in reference['wiki_early']['window_gates'].items():
        assert check_baseline[gate] == expected['after']
    assert sources.fixed_targets(before['missing_hold_marks']) == [item for day in targets.values() for item in day]

    prices = price_payload(accepted)
    if write_marks:
        MARKS.write_text(prices)
    else:
        assert MARKS.read_text() == prices
    after = coverage.run(ROOT, protocol, additional_terms=cash_paths, valuation_paths=(*before_paths, MARKS),
                         include_missing_hold_marks=True)
    accepted_keys = {(row['date'], row['security_id']) for row in accepted}
    assert len(accepted_keys) == len(accepted)
    before_keys, after_keys = (set(state['missing_hold_marks']) for state in (before, after))
    assert accepted_keys <= before_keys and after_keys == before_keys - accepted_keys
    report = prior.compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    return {
        'reference_result_sha256': coverage.digest(previous_result),
        'source_sha256': {path.name: coverage.digest(path) for path in
                          (sources.TARGETS, sources.OUTCOMES, sources.SNAPSHOTS, MARKS)},
        'windows': len(before['windows']),
        'planned_dates': len(targets),
        'planned_pairs': sum(len(day) for day in targets.values()),
        'capture_date_status': dict(sorted(Counter(row['result'] for row in outcomes.values()).items())),
        'captured_pairs': len(rows),
        'accepted_pairs': len(accepted),
        'accepted_by_ticker': dict(sorted(Counter(row['ticker'] for row in accepted).items())),
        'rejected_pairs_with_source': dict(sorted(rejected.items())),
        **report,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    assertions = parser.add_mutually_exclusive_group()
    assertions.add_argument('--check', action='store_true')
    assertions.add_argument('--write-marks', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(args.write_marks), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()

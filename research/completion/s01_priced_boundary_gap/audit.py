"""Потребность в биржевых записях для выпусков с полной номинальной оценкой."""

from argparse import ArgumentParser
import csv
from hashlib import sha256
import json
from pathlib import Path

from research.completion.s01_48_source_admission import audit as source
from research.completion.s01_boundary_evidence_gap import audit as market


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]


def audit(raw):
    panel = source.panel
    monthly = panel.monthly_paths
    freeze, months, rosters = monthly.frozen_rosters(ROOT)
    schedules, calendar = source.schedules_from_calendar(months)
    groups = source.groups_for_signals(ROOT, months, rosters)
    width = freeze['minimum_primary_width']
    targets, assignments, _ = source.dated_assignments(ROOT, rosters, schedules)
    quote_evidence = source.HERE / 'evidence.json'
    reference = json.loads(quote_evidence.read_text())
    expected = reference['receipts']
    assert targets.keys() == expected.keys()
    marks, receipts = monthly.load_cta(raw, targets, expected)
    if receipts != expected:
        raise ValueError(f'Отсутствуют ценовые квитанции: {sorted(expected.keys() - receipts.keys())}')
    assert panel.recover_padded_venue(raw, targets, marks, receipts) == reference['source_format_adjustment']

    by_month, eligible = [], {}
    for signal, days in schedules.items():
        pool = groups[signal]['pre_signal']
        records = panel.mark_records(signal, days, pool, marks, assignments)
        priced = {issue for issue, (_, _, _, _, full) in records.items() if full}
        same_venue = {issue for issue, (_, _, _, venues, full) in records.items() if full and venues == 1}
        eligible[signal] = priced
        by_month.append({
            'signal': signal, 'first': days[0], 'last': days[-1], 'pre_signal_issues': len(pool),
            'complete_dated_primary_marks': len(priced), 'complete_same_venue': len(same_venue),
            'surplus_priced_issues_above_width': len(priced) - width,
        })

    known, _ = market.certified_cells(schedules, rosters)
    market_scope = market.HERE / 'by_scope.csv'
    with market_scope.open(newline='') as stream:
        unrestricted = {int(row['signals']): row for row in csv.DictReader(stream) if row['scope'] == 'pre_signal'}
    by_horizon = []
    for count in (len(schedules) - 1, len(schedules)):
        signals = list(schedules)[:count]
        dates = [schedules[s][0] for s in signals] + [schedules[signals[-1]][-1]]
        assert all(schedules[s][-1] == dates[i + 1] for i, s in enumerate(signals))
        pools = [eligible[signal] for signal in signals]
        neighbors = [pools[:1], *([a, b] for a, b in zip(pools[:-1], pools[1:], strict=True)), pools[-1:]]
        independent = sum(
            max(max(0, width - len(pool & known.get(day, set()))) for pool in adjacent)
            for day, adjacent in zip(dates, neighbors, strict=True)
        )
        combined, certificate = market.minimum_gap(pools, dates, known, width)
        base = unrestricted[count]
        assert int(base['width']) == width and base['last_boundary'] == dates[-1]
        released = int(base['joint_minimum_additional_issue_sessions'])
        assert combined >= max(independent, released) and sum(certificate.values()) == combined
        by_horizon.append({
            'windows': count, 'last_boundary': dates[-1], 'required_issues_per_window': width,
            'issued_pre_signal_market_bound': released,
            'complete_priced_pool_separate_market_bound': independent,
            'complete_priced_pool_joint_market_bound': combined,
        })
    overview = {
        'reference_calendar_revision': calendar['base_revision'],
        'cta_days_verified': len(receipts),
        'cta_receipt_manifest_file_sha256': sha256(quote_evidence.read_bytes()).hexdigest(),
        'market_scope_file_sha256': sha256(market_scope.read_bytes()).hexdigest(),
        'priced_issue_window_paths': sum(map(len, eligible.values())),
        'priced_paths_with_confirmed_venue_change': sum(
            row['complete_dated_primary_marks'] - row['complete_same_venue'] for row in by_month),
        'minimum_priced_pool': min(map(len, eligible.values())),
        'maximum_priced_pool': max(map(len, eligible.values())),
        'windows_with_no_spare_priced_issues': sum(len(pool) == width for pool in eligible.values()),
        'strict_months_in_frozen_release': sum(
            int(row['strict_execution_cash_paths']) >= width for row in months.values()),
        'portfolio_or_forecast_outcomes_read': False,
    }
    return by_month, by_horizon, overview


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    months, horizons, overview = audit(args.raw)
    outputs = {
        'by_month.csv': market.csv_text(months),
        'by_horizon.csv': market.csv_text(horizons),
        'evidence.json': json.dumps(overview, ensure_ascii=False, indent=2) + '\n',
    }
    for name, text in outputs.items():
        path = HERE / name
        if args.check:
            if path.read_text() != text:
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(text)
    print(overview)
    for row in horizons:
        print(row)


if __name__ == '__main__':
    main()

"""Проверяет, дает ли выпуск резервных входов право открыть итоговый счет S01."""

from argparse import ArgumentParser
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path


HERE = Path(__file__).resolve().parent
PROTOCOL = json.loads((HERE / 'protocol.json').read_text())
QUOTE_FIELDS = ('dated_s02_issues', 'conditional_nominal_signal_and_253_closes',
                'conditional_cfo_and_nominal_signal', 'conditional_next_mark', 'conditional_cfo_and_next_mark')


def locked_input(path, checksum):
    data = path.read_bytes()
    if sha256(data).hexdigest() != checksum:
        raise ValueError(f'Изменился замороженный вход {path}')
    return data.decode()


def load_inputs(root):
    freeze = locked_input(root / 'research/completion/m06_freeze/protocol.json', PROTOCOL['frozen_protocol_sha256'])
    monthly = locked_input(root / 'research/completion/m06_reserved_release_review/by_month.csv',
                           PROTOCOL['frozen_coverage_sha256'])
    reserved = json.loads(freeze)['reserved']
    rows = list(csv.DictReader(monthly.splitlines()))
    signals = [row['signal_date'] for row in rows]
    assert signals == sorted(set(signals)) and len(signals) == reserved['scheduled_signals']
    assert (signals[0], signals[-1]) == (reserved['first_scheduled_signal'], reserved['last_scheduled_signal'])
    return reserved, rows


def price_support(cta, rows):
    scheduled = {row['scheduled_trade_date']: row for row in rows}
    requested = set(scheduled) | set(PROTOCOL['pilot_marks'])
    data = cta['received']
    assert cta['requested'] == sorted(requested) and cta['missing'] == sorted(requested - data.keys())
    assert data.keys() <= requested
    for day, receipt in data.items():
        assert receipt['file'] == 'CTA.Summary.EODSUM.' + day.replace('-', '') + '.csv'
        assert receipt['bytes'] > 0 and len(bytes.fromhex(receipt['sha256'])) == 32
        for field, cohort in (('scheduled', scheduled), ('pilot', PROTOCOL['pilot_marks'])):
            assert (field in receipt) == (day in cohort)
            if field not in receipt:
                continue
            evidence = receipt[field]
            if field == 'scheduled':
                assert evidence['s02_issues'] == int(scheduled[day]['dated_s02_issues'])
            assert (0 <= evidence['marks_agree_to_one_cent'] <= evidence['marks_in_both']
                    <= min(evidence['primary_marks'], evidence['consolidated_marks']))
            assert (max(evidence['primary_marks'], evidence['consolidated_marks'])
                    <= evidence['unique_literal_tickers'] <= evidence['s02_issues'])
    frames = {field: [item[field] for item in data.values() if field in item]
              for field in ('scheduled', 'pilot')}
    continuity = cta['pilot_continuity']
    assert continuity['received_marks'] == len(frames['pilot']) and continuity['required_marks'] == len(PROTOCOL['pilot_marks'])
    all_marks = continuity['tickers_with_every_required_primary_mark']
    observed = continuity['tickers_with_every_received_primary_mark']
    if frames['pilot']:
        assert 0 <= observed <= min(row['primary_marks'] for row in frames['pilot'])
    assert all_marks == (observed if continuity['received_marks'] == continuity['required_marks'] else None)
    return {'daily': {field: {'sessions': len(frame), 's02_issue_days': sum(r['s02_issues'] for r in frame),
                              'primary_mark_witnesses': sum(r['primary_marks'] for r in frame),
                              'days_with_200_primary_marks': sum(r['primary_marks'] >= 200 for r in frame),
                              'in_both': sum(r['marks_in_both'] for r in frame),
                              'agreed_to_one_cent': sum(r['marks_agree_to_one_cent'] for r in frame)}
                      for field, frame in frames.items()},
            'pilot_continuity': continuity}


def status_support(rows):
    source = json.loads((HERE / 'status_witness.json').read_text())
    rss = source['nasdaq_rss']
    scheduled = {row['scheduled_trade_date'] for row in rows}
    pilot = set(PROTOCOL['pilot_marks']) - {PROTOCOL['pilot_signal']}
    assert rss['records'].keys() == scheduled | pilot
    for key, dates in (('monthly', scheduled), ('october', pilot)):
        assert (rss[key]['sessions'], rss[key]['events']) == (len(dates), sum(rss['records'][day] for day in dates))
    assert rss['matched_at_close']['date'] in scheduled
    admin = source['admin_2022_10_04']
    for feed in ('CTS', 'UTP'):
        receipt = admin[feed]
        assert len(bytes.fromhex(receipt['sha256'])) == 32
        assert receipt['rows'] == sum(receipt['message_classes'].values())
        assert receipt['end'] == f"END|20221004|{receipt['rows']}"
    assert admin['union']['joint'] == admin['union']['expected_joint']
    assert admin['union']['s02'] < admin['union']['expected_s02']
    return {'rss_monthly': rss['monthly'], 'rss_october': rss['october'], 'admin_2022_10_04_union': admin['union']}


def assess(root):
    reserved, rows = load_inputs(root)
    cta = json.loads((HERE / 'cta_receipt.json').read_text())
    catalogue = json.loads((HERE / 'cta_inventory.json').read_text())
    primary = reserved['minimum_primary_width']
    fallback = reserved['fallback_width']
    minimum = reserved['minimum_common_completed_months']
    strict = [int(row['strict_execution_cash_paths']) for row in rows]
    counts = {key: [int(row[key]) for row in rows] for key in QUOTE_FIELDS}
    listed = catalogue['listed_sizes']
    assert set(listed) | set(catalogue['not_listed']) == set(cta['requested'])
    assert set(listed).isdisjoint(catalogue['not_listed'])
    assert all(receipt['bytes'] == listed[day] for day, receipt in cta['received'].items())
    joined = json.loads((HERE / 'joint_october_entry.json').read_text())
    entry = cta['received'][joined['date']]
    assert joined['cta_sha256'] == entry['sha256'] and joined['source_s02_sha256'] == PROTOCOL['s02_sha256']
    assert joined['signal'] == PROTOCOL['pilot_signal']
    assert joined['literal_cta_primary_marks'] == entry['pilot']['primary_marks']
    assert (0 <= joined['joint_subset_cta_primary_and_cts_admin'] <= joined['joint_cta_primary_and_cts_admin']
            <= min(joined['literal_cta_primary_marks'], joined['cts_admin_symbol_matches']))
    rights = json.loads((HERE / 'corporate_rights.json').read_text())['native_local_calculation']
    assert rights['archived_dividend_flags'] == sum(rights['status_counts'].values())
    assert rights['joint_dividend_flags'] == sum(rights['joint_status_counts'].values())
    per_month = []
    for row in rows:
        trade = row['scheduled_trade_date']
        price = cta['received'].get(trade, {}).get('scheduled', {})
        per_month.append({'signal': row['signal_date'], 'scheduled_trade': trade,
                          's02_issues': int(row['dated_s02_issues']),
                          'conditional_next_marks_in_frozen_release': int(row['conditional_next_mark']),
                          'cta_in_catalogue': trade in listed, 'cta_primary_mark_witnesses': price.get('primary_marks'),
                          'published_strict_paths': int(row['strict_execution_cash_paths'])})
    current = sum(paths >= primary for paths in strict)
    candidate = reserved['selected_candidate']
    return {
        'scheduled_months': len(rows), 'required_common_completed_months': minimum,
        'primary_width': primary, 'fallback_width_diagnostic': fallback,
        'published_strict_paths': sum(strict), 'published_strict_months': current,
        'published_strict_months_at_fallback_width': sum(paths >= fallback for paths in strict),
        'months_with_any_conditional_next_mark': sum(value > 0 for value in counts['conditional_next_mark']),
        'missing_conditional_next_mark': [r['signal_date'] for r in rows if not int(r['conditional_next_mark'])],
        'coverage': {field: {'keys': sum(values), 'minimum_width': min(values), 'maximum_width': max(values),
                             'months_at_primary_width': sum(x >= primary for x in values)}
                     for field, values in counts.items()},
        'standard_settlement_lags': dict(sorted(Counter(row['standard_lag'] for row in rows).items())),
        'cta_catalogue_scheduled_sessions': sum(item['cta_in_catalogue'] for item in per_month),
        'cta_quote_witnesses': price_support(cta, rows),
        'trading_status_witnesses': status_support(rows),
        'october_entry_price_and_admin': joined['joint_cta_primary_and_cts_admin'],
        'october_entry_price_and_admin_in_joint_cohort': joined['joint_subset_cta_primary_and_cts_admin'],
        'october_archive_dividend_flags': rights['archived_dividend_flags'],
        'october_archive_dividend_flags_in_joint_cohort': rights['joint_dividend_flags'],
        'selected_candidate': candidate, 'frozen_admission': reserved['admission'],
        'can_open_s01_outcomes': current >= minimum and candidate is not None and reserved['admission'],
        'hypothesis_status': reserved['hypothesis_status'], 'months': per_month,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--require-ready', action='store_true')
    args = parser.parse_args()
    report = assess(args.root)
    if args.check and report != json.loads((HERE / 'evidence.json').read_text()):
        raise SystemExit('Опубликованная сводка не совпала')
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.require_ready and not report['can_open_s01_outcomes']:
        raise SystemExit(2)


if __name__ == '__main__':
    main()

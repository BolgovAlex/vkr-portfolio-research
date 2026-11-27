"""Сверка календаря и фактически подтвержденных слоев октября 2023 по ключу выпуска."""

from argparse import ArgumentParser
import csv
import json
from pathlib import Path

import pandas as pd

from audit_venues import HERE, PLAN, classify_first_close
from research.completion.s01_close_trade_probe import audit_trades as prior
from tools.data_foundation.m02_reserved_roster import coverage


def frozen_calendar(root):
    for name, digest in PLAN['frozen_inputs'].items():
        assert prior.file_digest(root / name) == digest, name
    with (root / 'data/long_history/market/sessions.csv').open(newline='') as stream:
        schedule = [row['date'] for row in csv.DictReader(stream)
                    if PLAN['first_close'] <= row['date'] <= PLAN['last_close']]
    assert len(set(schedule)) == len(schedule) == PLAN['holder_sessions']
    assert schedule[0] == PLAN['first_close'] and schedule[-1] == PLAN['last_close']
    assert schedule[-2] == PLAN['next_signal']
    release_review = pd.read_csv(root / 'research/completion/m06_reserved_release_review/by_month.csv',
                                 dtype={'signal_date': str}).set_index('signal_date', verify_integrity=True)
    opening = release_review.loc[PLAN['opening_signal']]
    ending = release_review.loc[PLAN['next_signal']]
    assert opening.scheduled_trade_date == schedule[0] and ending.scheduled_trade_date == schedule[-1]
    freeze = json.loads((root / 'research/completion/m06_freeze/protocol.json').read_text())['reserved']
    assert freeze['admission'] is False and freeze['selected_candidate'] is None
    assert len(release_review) == freeze['scheduled_signals']
    return schedule, opening, ending, freeze, int(release_review.strict_execution_cash_paths.gt(0).sum())


def read_aligned_layer(path, roster, conditional_field):
    layer = pd.read_csv(path).set_index('security_id', verify_integrity=True)
    assert set(layer.index) == set(roster.index), path
    layer = layer.reindex(roster.index)
    assert layer.ticker.equals(roster.ticker), path
    assert layer[conditional_field].equals(roster.joint_candidate), path
    return layer


def report_month(root, raw_nyse):
    schedule, opening, ending, freeze, admitted = frozen_calendar(root)
    roster = coverage(PLAN['opening_signal'])
    _, identifiers = prior.roster(root)
    assert len(roster) == opening.dated_s02_issues == len(identifiers)
    assert roster.ticker.to_dict() == {key: ticker for ticker, key in identifiers.items()}
    assert int(roster.joint_candidate.sum()) == opening.conditional_cfo_and_next_mark
    assert pd.to_datetime(roster.holder_exit_session).eq(schedule[-1]).all()

    conditional = set(roster.loc[roster.joint_candidate, 'ticker'])
    venues, nyse_entries = classify_first_close(root, raw_nyse, identifiers, conditional)
    assert venues == json.loads((HERE / 'venues.json').read_text())
    prices = read_aligned_layer(HERE / 'prices_issues.csv', roster, 'conditional_candidate')
    rights = read_aligned_layer(HERE / 'rights_by_issue.csv', roster, 'joint_candidate')
    access = json.loads((HERE / 'auctions_access.json').read_text())['exit']
    assert access['date'] == PLAN['last_close'] and access['primary_execution_feed_available'] is False
    assert access['confirmed_primary_venue_prints'] is None
    auctions = json.loads((HERE / 'auctions_receipt.json').read_text())
    ending_marks = auctions['exit_cta_marks_and_corrections']['eodsum']
    price_evidence = json.loads((HERE / 'prices_evidence.json').read_text())
    ending_price_receipt = price_evidence['cta_source_receipts'][PLAN['last_close']]
    assert ending_marks['sha256'] == access['cta_eodsum']['sha256'] == ending_price_receipt['sha256']
    ending_held_marks = sum(ending_marks['fresh_marks_by_primary_venue_for_held_roster'].values())
    assert ending_held_marks == price_evidence['daily_marks'][PLAN['last_close']]['fresh_primary']
    for key in ('cta_same_venue_hold_marks', 'vendor_ohlcv_hold_marks'):
        assert prices[key].between(0, len(schedule)).all()
    assert rights.complete_rights_path.notna().all()

    entry_observed = roster.index.isin(nyse_entries)
    all_primary_marks = prices.cta_same_venue_hold_marks.eq(len(schedule))
    all_archive_marks = prices.vendor_ohlcv_hold_marks.eq(len(schedule))
    entry_and_marks = entry_observed & all_primary_marks
    right_complete = rights.complete_rights_path
    by_scope = {}
    for label, mask in (('opening_s02', roster.ticker.notna()), ('conditional_m06', roster.joint_candidate)):
        by_scope[label] = {
            'issues': int(mask.sum()),
            'verified_nyse_entry_closing_trade_and_status': int((mask & entry_observed).sum()),
            'complete_primary_daily_marks': int((mask & all_primary_marks).sum()),
            'complete_vendor_ohlcv_daily_marks': int((mask & all_archive_marks).sum()),
            'nyse_entry_and_complete_primary_daily_marks': int((mask & entry_and_marks).sum()),
            'complete_documented_corporate_rights': int((mask & right_complete).sum()),
            'verified_terms_for_observed_events': int(rights.loc[mask, 'verified_event_terms'].sum()),
            'nyse_entry_prices_and_documented_rights': int((mask & entry_and_marks & right_complete).sum()),
        }
    return {
        'opening_signal': PLAN['opening_signal'],
        'next_signal': PLAN['next_signal'],
        'holder_dates': schedule,
        'opening_trade': {'date': opening.scheduled_trade_date, 'settlement': opening.settlement_date,
                          'first_spendable_open': opening.first_open_with_sale_proceeds},
        'ending_trade': {'date': ending.scheduled_trade_date, 'settlement': ending.settlement_date,
                         'first_spendable_open': ending.first_open_with_sale_proceeds,
                         'next_dated_s02': int(ending.dated_s02_issues),
                         'next_conditional_candidates': int(ending.conditional_cfo_and_next_mark),
                         'fresh_primary_marks_in_opening_s02': ending_held_marks,
                         'fresh_primary_marks_in_next_s02': sum(
                             ending_marks['fresh_marks_by_primary_venue_for_next_signal_roster'].values()),
                         'primary_execution_feed_available': access['primary_execution_feed_available'],
                         'confirmed_primary_venue_prints': access['confirmed_primary_venue_prints']},
        'coverage': by_scope,
        'frozen_gates': {'primary_width': freeze['minimum_primary_width'], 'fallback_width': freeze['fallback_width'],
                         'fee_bps_per_side': freeze['execution_fee_bps_per_side'],
                         'minimum_common_months': freeze['minimum_common_completed_months']},
        'published_strict_months': admitted,
        'scheduled_months': freeze['scheduled_signals'],
        'common_account_admitted': freeze['admission'],
        'selected_candidate': freeze['selected_candidate'],
        'hypothesis_status': freeze['hypothesis_status'],
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True, type=Path)
    parser.add_argument('--raw-nyse', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = report_month(args.root, args.raw_nyse)
    if args.check and result != json.loads((HERE / 'month.json').read_text()):
        raise SystemExit('Квитанция месяца не совпала')
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == '__main__':
    main()

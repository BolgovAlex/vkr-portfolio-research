"""Replay the frozen S01 grid with independently supported ISRG sale execution."""

import argparse
from datetime import date
from decimal import Decimal, ROUND_HALF_UP, localcontext
import gzip
from hashlib import sha256
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import m03_retained_isrg as retained
from tools.s09 import m03_s01_monthly_replay as initial
from tools.s09 import m03_s01_monthly_replay_r2 as previous
from tools.s09 import m07_development as metrics
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_s01_isrg_sale'
PROTOCOL = OUT / 'protocol.json'
EXITS = ROOT / 'research/s04_cash_continuity/exits'
VOLUME = EXITS / 'exit_finra_evidence.csv'
EXECUTIONS = EXITS / 'exit_execution.csv'
HALTS = EXITS / 'exit_halt_evidence.csv'
MANIFEST = EXITS / 'manifest.json'
RECEIPTS = ROOT / 'research/s04_close_acceptance/status/volume_luld_run.json'
SETTLEMENT = ROOT / 'research/s04_next/trade_dates.csv'
SIGNAL = '2017-10-31'
SESSION = date(2017, 11, 1)
SECURITY = retained.CUSIP
KEY = SESSION, SECURITY
D = Decimal
GAMMAS = (1, 3, 10)
FEE = D('.001')


def release_evidence():
    manifest = load_json(MANIFEST)
    sources = (VOLUME, EXECUTIONS, HALTS)
    assert all(file_info(path) in manifest['outputs'] for path in sources)
    receipts = {(row['url'], row['sha256']): row for row in load_json(RECEIPTS)['source_receipts']}
    volume = pd.read_csv(VOLUME)
    scoped = volume.loc[volume.date.eq(str(SESSION)) & volume.security_id.eq(SECURITY)]
    assert scoped[['source_symbol', 'source', 'total_volume', 'market']].values.tolist() == [
        ['ISRG', 'finra_nasdaq_trf', 112270, 'Q'], ['ISRG', 'finra_nyse_trf', 7522, 'N'],
    ]
    assert all(receipts[row.url, row.source_sha256]['http_status'] == 200 for row in scoped.itertuples(index=False))
    executions = pd.read_csv(EXECUTIONS)
    old, = executions.loc[executions.date.eq(str(SESSION)) & executions.security_id.eq(SECURITY)].itertuples(index=False)
    assert old.source_symbol == retained.SYMBOL and old.v1_security_id == retained.PROVIDER_ID
    assert old.identity_for_exit and old.positive_regular_session_volume and not old.blocks_close
    assert not old.cash_failure and not old.basis_failure and not old.sell_reference_supported
    assert old.is_first_exit and old.first_exit_session == str(SESSION)
    assert old.quote_status == 'unresolved_price_basis' and pd.isna(old.nominal_close_candidate_usd)
    known_halts = pd.read_csv(HALTS)
    assert not (known_halts.date.eq(str(SESSION)) & known_halts.security_id.eq(SECURITY)).any()
    halt_receipt, = (row for row in receipts.values() if row['name'] == 'luld_20171101_xls')
    assert halt_receipt['http_status'] == 200 and halt_receipt['sha256']
    prices = retained.archived_nasdaq()
    close = D(prices.loc[str(SESSION), 'Close'].removeprefix('$'))
    nominal = (3 * close).quantize(D('.01'), rounding=ROUND_HALF_UP)
    assert nominal == D('376.04')
    settlement = pd.read_csv(SETTLEMENT, dtype=str).set_index('trade_date', verify_integrity=True).loc[str(SESSION)]
    return {
        'security_id': SECURITY, 'ticker': retained.SYMBOL, 'submission_signal': SIGNAL,
        'execution_session': str(SESSION), 'nominal_close_usd': str(nominal),
        'regular_session_volume_witnesses': scoped.to_dict(orient='records'),
        'halt_report': {'url': halt_receipt['url'], 'sha256': halt_receipt['sha256'], 'block_found': False},
        'candidate_settlement': settlement.candidate_settlement_date,
        'candidate_first_open_with_proceeds': settlement.candidate_first_open_with_proceeds,
        'inputs': list(map(file_info, (*sources, MANIFEST, RECEIPTS, SETTLEMENT, retained.ARCHIVE, previous.EVIDENCE))),
    }


def previous_run(gamma):
    archive = previous.OUT / f'gamma_{gamma}.json.gz'
    metadata = previous.OUT / f'gamma_{gamma}_summary.json'
    raw = gzip.decompress(archive.read_bytes())
    summary = load_json(metadata)
    assert sha256(raw).hexdigest() == summary['archive_sha256_uncompressed']
    run = json.loads(raw)
    assert {key: value for key, value in run.items() if key != 'rerun'} == {
        key: value for key, value in summary.items() if key != 'archive_sha256_uncompressed'
    }
    assert run['gamma'] == gamma and run['common_marks'] == 503 and run['completed_common_months'] == 24
    return run['rerun'], [file_info(archive), file_info(metadata)]


def compare_transition(old, new, gamma, arm, evidence):
    day = str(SESSION)
    assert [x for x in old['daily_common'] if x['date'] < day] == [x for x in new['daily_common'] if x['date'] < day]
    assert [x for x in old['orders_common'] if x[0] <= SIGNAL] == [x for x in new['orders_common'] if x[0] <= SIGNAL]
    assert [x for x in old['fills_common'] if x[0] < day] == [x for x in new['fills_common'] if x[0] < day]
    assert {k: v for k, v in old['decisions'].items() if k < SIGNAL} == {
        k: v for k, v in new['decisions'].items() if k < SIGNAL
    }
    for key in old['decisions'][SIGNAL].keys() - {'after_trade'}:
        assert old['decisions'][SIGNAL][key] == new['decisions'][SIGNAL][key], key
    common = {'last_presale_close': SIGNAL, 'orders_and_preexecution_decision_preserved': True}
    if arm != 'markowitz' or gamma == 1:
        assert new == old
        return {**common, 'full_method_matches_verified_archive': True,
                'order_trace_sha256': new['orders_sha256'], 'fill_trace_sha256': new['fills_sha256'],
                'daily_nav_trace_sha256': new['daily_sha256']}

    expected_shares = D({3: 9, 10: 24}[gamma])
    quantity, limit = next((D(quantity), D(limit)) for key, quantity, limit in dict(old['orders_common'])[SIGNAL]
                           if key == SECURITY)
    assert quantity == -expected_shares and limit == D('356.60')
    before_batch = [row for row in old['fills_common'] if row[0] == day]
    after_batch = [row for row in new['fills_common'] if row[0] == day]
    assert before_batch == [row for row in after_batch if row[1] != SECURITY]
    executed, = (row for row in after_batch if row[1] == SECURITY)
    shares, close, commission = map(D, executed[2:])
    assert shares == quantity and close == D(evidence['nominal_close_usd']) and close >= limit
    assert commission == expected_shares * close * FEE
    proceeds = expected_shares * close - commission
    old_marks = {row['date']: row for row in old['daily_common']}
    new_marks = {row['date']: row for row in new['daily_common']}
    release = evidence['candidate_first_open_with_proceeds']
    closes = retained.archived_nasdaq()['Close']
    for stamp in new_marks:
        if day <= stamp <= release:
            prior, current = old_marks[stamp], new_marks[stamp]
            price = closes.loc[stamp]
            nominal = (3 * D(price.removeprefix('$'))).quantize(D('.01'), rounding=ROUND_HALF_UP)
            assert D(current['settled_cash_usd']) - D(prior['settled_cash_usd']) == (proceeds if stamp == release else 0)
            assert D(current['unsettled_sales_usd']) - D(prior['unsettled_sales_usd']) == (proceeds if stamp < release else 0)
            assert D(prior['marked_positions_usd']) - D(current['marked_positions_usd']) == expected_shares * nominal
            assert D(current['nav_usd']) - D(prior['nav_usd']) == proceeds - expected_shares * nominal
    assert SECURITY not in new['decisions'][SIGNAL]['after_trade']['positions']
    before_missing = sum(bool(item['after_trade']['independent_risk'].get('missing_held_history'))
                         for item in old['decisions'].values())
    assert before_missing == 18
    assert all(item['after_trade']['fixed_target_passed'] for item in new['decisions'].values())
    return {**common, 'shares_sold': str(expected_shares), 'limit_usd': str(limit),
            'modeled_fill_usd': str(close), 'fee_usd': str(commission), 'net_proceeds_usd': str(proceeds),
            'settlement_verified_through': release, 'prior_uncertified_achieved_risk_checks': before_missing,
            'new_passed_achieved_risk_checks': len(new['decisions'])}


def run(gamma):
    edition = load_json(PROTOCOL)
    assert (edition['signal'], edition['session'], edition['security_id']) == (SIGNAL, str(SESSION), SECURITY)
    assert edition['previous'] == file_info(previous.PROTOCOL)['path']
    evidence = release_evidence()
    prior, witnesses = previous_run(gamma)
    stable = initial.fee_case.holding.stable_avgo

    def overlay(tape):
        prepared, alias = stable(tape)
        recovered, basis = retained.apply(prepared)
        assert basis == load_json(previous.EVIDENCE)
        marks, events, signals, _, releases, _, halts, trades, _, _ = recovered
        price = D(str(marks.at[(pd.Timestamp(SESSION), SECURITY), retained.early.MARK]))
        assert price == D(evidence['nominal_close_usd'])
        assert KEY not in trades and KEY not in halts and SECURITY not in events.get(SESSION, {})
        assert SECURITY not in set(signals[date.fromisoformat(SIGNAL)].security_id)
        assert str(releases[SESSION]) == evidence['candidate_first_open_with_proceeds']
        return (*recovered[:7], trades | {KEY}, *recovered[8:]), alias

    with patch.object(initial.fee_case.holding, 'stable_avgo', overlay):
        updated = initial.run(gamma)
    assert updated['common_marks'] == 503 and updated['completed_common_months'] == 24
    controls = {}
    for arm, method in updated['rerun']['methods'].items():
        assert D(method['accounting_full_own_trace']['maximum_nav_error_usd']) == 0
        controls[arm] = compare_transition(prior['methods'][arm], method, gamma, arm, evidence)
    return {**updated, 'id': edition['id'], 'sale_release': evidence, 'checks': controls,
            'previous_archive_and_summary': witnesses, 'revision_protocol': file_info(PROTOCOL),
            'revision_code': [file_info(Path(__file__)), file_info(Path(retained.__file__))]}


def compare():
    plan, inference = initial.fee_case.require_protocol()
    original = metrics.read_archive(initial.fee_case.HOLDING_ARCHIVE)
    one, one_files = previous_run(1)
    archive_paths = {gamma: OUT / f'gamma_{gamma}.json.gz' for gamma in (3, 10)}
    one_receipt = OUT / 'gamma_1_unchanged.json'
    proof = load_json(one_receipt)
    assert proof['checks']['markowitz']['full_method_matches_verified_archive']
    assert proof['previous_archive_and_summary'] == one_files
    summaries = {gamma: OUT / f'gamma_{gamma}_summary.json' for gamma in archive_paths}
    replays = {}
    for gamma, path in archive_paths.items():
        raw = gzip.decompress(path.read_bytes())
        assert load_json(summaries[gamma])['archive_sha256_uncompressed'] == sha256(raw).hexdigest()
        replays[gamma] = json.loads(raw)
    assert all(item['id'] == load_json(PROTOCOL)['id'] and item['gamma'] == gamma
               for gamma, item in replays.items())
    base_three, _ = previous_run(3)
    candidate = replays[3]['rerun']['methods']['kelly']
    assert candidate == base_three['methods']['kelly']
    sessions, schedule = metrics.calendar_schedule(initial.fee_case.CALENDAR, plan['last_execution'])
    result = {}
    for gamma in GAMMAS:
        current = one if gamma == 1 else replays[gamma]['rerun']
        with localcontext() as money, patch.object(metrics, 'FEE', FEE):
            money.prec = 60
            row = metrics.compare(
                {'markowitz': current['methods']['markowitz'], 'kelly': candidate}, ('markowitz', 'kelly'),
                sessions, schedule, plan['first_signal'], plan['last_execution'], D(plan['starting_capital_usd']),
                expected_periods=plan['completed_intervals'], years=plan['completed_intervals'] // 12,
                recorded=original['completed_months_schedule'],
            )
        row['monthly_inference'] = metrics.interval_receipt(row['complete_post_execution_periods'], inference)
        row['s01_observed_guardrail_references'] = metrics.guardrail_receipt(
            row, {'guardrail_differences_annual_turnover_pp': 25, 'guardrail_differences_drawdown_pp': 5})
        result[str(gamma)] = row
    return {'id': load_json(PROTOCOL)['id'], 'development_only': True, 'reserved_outcomes_read': False,
            'candidate_or_gamma_selected': False, 'kelly_against_each_markowitz_gamma': result,
            'inputs': [*one_files, *map(file_info, (*archive_paths.values(), *summaries.values(), one_receipt, PROTOCOL,
                                                  initial.fee_case.PROTOCOL, initial.fee_case.HOLDING_ARCHIVE,
                                                  initial.fee_case.M06))],
            'code': list(map(file_info, (Path(__file__), Path(metrics.__file__))))}


def write_or_check_gamma(gamma, check):
    outcome = run(gamma)
    archive = OUT / f'gamma_{gamma}.json.gz'
    metadata = OUT / f'gamma_{gamma}_summary.json'
    payload = (json.dumps(outcome, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    summary = {key: value for key, value in outcome.items() if key != 'rerun'}
    summary['archive_sha256_uncompressed'] = sha256(payload).hexdigest()
    if gamma == 1:
        assert outcome['checks']['markowitz']['full_method_matches_verified_archive']
        one_metadata = OUT / 'gamma_1_unchanged.json'
        content = {'id': outcome['id'], 'previous_archive_and_summary': outcome['previous_archive_and_summary'],
                   'checks': outcome['checks'], 'code': outcome['revision_code']}
        if check:
            assert load_json(one_metadata) == content
        else:
            save_json(one_metadata, content)
    elif check:
        assert gzip.decompress(archive.read_bytes()) == payload and load_json(metadata) == summary
    else:
        archive.write_bytes(gzip.compress(payload, mtime=0))
        save_json(metadata, summary)
    print(gamma, outcome['last_common_mark'], outcome['checks'], flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    phases = parser.add_mutually_exclusive_group()
    phases.add_argument('--gamma', type=int, choices=GAMMAS, help='run and verify one archive')
    phases.add_argument('--comparison-only', action='store_true', help='aggregate existing verified archives')
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    if args.gamma is not None:
        write_or_check_gamma(args.gamma, args.check)
        return
    if not args.comparison_only:
        for gamma in GAMMAS:
            write_or_check_gamma(gamma, args.check)
    result = compare()
    comparison = OUT / 'comparison.json'
    if args.check:
        assert load_json(comparison) == result
    else:
        save_json(comparison, result)
    print({gamma: row['monthly_inference']['annual_relative_effect']
           for gamma, row in result['kelly_against_each_markowitz_gamma'].items()})


if __name__ == '__main__':
    main()

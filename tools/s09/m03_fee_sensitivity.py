"""Rerun the accepted M03 monthly pair at the S01 10-bp commission."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, localcontext
import gzip
import json
from pathlib import Path
from unittest.mock import patch

from tools.s09 import m03_long_common as common
from tools.s09 import m03_long_holding_edition as holding
from tools.s09 import m07_development as metrics
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_fee_sensitivity'
PROTOCOL = OUT / 'protocol.json'
HOLDING_ARCHIVE = common.OUT / 'holding_edition.json.gz'
M06 = ROOT / 'research/completion/m06_freeze/protocol.json'
CALENDAR = ROOT / 'data/long_history/market/sessions.csv'
D = Decimal
ARMS = ('markowitz', 'kelly')


def require_protocol():
    plan = load_json(PROTOCOL)
    assert plan['id'] == 'M03-M07-development-fee-10bps-r1'
    assert (plan['control'], plan['comparison']) == ARMS
    assert (plan['reference_bps_per_side'], plan['rerun_bps_per_side']) == (3, 10)
    for entry in plan['inputs']:
        source = (ROOT / entry['path']).resolve()
        assert source.is_relative_to(ROOT) and file_info(source) == entry
    freeze = load_json(M06)
    assert freeze['reserved']['admission'] is False and freeze['reserved']['execution_fee_bps_per_side'] == 10
    assert freeze['fallback']['execution']['commissions_bps_per_side'] == 3
    return plan, freeze['fallback']['monthly_inference']


def run_pair(plan):
    fee_bps = plan['rerun_bps_per_side']
    gate = common.gate
    reference = load_json(gate.replay.PROTOCOL)
    allocation = ROOT / reference['path_protocol']
    model = None

    def trial_json(path):
        original = load_json(path)
        if path == common.PROTOCOL:
            assert D(original['fee_bps_per_side']) == plan['reference_bps_per_side']
            return {**original, 'fee_bps_per_side': str(fee_bps)}
        if path == allocation:
            assert original['fee_bps_per_trade_side'] == plan['reference_bps_per_side']
            return {**original, 'fee_bps_per_trade_side': fee_bps}
        return original

    def overlay(tape):
        nonlocal model
        corrected, model, evidence = holding.prior.prepare(tape)
        corrected, retained = holding.met.apply(corrected, holding.prior.add_marks)
        corrected, alias = holding.stable_avgo(corrected)
        return corrected, {**evidence, 'retained_metlife_after_roster_exit': retained, 'avgo_identity': alias}

    def evaluate(tape, settings, make_design, validation_seed, grid, config, profile, end):
        assert model is not None
        assert D(settings['commission_bps_per_side']) == config['fee_bps_per_trade_side'] == fee_bps
        assert profile == config['profiles']['moderate']
        assert end.isoformat() == plan['last_execution'] and settings['first_session'] == plan['first_signal']
        runs = {}
        with model.adapt():
            for method in ARMS:
                selected, account = gate.through(tape, settings, end)
                result = gate.ledger_case(method, selected, account, make_design, validation_seed, grid, config, profile)
                trace, independent, daily, _ = result
                assert D(independent['maximum_nav_error_usd']) == 0
                for _, _, quantity, price, fee in trace[2]:
                    assert fee == abs(quantity) * price * D(fee_bps) / 10_000
                assert [row['date'] for row in daily] == list(tape[3])[:len(daily)]
                runs[method] = result
                summary = trace[0]
                stop = summary['unknown']
                print(method, summary['last_completed_session'], stop and (stop['key'], stop['reason']), flush=True)
        dates = sorted(set.intersection(*(set(row['date'] for row in run[2]) for run in runs.values())))
        assert dates and dates == list(tape[3])[:len(dates)]
        return runs, dates, []

    with patch.object(common, 'load_json', trial_json), patch.object(common.development, 'evaluate', evaluate):
        result = common.run(overlay, precision=50)
    return json.loads(json.dumps(result, allow_nan=False))


def selection_check(result, baseline):
    assert result['coverage'] == baseline['coverage']
    assert result['first_common_mark'] == baseline['first_common_mark']
    assert result['evidence_edition'] == baseline['evidence_edition']
    matches = {}
    for arm, method in result['methods'].items():
        old = baseline['methods'][arm]['decisions']
        for day, audit in method['decisions'].items():
            assert audit['selection_draws_sha256'] == old[day]['selection_draws_sha256'], (arm, day)
        matches[arm] = len(method['decisions'])
    return matches


def full_comparison(data, baseline, plan, inference):
    end = plan['last_execution']
    start = plan['first_signal']
    sessions, schedule = metrics.calendar_schedule(CALENDAR, end)
    initial = D(plan['starting_capital_usd'])
    years = plan['completed_intervals'] // 12

    def receipt(archive, fee_bps):
        with patch.object(metrics, 'FEE', D(fee_bps) / 10_000):
            comparison = metrics.compare(archive['methods'], ARMS, sessions, schedule, start, end,
                                         initial, expected_periods=plan['completed_intervals'], years=years,
                                         recorded=baseline['completed_months_schedule'])
        assert comparison['first_scheduled_execution'] == plan['first_execution']
        comparison['monthly_inference'] = metrics.interval_receipt(comparison['complete_post_execution_periods'], inference)
        comparison['s01_observed_guardrail_references'] = metrics.guardrail_receipt(comparison, {
            'guardrail_differences_annual_turnover_pp': 25, 'guardrail_differences_drawdown_pp': 5,
        })
        return comparison

    with localcontext() as money:
        money.prec = 60
        original = receipt(baseline, plan['reference_bps_per_side'])
        changed = receipt(data, plan['rerun_bps_per_side'])
        net_delta = {arm: str(D(changed['execution'][arm]['terminal_nav_usd']) - D(original['execution'][arm]['terminal_nav_usd']))
                     for arm in ARMS}
    return {'reference_3bps': original, 'rerun_10bps': changed, 'change_in_terminal_nav_usd': net_delta}


def run():
    plan, inference = require_protocol()
    baseline = metrics.read_archive(HOLDING_ARCHIVE)
    assert baseline['completed_common_months'] == plan['completed_intervals'] and baseline['common_marks'] == plan['common_closes']
    result = run_pair(plan)
    seed_matches = selection_check(result, baseline)
    result['avgo_dated_legal_trace'] = holding.avgo_legal_trace(result)
    complete = (result['completed_common_months'] == plan['completed_intervals']
                and result['common_marks'] == plan['common_closes']
                and result['last_common_mark'] == plan['last_execution']
                and all(report['stop'] is None for report in result['methods'].values()))
    return {
        'id': plan['id'], 'study_classification': 'separate_conditional_development_sensitivity',
        'reserved_outcomes_read': False, 'candidate_selected': False,
        'optimizer_fee_bps_per_side': plan['rerun_bps_per_side'], 'execution_fee_bps_per_side': plan['rerun_bps_per_side'],
        'holding_overlay_evidence_matches_3bps': True, 'matching_selection_draw_receipts': seed_matches,
        'complete_common_window': complete,
        'comparison': full_comparison(result, baseline, plan, inference) if complete else None,
        'rerun': result, 'protocol': file_info(PROTOCOL), 'code': file_info(Path(__file__)),
    }


def store(result, check):
    archive, compact = OUT / 'result.json.gz', OUT / 'summary.json'
    payload = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    rerun = result['rerun']
    omitted = {'daily_common', 'orders_common', 'fills_common', 'decisions'}
    summary = {**result, 'rerun': {**rerun, 'methods': {
        arm: {key: value for key, value in row.items() if key not in omitted}
        for arm, row in rerun['methods'].items()},
    }}
    if check:
        assert gzip.decompress(archive.read_bytes()) == payload and load_json(compact) == summary
    else:
        archive.write_bytes(gzip.compress(payload, mtime=0))
        save_json(compact, summary)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    store(result, args.check)
    print(result['complete_common_window'], result['rerun']['last_common_mark'], result['rerun']['completed_common_months'])


if __name__ == '__main__':
    main()

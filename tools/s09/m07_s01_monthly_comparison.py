"""Aggregate S01 live-target development paths on the unchanged M07 clock."""

from argparse import ArgumentParser
from decimal import Decimal, localcontext
from pathlib import Path
from unittest.mock import patch

from tools.s09 import m03_fee_sensitivity as fee
from tools.s09 import m07_development as metrics
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m03_s01_monthly_replay_r2'
S01 = OUT / 'protocol.json'


def run():
    plan, inference = fee.require_protocol()
    archive = fee.metrics.read_archive(fee.HOLDING_ARCHIVE)
    sources = {key: OUT / f'gamma_{key}.json.gz' for key in (1, 3, 10)}
    runs = {gamma: fee.metrics.read_archive(path) for gamma, path in sources.items()}
    end, start = plan['last_execution'], plan['first_signal']
    sessions, schedule = metrics.calendar_schedule(fee.CALENDAR, end)
    capital = Decimal(plan['starting_capital_usd'])
    pair = ('markowitz', 'kelly')
    outcomes = {}
    for gamma, run in runs.items():
        assert run['id'] == load_json(S01)['id'] and run['gamma'] == gamma
        assert run['execution_fee_bps'] == 10 and not run['reserved_outcomes_read']
        control = run['rerun']['methods']['markowitz']
        candidate = runs[3]['rerun']['methods']['kelly']
        if (control['stop'] is not None or candidate['stop'] is not None
                or control['last_mark'] != end or candidate['last_mark'] != end
                or run['common_marks'] != plan['common_closes']
                or runs[3]['common_marks'] != plan['common_closes']):
            outcomes[str(gamma)] = {'status': 'incomplete', 'control_stop': control['stop'],
                                    'candidate_stop': candidate['stop']}
            continue
        with localcontext() as money, patch.object(metrics, 'FEE', Decimal('0.001')):
            money.prec = 60
            summary = metrics.compare(
                dict(zip(pair, (control, candidate), strict=True)),
                pair, sessions, schedule, start, end, capital, expected_periods=plan['completed_intervals'],
                years=plan['completed_intervals'] // 12, recorded=archive['completed_months_schedule'],
            )
        summary['monthly_inference'] = metrics.interval_receipt(summary['complete_post_execution_periods'], inference)
        summary['s01_observed_guardrail_references'] = metrics.guardrail_receipt(summary, {
            'guardrail_differences_annual_turnover_pp': 25, 'guardrail_differences_drawdown_pp': 5,
        })
        outcomes[str(gamma)] = {'status': 'complete_conditional_development', **summary}
    return {
        'development_only': True, 'candidate_or_gamma_selected': False, 'reserved_outcomes_read': False,
        'scope': 'S01 monthly target on the frozen common fallback. Pointwise descriptive intervals from the same inspected history.',
        'kelly_against_each_markowitz_gamma': outcomes,
        'inputs': [file_info(path) for path in (*sources.values(), S01, fee.PROTOCOL, fee.HOLDING_ARCHIVE, fee.M06)],
        'code': list(map(file_info, (Path(__file__), Path(metrics.__file__)))),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    path = OUT / 'comparison.json'
    result = run()
    if args.check:
        assert load_json(path) == result
    else:
        save_json(path, result)
    print({gamma: row['status'] for gamma, row in result['kelly_against_each_markowitz_gamma'].items()})


if __name__ == '__main__':
    main()

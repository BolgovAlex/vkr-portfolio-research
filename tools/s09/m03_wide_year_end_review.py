"""Summarize locked rights and the published Pfizer ratio sensitivity."""

from argparse import ArgumentParser
from datetime import date, datetime
from decimal import Decimal
import gzip
import json
from pathlib import Path

from tools.s09 import fortive_vontier_replay as issuer
from tools.s09 import m03_wide_year_end as year_end
from tools.stage_close.s03 import file_info, load_json


OUT = year_end.OUT.with_name('year_end_findings.json')
D = Decimal
OCC = 'https://infomemo.theocc.com/infomemos?number=47861'


def run():
    result = json.loads(gzip.decompress(year_end.OUT.read_bytes()))
    assert result['prior_2020_prefix_exact']
    source = load_json(issuer.RESULT)['pfizer_event']
    approximate = D(str(source['published_approximate_ratio']))
    final = D(str(source['later_exact_ratio']))
    assert (approximate, final) == (D('0.124079'), D('0.1240788849')) and OCC in source['sources']

    end = date(2020, 12, 31)
    quotes = load_json(issuer.PFE_PRICE_INPUTS[-1])['data']['tradesTable']['rows']
    closes = {}
    for row in quotes:
        if row['close']:
            day = datetime.strptime(row['date'], '%m/%d/%Y').date()
            if issuer.PFIZER_EX_DATE <= day <= end:
                closes[str(day)] = D(row['close'].strip('$').replace(',', ''))
    max_close = max(closes.values())
    max_bound_per_pfe_share = (approximate - final) * max_close
    scenarios = {}
    for label, scenario in result['pvh_cases'].items():
        methods = {}
        for method, item in scenario['methods'].items():
            daily = item['daily_common']
            first_right = next((row for row in daily if issuer.VTRS in row.get('locked_economic_units', {})), None)
            affected = D(first_right['locked_economic_units'][issuer.VTRS]) / approximate if first_right else D(0)
            assert affected == affected.to_integral_value()
            fixed_entitlement = affected * approximate
            assert all(D(row['locked_economic_units'][issuer.VTRS]) == fixed_entitlement
                       for row in daily if issuer.VTRS in row.get('locked_economic_units', {}))
            year_end_rights = daily[-1].get('locked_economic_units', {})
            assert not ({issuer.VTRS, year_end.ROL_CASH_RIGHT} & {fill[1] for fill in item['fills_common']})
            late_decisions = {
                day: {
                    'status': decision['status'],
                    'settled_cash_usd': decision['settled_cash_on_signal_usd'],
                    'missing_held_history_after_trade':
                        decision.get('after_trade', {}).get('independent_risk', {}).get('missing_held_history', []),
                    'orders': next((len(orders) for stamp, orders in item['orders_common'] if stamp == day), 0),
                }
                for day, decision in item['decisions'].items() if day >= str(issuer.PFIZER_EX_DATE)
            }
            methods[method] = {
                'common_marks': item['common_marks'], 'last_mark': item['last_mark'],
                'fills_on_common_dates': item['fills_on_common_dates'],
                'maximum_nav_reconciliation_error_usd': item['accounting_full_own_trace']['maximum_nav_error_usd'],
                'pfe_shares_entitled': int(affected),
                'initial_vtrs_units': str(fixed_entitlement),
                'initial_vtrs_mark_usd': str(fixed_entitlement * closes[str(issuer.PFIZER_EX_DATE)]),
                'max_right_valuation_change_usd': str(affected * max_bound_per_pfe_share),
                'terminal_locked_units': year_end_rights,
                'terminal_locked_mark_usd': daily[-1].get('locked_economic_value_usd', '0'),
                'late_decisions': late_decisions,
            }
        scenarios[label] = {'common_marks': scenario['common_marks'], 'last_common_session': scenario['last_common_session'],
                            'quarterly_ablation_common_marks': scenario['ablation_marks'], 'methods': methods}
    return {
        'exact_prior_prefix': True,
        'approximate_ratio_used': str(approximate), 'issuer_source_published_2020_11_16': issuer.PFE_NOTICE,
        'later_exact_ratio': str(final), 'clearing_source_published_2020_11_19': OCC,
        'max_vtrs_close_usd': str(max_close), 'max_usd_error_per_original_pfe_share': str(max_bound_per_pfe_share),
        'ratio_scope': 'Bound on the change in the end-of-day rights valuation with the exposure held fixed.',
        'cash_in_lieu': 'Unobserved settlement amounts and dates leave the rights blocked and marked.',
        'scenarios': scenarios,
        'inputs': [file_info(path) for path in (year_end.OUT, issuer.RESULT, issuer.PFE_PRICE_INPUTS[-1])],
        'code': file_info(Path(__file__)),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(run(), indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert OUT.read_text(encoding='utf-8') == payload
        print('PASS: M03 year-end rights and ratio sensitivity')
    else:
        OUT.write_text(payload, encoding='utf-8')


if __name__ == '__main__':
    main()

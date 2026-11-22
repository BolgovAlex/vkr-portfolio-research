"""Extract the pre-2020 official SHY NAV return series including 2008."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal, localcontext
from math import prod
from pathlib import Path

import pandas as pd

from tools.s07 import defensive_funds as source
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/goal_based_portfolio/regime_var'
END = date(2019, 12, 31)


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('workbook_path', type=Path)
    args = parser.parse_args()
    raw = args.workbook_path.read_bytes()
    xml_parser = source.etree.XMLParser(recover=True, no_network=True, resolve_entities=False)
    workbook = source.etree.fromstring(raw, xml_parser)
    assert set(item.type_name for item in xml_parser.error_log) <= {
        'ERR_ENTITYREF_SEMICOL_MISSING', 'ERR_NAME_REQUIRED'}
    prices = source.dated_rows(workbook, 'Historical', source.HISTORY, 0)
    payouts = source.dated_rows(workbook, 'Distributions', source.DISTRIBUTIONS, 1)
    performance = source.dated_rows(workbook, 'Performance', source.PERFORMANCE, 0, metadata_rows=2)
    calendar = pd.read_csv(source.CALENDAR, usecols=['date'], dtype=str)
    sessions = [date.fromisoformat(day) for day in calendar.date
                if str(source.INCEPTION) <= day <= str(END)]
    assert set(sessions) == {day for day in prices if day <= END}
    rows = [{'date': str(sessions[0]), 'nav_total_return_index': 100.0}]
    month_steps = {}
    with localcontext() as context:
        context.prec = 40
        level = Decimal(100)
        for yesterday, day in zip(sessions, sessions[1:]):
            raw_payout = prices[day][2]
            payout = Decimal(0) if raw_payout == '--' else Decimal(raw_payout)
            paid = Decimal(payouts[day][3]) if day in payouts else Decimal(0)
            assert paid == payout and Decimal(prices[day][1]) > 0
            multiplier = (Decimal(prices[day][1]) + payout) / Decimal(prices[yesterday][1])
            assert abs(multiplier - 1) <= Decimal('.05')
            level *= multiplier
            rows.append({'date': str(day), 'nav_total_return_index': float(level)})
            month_steps.setdefault(str(day)[:7], []).append(multiplier)
    errors = [abs((prod(month_steps[str(day)[:7]]) - 1) * 100 - Decimal(values[1]))
              for day, values in performance.items() if date(2002, 8, 1) <= day <= END]
    assert max(errors) <= Decimal('.02')
    computed = pd.DataFrame(rows).set_index('date')
    published = pd.read_csv(source.OUTPUT / 'defensive_funds.csv', dtype={'date': str})
    known = published.loc[published.ticker.eq('SHY') & published.date.le(str(END))].set_index('date')
    common = computed.join(known[['nav_total_return_index']], how='inner', rsuffix='_published')
    ratio = common.nav_total_return_index / common.nav_total_return_index_published
    assert len(common) > 2500 and (ratio / ratio.iloc[0] - 1).abs().max() < 1e-9
    path = OUT / 'shy_nav_pre2020.csv'
    computed.to_csv(path, float_format='%.12f', lineterminator='\n')
    manifest_path = source.OUTPUT / 'defensive_funds_manifest.json'
    save_json(OUT / 'shy_nav_receipt.json', {
        'workbook_sha256': source.sha256(raw),
        'authoritative_download': load_json(manifest_path)['funds']['SHY']['download_url'],
        'dates': [str(sessions[0]), str(sessions[-1])], 'sessions': len(sessions),
        'full_months_compared': len(errors), 'max_month_error_pp': float(max(errors)),
        'common_dates_with_previous_release': len(common),
        'inputs': [file_info(source.CALENDAR), file_info(manifest_path),
                   file_info(source.OUTPUT / 'defensive_funds.csv')], 'output': file_info(path),
    })


if __name__ == '__main__':
    main()

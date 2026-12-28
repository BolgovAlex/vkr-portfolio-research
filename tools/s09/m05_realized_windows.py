"""Measure realized terminal loss on the accepted broad M03 policy trajectories."""

from argparse import ArgumentParser
from decimal import Decimal as D, localcontext
import gzip
import json
from pathlib import Path

from tools.s09 import m03_long_common as long
from tools.s09 import m03_wide_development as technical
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / 'research/completion/m05_feedback_pilot/realized_windows.json'
LONG = long.OUT / 'holding_edition.json.gz'
YEAR = technical.OUT / 'year_end.json.gz'
SETTINGS = ROOT / 'research/studies/path_allocation/protocol.json'
ANCHORS = ('2017-03-31', '2018-03-29', '2019-12-31')
PVH = '2020-03-03'


def load(path):
    return json.loads(gzip.decompress(path.read_bytes()))


def window(name, records, start, horizon, profiles):
    full = records['daily_common']
    matching = [i for i, row in enumerate(full) if row['date'] == start]
    first, = matching
    days = full[first:first + horizon + 1]
    assert len(days) == horizon + 1, (name, start, len(days))
    opening, ending = days[0]['date'], days[-1]['date']
    nav = [D(row['nav_usd']) for row in days]
    peak = nav[0]
    drawdown = D(0)
    for value in nav:
        peak = max(peak, value)
        drawdown = max(drawdown, 1 - value / peak)
    assert records['stop'] is None and all(value > 0 for value in nav)
    fills = [row for row in records['fills_common'] if opening < row[0] <= ending]
    terminal = 1 - nav[-1] / nav[0]
    assert all(D(row['settled_cash_usd']) >= 0 for row in days)
    return {
        'policy': name, 'origin_close': opening, 'terminal_close': ending,
        'marked_sessions_after_origin': horizon, 'origin_nav_usd': str(nav[0]),
        'terminal_nav_usd': str(nav[-1]), 'relative_terminal_loss': str(terminal),
        'relative_maximum_loss_from_origin_at_closes': str(max(1 - value / nav[0] for value in nav)),
        'maximum_drawdown_from_running_peak': str(drawdown),
        'realized_loss_exceeds_reference_profile_limit': {
            name: terminal > D(str(profile['annual_loss_limit'])) for name, profile in profiles.items()},
        'fills': len(fills), 'fees_usd': str(sum(D(row[4]) for row in fills)),
        'gross_traded_notional_usd': str(sum(abs(D(row[2])) * D(row[3]) for row in fills)),
    }


def run():
    history = load(LONG)
    full_year = load(YEAR)['pvh_cases'][PVH]
    settings = load_json(SETTINGS)
    n = settings['sessions_per_year']
    profiles = settings['profiles']
    with localcontext() as money:
        money.prec = 50
        outcomes = {}
        for start in ANCHORS:
            original = history if start <= history['last_common_mark'] else full_year
            cohort = [window(name, method, start, n, profiles)
                      for name, method in original['methods'].items()]
            assert len({row['terminal_close'] for row in cohort}) == 1
            outcomes[start] = cohort
    return {'kind': 'realized broad regime controls', 'policy_reference': 'accepted M03 same risk gate with feedback',
            'scope': 'Observed development valuations on inherited live states. The first two windows may overlap. The reference profile limits are comparisons of individual realized losses, not estimates of their probability or of policy VaR.',
            'probability_claim': False, 'selected_only_from_development': True, 'pvh_scenario': PVH,
            'overlapping_long_windows': outcomes[ANCHORS[0]][0]['terminal_close'] > ANCHORS[1],
            'windows': outcomes, 'inputs': [file_info(path) for path in (LONG, YEAR, SETTINGS)],
            'code': file_info(Path(__file__))}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    if args.check:
        assert load_json(OUT) == result
    else:
        save_json(OUT, result)
    for origin, cohort in result['windows'].items():
        print(origin, cohort[0]['terminal_close'], len(cohort))


if __name__ == '__main__':
    main()

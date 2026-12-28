"""Repeat frozen S05 methods under the two documented source exclusions."""

import argparse

import pandas as pd

from tools.s05_final.run import FREEZE, PROTOCOL, ROOT, evaluate, load, predict_year, prepare
from tools.model_v1.common import dump, read, sha, utc_now


REPORT = ROOT / 'research/stages/s05/final'
PROBE = REPORT / 'source_quarantine.json'
PREFIT = REPORT / 'source_quarantine_prefit.json'
OUT = ROOT / 'runs/s05_final/source_quarantine'
ADJUDICATIONS = ROOT / 'research/stages/s02/final'
IDENTITY = ADJUDICATIONS / 'identity_adjudications.csv'
ACTIONS = ADJUDICATIONS / 'corporate_action_adjudications.csv'


def input_receipt():
    files = (PROBE, PROTOCOL, FREEZE, IDENTITY, ACTIONS, ROOT / 'tools/s05_final/run.py')
    return {path.relative_to(ROOT).as_posix(): sha(path) for path in (*files, ROOT / 'tools/s05_final/source_quarantine.py')}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('freeze', 'run'))
    parser.add_argument('--replay', action='store_true', help='Write a repeat outside the frozen output')
    args = parser.parse_args()
    files = input_receipt()
    if args.action == 'freeze':
        if PREFIT.exists() or OUT.exists():
            raise FileExistsError('The sensitivity is already frozen or run')
        dump(PREFIT, {'files': files, 'frozen_at_utc': utc_now(), 'previous_primary_run': 'run01', 'new_fits': 0})
        return
    assert read(PREFIT)['files'] == files
    config, context, calendar, schedule = load()
    assert read(FREEZE)['input_hashes'] == context.hashes
    cutoff = read(PROBE)['last_label_date']
    assert cutoff == config['calendar']['last_label_session']
    panel = context.panel
    old_issue = pd.read_csv(IDENTITY, dtype=str).iloc[0]
    transition = pd.read_csv(ACTIONS, dtype=str).iloc[0]
    assert old_issue.reused_symbol == 'PLD' and transition.ticker == 'VTR'
    pld = panel.source_symbol.eq(old_issue.reused_symbol) & panel.signal_date.lt('2011-07-31')
    vtr = panel.source_symbol.eq(transition.ticker)
    assert pld.any() and vtr.any() and cutoff >= panel.signal_date.max()
    removed = {'pld': int(pld.sum()), 'vtr': int(vtr.sum())}
    context.panel = panel.loc[~(pld | vtr)].copy()
    panel = prepare(context, calendar, cutoff)
    out = ROOT / '.research_work/s05_source_quarantine_replay' if args.replay else OUT
    out.mkdir(parents=True)
    attempts = []
    forecasts = [predict_year(panel, year, fit_time, config, out, attempts) for year, fit_time in schedule]
    predictions = pd.concat(forecasts, ignore_index=True)
    assert len(attempts) == 32
    decision = evaluate(predictions, config, out)
    result = {'scope': 'retrospective_source_sensitivity_only', 'removed_v1_signal_rows': removed,
              'forecast_rows': len(predictions), 'observed_rows': int(predictions.label_observed.sum()),
              'forecast_months': int(predictions.signal_date.nunique()), 'fit_count': len(attempts),
              'decision': decision, 'reserved_outcomes_read': False, 'data_input_hashes': context.hashes,
              'freeze_sha256': sha(PREFIT), 'result_hashes': {path.name: sha(path) for path in sorted(out.iterdir())}}
    dump(out / 'run.json', result)
    print(result['decision'])


if __name__ == '__main__':
    main()

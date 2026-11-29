"""Check daily valuation coverage without changing any execution inputs."""

from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path

import pandas as pd

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare as compare_cash
from research.algorithm_growth.round6.ftv_2020 import run as fortive
from research.algorithm_growth.round6.issuer_cash_terms import run as issuer
from research.algorithm_growth.round6.valuation_only import wiki_source
from tools.data_foundation.s04_close_replay import SESSIONS
from tools.stage_close.s03 import ROOT


HERE = Path(__file__).resolve().parent
M03 = ROOT / 'research/completion/m03_quote_bridge/valuation_marks.csv'
COURT = HERE / 'hsic_court_close.csv'
LAYER = 'continuity_and_cash'
DAILY_MARKS = ('new_roster_missing_daily_mark', 'possible_hold_missing_mark',
               'possible_off_roster_missing_mark')
GATES = ('entry_support_complete', 'optimistic_own_roster_support_complete',
         'conservative_inventory_support_complete')


def compare_marks(before, after, *sources):
    assert set(sources) <= after['source_sha256'].keys()
    assert {key: value for key, value in after['source_sha256'].items() if key not in sources} == before['source_sha256']
    for key in ('origin_windows', 'roster_inputs', 'session_overlap', 'maximum_disjoint_return_windows',
                'continuity_counts_full_release', 'cash_counts_full_release'):
        assert before[key] == after[key]
    affected = []
    for old, new in zip(before['windows'], after['windows'], strict=True):
        assert (old['origin'], old['terminal']) == (new['origin'], new['terminal'])
        assert old['layers']['s04'] == new['layers']['s04']
        prior, current = (row['layers'][LAYER]['counts'] for row in (old, new))
        assert all(current[key] == value for key, value in prior.items() if key not in DAILY_MARKS)
        delta = {key: prior[key] - current[key] for key in DAILY_MARKS}
        assert min(delta.values()) >= 0
        if any(delta.values()):
            affected.append({'origin': old['origin'], 'fewer_missing_marks': delta})

    old_summary, new_summary = (row['counts_by_layers'][LAYER] for row in (before, after))
    old_missing, new_missing = (summary['unique_missing_keys'] for summary in (old_summary, new_summary))
    assert all(new_missing[key] == value for key, value in old_missing.items() if key not in DAILY_MARKS)
    assert old_summary['entry_support_complete'] == new_summary['entry_support_complete']
    return {
        'unique_missing_marks': {key: {'before': old_missing[key], 'after': new_missing[key]} for key in DAILY_MARKS},
        'window_gates': {key: {'before': old_summary[key], 'after': new_summary[key]} for key in GATES},
        'affected_origins': affected,
    }


def validate_court_table():
    marks = pd.read_csv(COURT, parse_dates=['date'])
    assert marks.security_id.eq('CUSIP.806407102').all() and marks.ticker.eq('HSIC').all()
    calendar = pd.read_csv(SESSIONS, usecols=['session_date'], parse_dates=['session_date'])
    days = calendar.session_date
    assert marks.date.tolist() == days.loc[days.between('2018-02-13', '2018-05-11')].tolist()
    assert marks.loc[marks.date.eq('2018-02-15'), 'nominal_close_usd'].item() == 68.38
    return len(marks)


def validate_wiki_excerpts():
    early = pd.read_csv(wiki_source.EARLY, parse_dates=['date'])
    overlaps = pd.read_csv(wiki_source.WITNESSES, parse_dates=['date'])
    court = pd.read_csv(COURT, parse_dates=['date'])
    assert early.security_id.eq('CUSIP.806407102').all() and early.ticker.eq('HSIC').all()
    sessions = pd.read_csv(SESSIONS, usecols=['session_date'], parse_dates=['session_date']).session_date
    window = sessions.loc[sessions.between('2017-09-15', '2018-02-12')]
    assert early.date.tolist() == window.loc[window.ne('2017-11-08')].tolist()
    assert overlaps.date.tolist() == court.date.loc[court.date.le('2018-03-27')].tolist()
    matched = overlaps.merge(court[['date', 'nominal_close_usd']], on='date', validate='one_to_one')
    assert matched.wiki_unadjusted_close_usd.eq(matched.nominal_close_usd).all()
    return len(early), len(matched)


def audit():
    court_rows = validate_court_table()
    wiki_rows, wiki_witnesses = validate_wiki_excerpts()
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    base = json.loads(fortive.BEFORE.read_text())
    cash_result = issuer.HERE / 'result.json'
    cash_reference = json.loads(cash_result.read_text())
    cash_sources = (fortive.TERMS, issuer.TERMS)
    cash_names = tuple(path.relative_to(ROOT).as_posix() for path in cash_sources)
    before = coverage.run(ROOT, protocol, additional_terms=cash_sources)
    checked = compare_cash(base, before, cash_names, cash_reference['scheduled_payments_restored'])
    assert checked['window_gates'] == cash_reference['window_gates']
    assert all(checked['unique_unresolved_rights'][key]['after'] == value['after']
               for key, value in cash_reference['unique_unresolved_rights'].items())
    bridge = coverage.run(ROOT, protocol, additional_terms=cash_sources, valuation_paths=(M03,))
    court = coverage.run(ROOT, protocol, additional_terms=cash_sources, valuation_paths=(M03, COURT))
    sources = (M03, COURT, wiki_source.EARLY)
    combined = coverage.run(ROOT, protocol, additional_terms=cash_sources, valuation_paths=sources)
    bridge_name, court_name, wiki_name = names = tuple(path.relative_to(ROOT).as_posix() for path in sources)
    return {
        'baseline_cash_result_sha256': sha256(cash_result.read_bytes()).hexdigest(),
        'windows': len(before['windows']),
        'court_table_rows': court_rows,
        'wiki_early_rows': wiki_rows,
        'wiki_court_overlap': wiki_witnesses,
        'wiki_witnesses_sha256': sha256(wiki_source.WITNESSES.read_bytes()).hexdigest(),
        'sources_sha256': {path: combined['source_sha256'][path] for path in names},
        'm03_release': compare_marks(before, bridge, bridge_name),
        'court_table': compare_marks(bridge, court, court_name),
        'wiki_early': compare_marks(court, combined, wiki_name),
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(audit(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()

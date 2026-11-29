"""Check the ordinary 2-for-1 HSIC split in the historical holdings audit."""

from argparse import ArgumentParser
from datetime import date
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage.cash_effect import RIGHTS, compare
from research.algorithm_growth.round6.intuitive_splits.run import arithmetic_witnesses
from research.algorithm_growth.round6.ishares_residual_marks import run as previous
from research.algorithm_growth.round6.nvent_year.run import rows


HERE = Path(__file__).resolve().parent
ROOT, COVERAGE = previous.apa.ROOT, previous.apa.COVERAGE
HPE = HERE.parent / 'hpe_april_marks'
TERMS, RESULT = HERE / 'split_terms.csv', HERE / 'result.json'
MARKS = HERE.parent / 'valuation_only/hsic_wiki_close.csv'
KEY = ('2017-09-15', 'CUSIP.806407102')


def coverage_inputs():
    protocol, settings = previous.apa.disputed.coverage_inputs(include_receipts=True)
    settings['valuation_paths'] += (previous.apa.MARKS, previous.hsic.MARKS, previous.prior.MARKS,
                                    previous.MARKS, HPE / 'valuation_marks.csv')
    settings['identity_path'] += (previous.apa.MOVES,)
    settings.update(include_missing_hold_marks=True, include_missing_trade_states=True, include_all_gap_keys=True)
    return protocol, settings


def run():
    term, = rows(TERMS)
    ex_date, record_date, distribution_date = (date.fromisoformat(term[name])
                                               for name in ('date', 'record_date', 'distribution_date'))
    if not record_date < distribution_date < ex_date or (term['date'], term['security_id']) != KEY:
        raise ValueError('Unexpected HSIC corporate action dates or issue')
    witness, = arithmetic_witnesses(TERMS, archive_path=MARKS)
    if witness['shares_before'] != '1' or witness['shares_after'] != '2':
        raise ValueError('Unexpected change in share count')

    protocol, settings = coverage_inputs()
    before = COVERAGE.run(ROOT, protocol, **settings)
    after = COVERAGE.run(ROOT, protocol, **{**settings, 'split_terms': (*settings['split_terms'], TERMS)})
    changes = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), 0)
    assert changes['unique_unresolved_rights']['possible_hold_unresolved_right'] == {'before': 33, 'after': 32}
    assert before['identity_transfers'] == after['identity_transfers']
    assert before['missing_hold_marks'] == after['missing_hold_marks'] == []
    assert before['missing_off_roster_trade_states'] == after['missing_off_roster_trade_states']
    assert len(after['missing_off_roster_trade_states']) == 668

    old, new = (snapshot['all_gap_keys']['continuity_and_cash'] for snapshot in (before, after))
    removed = {}
    for name in old.keys() | new.keys():
        first, second = (set(map(tuple, item.get(name, ()))) for item in (old, new))
        assert second == (first - {KEY} if name in RIGHTS else first), name
        if first != second:
            removed[name] = sorted(first - second)
    assert 'possible_hold_unresolved_right' in removed
    sources = (TERMS, MARKS, HPE / 'result.json')
    return {
        'source_sha256': {path.relative_to(ROOT).as_posix(): COVERAGE.digest(path) for path in sources},
        'event': term,
        'share_and_valuation_witness': witness,
        'removed_rights_keys': dict(sorted(removed.items())),
        'unchanged_off_roster_trade_state_gaps': len(after['missing_off_roster_trade_states']),
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    document = json.dumps(run(), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == document
    print(document, end='')


if __name__ == '__main__':
    main()

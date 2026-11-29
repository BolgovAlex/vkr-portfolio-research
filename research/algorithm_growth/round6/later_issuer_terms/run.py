"""Check ordinary DuPont and Lennar dividends in the S09 development account inputs."""

from argparse import ArgumentParser
import json
from pathlib import Path

from research.algorithm_growth.round6.coverage import run as coverage
from research.algorithm_growth.round6.coverage.cash_effect import compare
from research.algorithm_growth.round6.issuer_cash_terms_followup import run as followup
from research.algorithm_growth.round6.reused_cash_terms import run as reused


HERE = Path(__file__).resolve().parent
TERMS = HERE / 'terms.csv'
BEFORE = reused.HERE / 'result.json'
ROOT = followup.ROOT


def audit():
    terms_by_symbol = followup.check_terms(TERMS)
    previous = json.loads(BEFORE.read_text())
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS, reused.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS)
    settings = {'valuation_paths': valuation, 'identity_path': bridge.MOVES}
    before = coverage.run(ROOT, protocol, additional_terms=cash, **settings)
    after = coverage.run(ROOT, protocol, additional_terms=(*cash, TERMS), **settings)
    assert after['identity_transfers'] == before['identity_transfers']
    num_terms = sum(terms_by_symbol.values())
    changes = compare(before, after, (TERMS.relative_to(ROOT).as_posix(),), num_terms)
    for group in ('unique_unresolved_rights', 'window_gates'):
        assert all(counts['before'] == previous[group][key]['after'] for key, counts in changes[group].items())
    missing = changes['unique_unresolved_rights']['possible_hold_unresolved_right']
    assert missing['before'] - missing['after'] == num_terms
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (TERMS, followup.SESSIONS, followup.NO_SETTLEMENT, bridge.MOVES)},
        'terms_by_symbol': terms_by_symbol,
        **changes,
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

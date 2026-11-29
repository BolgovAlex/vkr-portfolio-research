"""Check the Aon one-for-one exchange and post-exchange off-roster marks."""

from argparse import ArgumentParser
from datetime import date
from decimal import Decimal
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger
from research.algorithm_growth.round6.coverage.identity import IdentityBridge
from research.algorithm_growth.round6.extended_exits_2020 import run as previous
from research.algorithm_growth.round6.valuation_only.run import compare_marks


HERE = Path(__file__).resolve().parent
ROOT = previous.ROOT
MOVE_TERMS = HERE / 'move.csv'
DIVIDENDS = HERE / 'dividend_terms.csv'
ANCHORS = HERE / 'anchors.csv'
MARKS = HERE / 'valuation_marks.csv'
BEFORE = previous.HERE / 'result.json'
FIRST = '2020-02-04'
LAST = '2020-10-30'
PANEL_ID = 'US.CIK0000315293.COMMON'
CUSIP_SOURCE = 'https://www.sec.gov/Archives/edgar/data/1605911/000110465920060537/infotable.xml'
ARCHIVE = {
    'url': previous.prior.nasdaq.URL + 'AON.csv',
    'sha256': '2a2e3446c7ae704d7f89c5ef9e282efd94829e89dc3e96490ad957c3a679f40e',
    'date_format': '%m/%d/%Y',
}
FIELDS = ('date', 'security_id', 'ticker', 'nominal_close_usd', 'scope', 'execution_allowed',
          'nasdaq_close_usd', 'nasdaq_line', 'nasdaq_volume', 'frozen_yahoo_close_usd')
archival = previous.prior.archival
dated = previous.prior.dated
coverage = previous.prior.coverage


def frozen_quotes():
    return dated.yahoo_prices({'AON': {'panel_id': PANEL_ID, 'nominal_from': FIRST}}, {})


def capture(days, input_path):
    transition = IdentityBridge.read(MOVE_TERMS)
    (move,) = transition.moves
    raw = archival.read_raw('nasdaq', input_path, {'nasdaq': ARCHIVE})
    frozen = frozen_quotes()
    result = []
    for day in sorted(days):
        stamp = date.fromisoformat(day)
        line, price, volume = raw[stamp]
        assert frozen['AON', day] == (price, Decimal(1))
        issue = transition.issue(stamp, move.old_id)
        result.append((day, issue, 'AON', price, 'valuation_only', False, price, line, volume, price))
    return result


def check_prices(raw=None):
    movement = IdentityBridge.read(MOVE_TERMS)
    (move,) = movement.moves
    table = archival.rows(MARKS)
    prices = {}
    old_count, new_count = 0, 0
    frozen = frozen_quotes()
    for row in table:
        day = row['date']
        stamp = date.fromisoformat(day)
        assert FIRST <= day <= LAST and day not in prices and row['ticker'] == 'AON'
        assert row['security_id'] == movement.issue(stamp, move.old_id)
        assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        value = Decimal(row['nominal_close_usd'])
        assert value > 0 and archival.cents(value) == value and frozen['AON', day] == (value, Decimal(1))
        assert value == Decimal(row['nasdaq_close_usd']) == Decimal(row['frozen_yahoo_close_usd'])
        assert int(row['nasdaq_line']) > 1 and int(row['nasdaq_volume']) > 0
        prices[day] = value
        old_count += int(row['security_id'] == move.old_id)
        new_count += int(row['security_id'] == move.new_id)
    if raw is not None:
        expected = [dict(zip(FIELDS, map(str, row), strict=True)) for row in capture(prices, raw)]
        assert table == expected
    for row in archival.rows(ANCHORS):
        anchor = Decimal(row['value_usd']) / Decimal(row['shares'])
        assert archival.cents(anchor) == Decimal(row['nominal_close_usd']) == prices[row['date']]
    return move, prices, {move.old_id: old_count, move.new_id: new_count}


def retain_one_share(move, prices):
    assert previous.prior.kohls.components.intuitive.later.followup.check_terms(DIVIDENDS) == {'AON': 3}
    terms = {row['date']: row for row in archival.rows(DIVIDENDS)}
    assert set(terms) <= prices.keys()
    change_day = str(move.first_session)
    dates = sorted(day for day in prices if day >= change_day)
    first = ledger.Moment('2020-03-31', ledger.Phase.CLOSE)
    evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'Aon nominal close', first)
    initial = ledger.Price(prices[str(first.day)], ledger.PriceBasis.NOMINAL, evidence, observed_at=first)
    book = ledger.Ledger([ledger.Instrument(move.old_id, 'AON UK'), ledger.Instrument(move.new_id, 'AON Ireland')],
                         cash=0, positions={move.old_id: 1}, marks={move.old_id: initial}, as_of=first)
    when = ledger.Moment(move.first_session, ledger.Phase.BEFORE_OPEN)
    exchange_source = archival.rows(MOVE_TERMS)[0]['source_url']
    book.apply(ledger.MandatoryMerger(
        event_id='AON-april-exchange', when=when,
        evidence=ledger.Evidence(ledger.EvidenceStatus.VERIFIED, exchange_source, when),
        effective_date=move.first_session, predecessor_id=move.old_id, successor_id=move.new_id,
        successor_ratio=Decimal(1),
    ))
    cash_rights = Decimal(0)
    values = []
    for day in dates:
        if day in terms:
            entry = terms[day]
            assert entry['security_id'] == move.new_id
            when = ledger.Moment(day, ledger.Phase.BEFORE_OPEN)
            evidence = ledger.Evidence(ledger.EvidenceStatus.VERIFIED, entry['source_url'], when)
            amount = Decimal(entry['amount_usd'])
            book.apply(ledger.DividendEntitlement(event_id=f'dividend:{day}', when=when, evidence=evidence,
                       instrument_id=move.new_id, claim_id=f'claim:{day}', ex_date=date.fromisoformat(day),
                       pay_date=date.fromisoformat(entry['pay_date']), amount_per_nominal_share=amount))
            cash_rights += amount
        when = ledger.Moment(day, ledger.Phase.CLOSE)
        evidence = ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC, 'Aon nominal close', when)
        mark = ledger.Price(prices[day], ledger.PriceBasis.NOMINAL, evidence, observed_at=when)
        book.apply(ledger.SetMark(event_id=f'mark:{day}', when=when, evidence=evidence,
                                  instrument_id=move.new_id, price=mark))
        assert book.state.positions == {move.new_id: Decimal(1)}
        assert book.state.sellable.get(move.new_id, 0) == 0 and book.state.cash == 0
        assert sum(claim.amount for claim in book.state.receivables.values()) == cash_rights
        assert book.valuation().total == prices[day] + cash_rights
        values.append({'date': day, 'close_per_successor_share_usd': str(prices[day]),
                       'recognized_claims_usd': str(cash_rights), 'total_economic_value_usd': str(book.valuation().total)})
    return {'sessions': len(values), 'first_observation': values[0], 'last_observation': values[-1],
            'covered_dividend_terms': len(terms), 'cash_available_usd': '0'}


def coverage_inputs():
    group = previous.prior
    components = group.kohls.components
    intuitive = components.intuitive
    later = intuitive.later
    followup = later.followup
    bridge = followup.bridge
    prior = bridge.prior
    protocol = json.loads((coverage.HERE / 'protocol.json').read_text())
    cash = (prior.fortive.TERMS, prior.issuer.TERMS, followup.TERMS, later.reused.TERMS, later.TERMS, components.TERMS)
    valuation = (prior.M03, prior.COURT, prior.wiki_source.EARLY, bridge.cta.MARKS, bridge.two_archives.MARKS,
                 bridge.dated.MARKS, group.kohls.MARKS, group.MARKS, previous.MARKS)
    settings = {'additional_terms': cash, 'include_missing_hold_marks': True,
                'split_terms': (intuitive.TERMS, components.SPLIT)}
    return protocol, valuation, bridge.MOVES, settings


def audit(raw=None):
    move, prices, by_issue = check_prices(raw)
    replay = retain_one_share(move, prices)
    protocol, valuation, native_moves, settings = coverage_inputs()
    before = coverage.run(ROOT, protocol, valuation_paths=valuation, identity_path=native_moves, **settings)
    after = coverage.run(ROOT, protocol, valuation_paths=(*valuation, MARKS),
                         identity_path=(native_moves, MOVE_TERMS), **settings)

    reference = json.loads(BEFORE.read_text())
    assert len(before['missing_hold_marks']) == reference['unique_missing_marks']['possible_hold_missing_mark']['after']
    old_gaps, new_gaps = (set(state['missing_hold_marks']) for state in (before, after))
    assert old_gaps - new_gaps == {(day, move.old_id) for day in prices} and not (new_gaps - old_gaps)
    assert after['identity_transfers']['AON']['successor_supported_only_by_valuation']
    assert all(after['identity_transfers'][key] == value for key, value in before['identity_transfers'].items())
    added_marks = MARKS.relative_to(ROOT).as_posix()
    added_move = MOVE_TERMS.relative_to(ROOT).as_posix()
    without_move = {key: val for key, val in after['source_sha256'].items() if key != added_move}
    changes = compare_marks(before, {**after, 'source_sha256': without_move}, added_marks)
    return {
        'previous_result_sha256': coverage.digest(BEFORE),
        'source_sha256': {path.relative_to(ROOT).as_posix(): coverage.digest(path)
                          for path in (MOVE_TERMS, DIVIDENDS, ANCHORS, MARKS, dated.two_archives.YAHOO)},
        'successor_cusip_source': CUSIP_SOURCE,
        'nasdaq_archive': ARCHIVE,
        'identity_move': after['identity_transfers']['AON'],
        'added_mark_counts_by_cusip': by_issue,
        'retained_share_after_exchange': replay,
        **changes,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-nasdaq', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_nasdaq), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert (HERE / 'result.json').read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()

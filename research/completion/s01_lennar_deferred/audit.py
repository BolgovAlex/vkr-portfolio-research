"""Источники оценки права LEN на MRP при разрыве между ex-date и поставкой."""

from argparse import ArgumentParser
import csv
from datetime import date
from decimal import Decimal as D
import json
from pathlib import Path

from integration import corporate_events_i1 as ledger
from research.completion.s01_monthly_paths.audit import csv_text, load_cta


HERE = Path(__file__).resolve().parent
SOURCE = HERE.parent / 's01_48_source_admission'
EX = '2025-01-21'
DISTRIBUTION = '2025-02-07'
SIGNAL = '2024-12-31'
NEXT_SIGNAL = '2025-01-31'
LEN = 'CUSIP.526057104'
MRP = 'CUSIP.601137102'
OCC = 'https://boxexchange.com/assets/BOXOnnMemo206942.pdf'
PROSPECTUS = 'https://www.sec.gov/Archives/edgar/data/2017206/000119312525008418/d811267d424b1.htm'
COMPLETION = 'https://investors.lennar.com/press-releases/2025/02-07-2025'


def evidence(moment, source):
    return ledger.Evidence(ledger.EvidenceStatus.VERIFIED, source, moment)


def mark(book, day, instrument, value, source, sequence):
    moment = ledger.Moment(day, ledger.Phase.CLOSE, sequence)
    witness = evidence(moment, source)
    quote = ledger.Price(D(str(value)), ledger.PriceBasis.NOMINAL, witness,
                         observed_at=moment, executable=False)
    book.apply(ledger.SetMark(event_id=f'{instrument}:{day}', when=moment, evidence=witness,
                              instrument_id=instrument, price=quote))


def audit(raw):
    with (SOURCE / 'spin_off_flags.csv').open(newline='') as source:
        terms, = [row for row in csv.DictReader(source) if row['parent_symbol'] == 'LEN']
    assert terms['provider_flag_date'] == terms['record_date'] == EX
    assert terms['issuer_distribution_date'] == terms['regular_way_trading_date'] == DISTRIBUTION
    assert terms['distributed_shares'] == '1' and terms['qualifying_parent_shares'] == '2'
    assert (terms['parent_cusip'], terms['distributed_cusip']) == (LEN[6:], MRP[6:])
    plan = json.loads((SOURCE / 'price_calendar.json').read_text())['sessions_by_signal']
    sessions = sorted({day for signal in (SIGNAL, NEXT_SIGNAL) for day in plan[signal]
                       if EX <= day <= DISTRIBUTION})
    archived = json.loads((SOURCE / 'evidence.json').read_text())['receipts']
    quotes, receipts = load_cta(raw, {day: {'LEN', 'MRPw', 'MRP'} for day in sessions}, archived)
    assert list(quotes) == sessions
    book = ledger.Ledger([ledger.Instrument(LEN, 'LEN'), ledger.Instrument(MRP, 'MRP')],
                         cash=0, positions={LEN: 100}, as_of=ledger.Moment('2025-01-17', ledger.Phase.CLOSE),
                         data_mode=ledger.DataMode.HISTORICAL)
    opened = ledger.Moment(EX, ledger.Phase.BEFORE_OPEN)
    book.apply(ledger.SpinOff(event_id='lennar-millrose', when=opened, evidence=evidence(opened, OCC),
                             parent_id=LEN, child_id=MRP, ratio=D('0.5'), ex_date=date.fromisoformat(EX),
                             legal_distribution_date=date.fromisoformat(DISTRIBUTION), delivered=False,
                             eligible_nominal_qty=D(100)))
    rows = []
    for day, market in quotes.items():
        parent_venue, parent = market['LEN']
        assert parent_venue == 'NYSE'
        assert not {'MRPw', 'MRP'} <= market.keys()
        child_symbol = 'MRPw' if day < DISTRIBUTION else 'MRP'
        child_mark = market.get(child_symbol)
        mark(book, day, LEN, parent, receipts[day]['file'], 0)
        if child_mark:
            venue, child = child_mark
            assert venue == 'NYSE'
            mark(book, day, MRP, child, f"{receipts[day]['file']} {child_symbol}", 1)
        value = book.valuation(allow_incomplete=True)
        state = book.state
        assert state.sellable[MRP] == 0 and state.cash == 0
        rows.append({'session': day, 'parent_nyse_close_usd': parent,
                     'eligible_parent_shares_example': 100, 'economic_child_shares': int(state.positions[MRP]),
                     'child_cta_symbol': child_symbol if child_mark else None,
                     'child_mark_usd': child_mark[1] if child_mark else None,
                     'child_mark_regime': ('when_issued' if day < DISTRIBUTION else 'regular_way') if child_mark else 'missing',
                     'conditional_value_usd': str(value.total) if value.total is not None else None,
                     'sellable_child_shares_confirmed': int(state.sellable[MRP]), 'available_cash_confirmed_usd': str(state.cash)})
    exit_day = plan[SIGNAL][-1]
    missing_before_exit = sum(row['session'] <= exit_day and row['child_mark_usd'] is None for row in rows)
    return rows, {
        'opening_signal': SIGNAL, 'exit_session': exit_day, 'ex_date': EX, 'legal_distribution_date': DISTRIBUTION,
        'missing_child_marks_from_ex_date_through_exit': missing_before_exit,
        'issuer_terms': PROSPECTUS, 'corporate_completion': COMPLETION,
        'exchange_ex_date': OCC, 'period_source_receipts': receipts,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--raw', required=True, type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    rows, evidence = audit(args.raw)
    for name, text in [('by_session.csv', csv_text(rows)),
                       ('evidence.json', json.dumps(evidence, ensure_ascii=False, indent=2) + '\n')]:
        path = HERE / name
        if args.check:
            if text != path.read_text():
                raise ValueError(f'Не воспроизведен файл {path}')
        else:
            path.write_text(text)
    print(evidence['missing_child_marks_from_ex_date_through_exit'], evidence['exit_session'])


if __name__ == '__main__':
    main()

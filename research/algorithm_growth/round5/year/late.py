"""Apply pinned M03 late-year event and nominal-mark evidence."""

from datetime import date, datetime
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from types import SimpleNamespace as Bag
from unittest.mock import patch
import json
import sys

import pandas as pd

import harness

HERE = Path(__file__).resolve().parent
PINS = {
    'tools/s09/s04_economic_rights.py': '7a2dbe9f8f3145e8c9dc59ce8fe098a83137ea8f1c1f733f324599d003a9c95d',
    'data/validated_pilot/raw/PFE_nasdaq_full.json': '6dfb4c1e6cb29cd5668c98872a7211d09afdae7769f59c8f31f01ed042ae29b1',
    'data/validated_pilot/raw/VTRS_nasdaq_full.json': '4061fac237ad9fb8eb9f96351f731496bc0c60cbd5db3607625a29d06bcb6052',
}
MARK = 'nominal_close_candidate_usd'
ROL = 'CUSIP.775711104'
PFE = 'CUSIP.717081103'
VTRS = 'CUSIP.92556V106'
HCA = 'CUSIP.40412C101'
ROL_CASH_RIGHT = 'ROL-CIL-2020'
ROL_SPLIT = date(2020, 12, 11)
PFE_EX = date(2020, 11, 17)


def pinned_sources(repository, paths, digest):
    sources = {}
    for path, sha in PINS.items():
        file = harness.existing(repository / path if repository else None, paths / Path(path).name)
        if digest(file) != sha:
            raise ValueError(f'Wrong native source checksum {file}')
        sources[path] = file
    return sources


def rights_module(modules, source):
    engine, verifier, corporate, sizing = modules
    replay = Bag(ENGINE=engine, VERIFIER=verifier, joint=Bag(MARK=MARK),
                 nominal_orders=sizing['nominal_orders'], independent_orders=sizing['independent_orders'])
    sizing['replay_module'] = replay
    gate = Bag(D=harness.D, replay=replay, positions_after_fills=None)
    with patch.dict(sys.modules, {'integration': harness.shelf('integration', corporate_events_i1=corporate),
                                  'tools.s09': harness.shelf('tools.s09', wide_2020_risk_gate=gate)}):
        spec = spec_from_file_location('h50_pinned_rights', source)
        rights = module_from_spec(spec)
        sys.modules[spec.name] = rights
        spec.loader.exec_module(rights)
    return rights


def nasdaq_marks(file, sessions, first_price):
    raw = json.loads(file.read_bytes())['data']['tradesTable']['rows']
    quotes = {datetime.strptime(row['date'], '%m/%d/%Y').date(): float(row['close'].strip('$').replace(',', ''))
              for row in raw if row['close']}
    assert quotes[PFE_EX] == first_price
    return {day: quotes[day] for day in sessions if day >= PFE_EX}


def put_event(events, stamp, issue, *, amount, payable, status, source):
    key = date.fromisoformat(stamp)
    old = events.get(key, {}).get(issue)
    if old is not None:
        assert not old.basis_failure and old.cash_failure
    events.setdefault(key, {})[issue] = Bag(
        security_id=issue, split_ratio=1., cash_usd=float(amount), payable_on=pd.Timestamp(payable),
        basis_failure=False, cash_failure=False, event_status=status, event_evidence=source)


def apply(tape, book, rights, sources, panel):
    marks, events, signals, clocks, releases, quotes, halts, trade, instruments, files = tape
    evidence = book['pvh_cases']['2020-03-19']['actions']
    late = evidence['year_end']
    actions = {day: entries.copy() for day, entries in events.items()}
    rollins = evidence['rollins_november']
    put_event(actions, rollins['ex_date'], rollins['key'],
              amount=rollins['cash_usd_per_pre_split_share'], payable=rollins['payable'],
              status='rol_confirmed_regular_and_special_cash', source=rollins['issuer'])
    by_ticker = {'DD': 'CUSIP.26614N102', 'ZBH': 'CUSIP.98956P102'}
    for cash in late['cash']:
        ticker = cash['ticker']
        put_event(actions, cash['ex_date'], by_ticker[ticker], amount=cash['nominal_usd'],
                  payable=cash['payable'], status=f'{ticker.lower()}_issuer_cash_amount', source=cash['issuer'])
    event = actions.get(date(2020, 12, 24), {})
    if HCA in event:
        assert event[HCA].cash_failure and not event[HCA].basis_failure
        event.pop(HCA)
    if PFE in actions.get(PFE_EX, {}):
        assert actions[PFE_EX][PFE].basis_failure
        actions[PFE_EX].pop(PFE)

    clock_days = sorted(clocks)
    quote_book = {}
    for key, ticker, validate in ((PFE, 'PFE', 36.04), (VTRS, 'VTRS', 16.34)):
        quote_book[key] = nasdaq_marks(sources[f'data/validated_pilot/raw/{ticker}_nasdaq_full.json'], clock_days, validate)
    rol = panel.loc[panel.source_symbol.eq('ROL')].set_index('date')['close']
    dec10 = pd.Timestamp('2020-12-10')
    assert round(float(rol.at[dec10])*1.5, 2) == float(marks.at[(dec10, ROL), MARK])
    quote_book[ROL] = {day: round(float(rol.at[pd.Timestamp(day)]), 2) for day in clock_days if day >= ROL_SPLIT}
    assert quote_book[ROL][ROL_SPLIT] == 36.67
    additions = {}
    for key, days in quote_book.items():
        for day, close in days.items():
            stamp = (pd.Timestamp(day), key)
            prior = marks[MARK].get(stamp)
            if pd.notna(prior):
                assert abs(prior - close) < .011, (day, key, prior, close)
            else:
                assert close > 0 and (day, key) not in trade, (day, key)
                additions[stamp] = close
    cells = pd.MultiIndex.from_tuples(additions, names=marks.index.names)
    marks = marks.reindex(marks.index.union(cells)).sort_index()
    for stamp, close in additions.items():
        marks.loc[stamp, [MARK, 'quote_status']] = [close, 'supplemental_nominal_valuation_only']
    actions.setdefault(ROL_SPLIT, {})[ROL] = Bag(
        security_id=ROL, split_ratio=1.5, cash_usd=0., payable_on=pd.NaT,
        basis_failure=False, cash_failure=False, event_status='rol_whole_split_with_cash_in_lieu_right',
        event_evidence=late['ROL_split']['issuer'] + ' | ' + late['ROL_split']['occ'])
    distribution = late['PFE_VTRS']
    assert (distribution['parent'], distribution['child'], distribution['published_approximate_ratio']) == (PFE,VTRS,.124079)
    rights_tape = rights.RightsTape(
        spin_offs={(PFE_EX, PFE): rights.SpinOff(VTRS, 124079, 1000000)},
        valuation_only=frozenset((day.date(), key) for day, key in additions),
        split_fractions={(ROL_SPLIT, ROL): ROL_CASH_RIGHT})
    amended = (marks, actions, signals, clocks, releases, quotes, halts, trade, instruments, files)
    return rights_tape.prepare(amended), rights_tape

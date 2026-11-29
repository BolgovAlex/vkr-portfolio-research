"""Recover DHR nominal daily marks using the archived Veralto price factor."""

from argparse import ArgumentParser
from datetime import date, datetime, timezone
from decimal import Decimal
import json
from pathlib import Path

from research.algorithm_growth.round6.dated_basis_marks import run as basis
from research.algorithm_growth.round6.nvent_year.run import SESSIONS, cents, digest, read_raw, rows
from research.algorithm_growth.round6.residual_nominal_prices import run as previous
from research.algorithm_growth.round6.valuation_only.run import compare_marks


HERE = Path(__file__).resolve().parent
ROOT, COVERAGE = previous.ROOT, previous.COVERAGE
MARKS, ANCHORS, SOURCES, RESULT = (HERE / name for name in ('valuation_marks.csv', 'anchors.csv', 'sources.json', 'result.json'))
START, END, WIKI_END = date(2018, 1, 3), date(2018, 10, 1), date(2018, 3, 27)
SECURITY = 'CUSIP.235851102'
IDENTITY = {'DHR': {'panel_id': 'US.CIK0000313616.COMMON', 'security_id': SECURITY, 'nominal_from': START.isoformat()}}


def scale_from_event(sources, raw_dir):
    recorded = sources['yahoo_event']
    event = recorded['split']
    day = datetime.fromtimestamp(event['date'], timezone.utc).date().isoformat()
    scale = Decimal(str(event['numerator'])) / Decimal(str(event['denominator']))
    assert day == '2023-10-02' and scale == Decimal('1.128') and event['splitRatio'] == '1128:1000'
    if raw_dir is not None:
        raw = raw_dir / 'future_DHR.json'
        assert digest(raw) == recorded['sha256']
        splits = json.loads(raw.read_text())['chart']['result'][0]['events']['splits']
        assert list(splits.values()) == [event]
    return day, scale


def check_marks(raw_dir=None):
    sources = json.loads(SOURCES.read_text())
    split_day, scale = scale_from_event(sources, raw_dir)
    assert basis.check_s02_identity(IDENTITY) == {'DHR': 0}
    panel = basis.yahoo_prices(IDENTITY, {'DHR': [(split_day, scale)]})
    days = {date.fromisoformat(row['session_date']) for row in rows(SESSIONS)
            if START.isoformat() <= row['session_date'] <= END.isoformat()}
    wiki_days = {day for day in days if day <= WIKI_END}
    assert len(days) == 188 and len(wiki_days) == 58
    archives = {}
    if raw_dir is not None:
        for name, selected in (('kaggle', days), ('wiki', wiki_days)):
            spec = {'yahoo': {'sha256': sources[name]['sha256'], 'date_format': '%Y-%m-%d'}}
            archives[name] = read_raw('yahoo', raw_dir / sources[name]['filename'], spec, days=selected)
            assert set(archives[name]) == selected
    observed = {}
    for row in rows(MARKS):
        day = date.fromisoformat(row['date'])
        assert day in days and day not in observed
        assert row['security_id'] == SECURITY and row['ticker'] == 'DHR'
        assert row['scope'] == 'valuation_only' and row['execution_allowed'] == 'False'
        nominal = Decimal(row['nominal_close_usd'])
        assert nominal > 0 and panel['DHR', row['date']] == (nominal, scale)
        for archive, active in (('kaggle', days), ('wiki', wiki_days)):
            if day not in active:
                assert all(not row[f'{archive}_{key}'] for key in ('close_usd', 'line', 'volume'))
                continue
            assert Decimal(row[f'{archive}_close_usd']) == nominal
            line, volume = int(row[f'{archive}_line']), int(row[f'{archive}_volume'])
            assert line > 1 and volume > 0
            if archives:
                assert archives[archive][day] == (line, nominal, volume)
        observed[day] = nominal
    assert set(observed) == days
    anchors = rows(ANCHORS)
    assert len({row['date'] for row in anchors}) == len(anchors) == 5
    for row in anchors:
        assert row['source_url'].startswith('https://')
        assert observed[date.fromisoformat(row['date'])] == cents(Decimal(row['value_usd']) / Decimal(row['quantity']))
    return {(str(day), SECURITY) for day in days}, {'event_date': split_day, 'factor': str(scale),
                                                     'marks': len(days), 'wiki_overlap': len(wiki_days),
                                                     'independent_price_anchors': len(anchors)}


def audit(raw_dir=None):
    keys, basis_evidence = check_marks(raw_dir)
    protocol, inputs = previous.previous.previous.coverage_inputs(include_parent_marks=True)
    inputs['valuation_paths'] = (*inputs['valuation_paths'], previous.previous.MARKS, previous.MARKS)
    inputs['include_missing_hold_marks'] = True
    before = COVERAGE.run(ROOT, protocol, **inputs)
    after = COVERAGE.run(ROOT, protocol, **{**inputs, 'valuation_paths': (*inputs['valuation_paths'], MARKS)})
    old, new = (set(map(tuple, snapshot['missing_hold_marks'])) for snapshot in (before, after))
    assert old - new == keys and not (new - old) and len(old) == 362 and len(new) == 174
    assert before['identity_transfers'] == after['identity_transfers']
    changes = compare_marks(before, after, MARKS.relative_to(ROOT).as_posix())
    assert changes['window_gates']['conservative_inventory_support_complete'] == {'before': 0, 'after': 0}
    return {'previous_result_sha256': digest(previous.RESULT), 'basis_evidence': basis_evidence,
            'source_sha256': {path.relative_to(ROOT).as_posix(): digest(path) for path in
                              (MARKS, ANCHORS, SOURCES, SESSIONS, basis.two_archives.YAHOO)},
            'added_execution_keys': 0, **changes}


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    parser.add_argument('--raw-dir', type=Path)
    args = parser.parse_args()
    payload = json.dumps(audit(args.raw_dir), indent=2, ensure_ascii=False) + '\n'
    if args.check:
        assert RESULT.read_text() == payload
    print(payload, end='')


if __name__ == '__main__':
    main()

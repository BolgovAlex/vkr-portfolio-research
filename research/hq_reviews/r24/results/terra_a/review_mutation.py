"""Independent synthetic substitution of an order identity across common pools."""
import csv
import json
import runpy
import tempfile
from fractions import Fraction
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

r = runpy.run_path(str(Path(__file__).with_name('run.py')))['audit'].__globals__
a, b = '2020-01-02', '2020-02-03'
signals = {a: '2019-12-31', b: '2020-01-31'}


def order(date, i, model):
    return dict(execution=date, signal=signals[date], security_id=f'SYN{i}', side='BUY',
                model=model, qty=3, close_usd=100, limit_usd=101, status='OK',
                gross_usd=300, fee_usd=Fraction(9, 100))


def main():
    roster = [order(a, i, m) for i in range(10) for m in 'HBM']
    roster.extend(order(b, i, m) for i in range(22) for m in ('HB' if i < 15 else 'H'))
    orders = roster[:-1] + [order(b, 0, 'M')]
    unrelated = (a, 'SYN9', 'BUY')
    expected_bad = {(b, 'SYN21', 'BUY'), (b, 'SYN0', 'BUY')}
    recovered = dict(orders=orders, positions=[{'n': i} for i in range(106)],
                     accounts=[{'n': i} for i in range(6)], errors=[], unsafe_dates=[],
                     unsafe_pools=[unrelated], source_hashes={})
    source = SimpleNamespace(AdmissionError=type('AdmissionError', (Exception,), {}),
                             reconstruct=lambda _: recovered)
    with tempfile.TemporaryDirectory() as temp, patch.dict(r, load_rebuilder=lambda: source):
        work = Path(temp)
        with (work / 'orders.csv').open('w', newline='') as file:
            writer = csv.DictWriter(file, fieldnames=list(roster[0]), lineterminator='\n')
            writer.writeheader()
            writer.writerows(roster)
        out = work / 'output'
        assert not r['audit'](work, out)
        stops = json.loads((out / 'stops.json').read_text())
        assert {tuple(x['key']) for x in stops if x['scope'] == 'identity'} == expected_bad
        with (out / 'pools.csv').open(newline='') as file:
            unknown = {(x['execution'], x['security_id'], x['side']) for x in csv.DictReader(file)
                       if x['status'] == 'UNKNOWN'}
        assert unknown == expected_bad | {unrelated}, unknown
        with (out / 'controls.csv').open(newline='') as file:
            controls = list(csv.DictReader(file))
        assert sum(x['execution'] == a for x in controls) == 270
        assert sum(x['execution'] == b for x in controls) == 340
        assert all((x['execution'], x['security_id'], x['side']) not in unknown for x in controls)
    print('PASS identity substitution stops both affected keys and retains 610 independent controls')


if __name__ == '__main__':
    main()

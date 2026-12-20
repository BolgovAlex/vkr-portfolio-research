import csv
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

if not __debug__:
    raise RuntimeError('Assertions must be enabled')

ROOT = Path('research/hq_reviews/r20')
PREFIX = ROOT / 'prefix'
MODULE = ROOT / 'results/terra_b/run.py'
ENT = 'dividend_entitlement'
PAY = 'dividend_payment'
HEADER = ['model', 'date', 'security_id', 'type', 'origin', 'amount_usd']
CALENDAR = ['date']
KEY = HEADER[:3]
RIGHTS = KEY + ['per_share_usd', 'scheduled_date']
OVERNIGHT = KEY + ['previous_close', 'held']


def read(path):
    with path.open(newline='', encoding='utf-8-sig') as file:
        reader = csv.DictReader(file)
        return reader.fieldnames, list(reader)


def save(path, columns, rows):
    with path.open('w', newline='', encoding='utf-8') as file:
        out = csv.writer(file, lineterminator='\n')
        out.writerow(columns)
        out.writerows(rows)


def output(path):
    header, rows = read(path)
    assert header == HEADER
    values = {tuple(r[k] for k in HEADER[:-1]): Fraction(r['amount_usd']) for r in rows}
    assert len(values) == len(rows)
    return rows, values


def invoke(source, target):
    return subprocess.run([sys.executable, '-I', '-B', str(MODULE), str(source), str(target)],
                          capture_output=True, text=True, timeout=15)


def archive(work):
    source, target = work / 'archive_input', work / 'archive_output'
    source.mkdir()
    for name in ('calendar.csv', 'rights.csv', 'overnight.csv'):
        shutil.copyfile(PREFIX / name, source / name)
    calendar = [r['date'] for r in read(source / 'calendar.csv')[1]]
    assert len(calendar) == 23 and calendar[-1] == '2020-02-03'
    series = {tuple(o[k] for k in KEY): o for o in read(source / 'overnight.csv')[1]}
    independently = {}
    for r in read(source / 'rights.csv')[1]:
        book, ex, sid = (r[k] for k in KEY)
        held = series[(book, ex, sid)]
        assert calendar.index(ex) > 0 and calendar[calendar.index(ex) - 1] == held['previous_close']
        amount = int(held['held']) * Fraction(r['per_share_usd'])
        independently[(book, ex, sid, ENT, ex)] = amount
        if r['scheduled_date'] <= calendar[-1]:
            independently[(book, r['scheduled_date'], sid, PAY, ex)] = amount
    p = invoke(source, target)
    assert p.returncode == 0, p.stderr
    _, observed = output(target / 'expected_events.csv')
    _, reference = output(PREFIX / 'expected_events.csv')
    assert observed == independently == reference and len(observed) == 13
    assert Counter(k[3] for k in observed) == {ENT: 8, PAY: 5}
    expected_pending = {'H': Fraction('71.92'), 'B': Fraction('72.54'), 'M': Fraction('72.54')}
    for book, pending in expected_pending.items():
        assert sum(v if k[3] == ENT else -v for k, v in observed.items() if k[0] == book) == pending
    assert json.loads(p.stdout)['account_credit'] == 'UNKNOWN'
    print('PASS | 13 exact keys and amounts | 8 entitlements | 5 payments | pending H=71.92 B=72.54 M=72.54 USD')


def synthetic(work):
    start, ex, second, end = ('2020-01-02', '2020-01-03', '2020-01-06', '2020-01-07')
    dates = [(d,) for d in (start, ex, second, end)]
    rights = [('H', ex, 'X', '1/3', second), ('H', second, 'X', '0.615', second),
              ('H', ex, 'Y', '0.32', end), ('H', end, 'Z', '1/40', '2020-01-08')]
    overnight = [('H', ex, 'X', start, '1'), ('H', second, 'X', ex, '2'),
                 ('H', ex, 'Y', start, '0'), ('H', end, 'Z', second, '3'),
                 ('H', end, 'UNUSED', second, '99')]
    source = work / 'synthetic_input'
    source.mkdir()
    save(source / 'calendar.csv', CALENDAR, dates)
    save(source / 'overnight.csv', OVERNIGHT, overnight)
    save(source / 'rights.csv', RIGHTS, rights)
    (source / 'expected_events.csv').write_text('poison reference\n')
    (source / 'archive_fills.csv').write_text('synthetic sale of 1 X on ex\n')
    target = work / 'synthetic_output'
    p = invoke(source, target)
    assert p.returncode == 0, p.stderr
    rows, values = output(target / 'expected_events.csv')
    assert list(values.items()) == [
        (('H', ex, 'X', ENT, ex), Fraction(1, 3)),
        (('H', ex, 'Y', ENT, ex), Fraction(0)),
        (('H', second, 'X', ENT, second), Fraction('1.23')),
        (('H', second, 'X', PAY, ex), Fraction(1, 3)),
        (('H', second, 'X', PAY, second), Fraction('1.23')),
        (('H', end, 'Z', ENT, end), Fraction('0.075')),
        (('H', end, 'Y', PAY, ex), Fraction(0)),
    ]
    assert rows[0]['amount_usd'] == '1/3'
    original_csv = (target / 'expected_events.csv').read_bytes()
    p = invoke(source, target)
    assert p.returncode != 0 and json.loads(p.stderr)['field'] == 'output'
    assert (target / 'expected_events.csv').read_bytes() == original_csv

    def reject_case(name, right_rows, positions, calendar, cert, field):
        save(source / 'rights.csv', RIGHTS, right_rows)
        save(source / 'overnight.csv', OVERNIGHT, positions)
        save(source / 'calendar.csv', CALENDAR, calendar)
        out = work / name
        p = invoke(source, out)
        assert p.returncode != 0 and not out.exists(), (name, p.stdout, p.stderr)
        status = json.loads(p.stderr)
        assert (status['status'], status['field']) == (cert, field), (name, status)
        assert status['key'], status

    for name, rr, oo, cc, cert, field in [
        ('rate_blank', [('H', ex, 'X', '', second)], overnight, dates, 'UNKNOWN', 'per_share_usd'),
        ('held_unknown', rights, [('H', ex, 'X', start, 'UNKNOWN')] + overnight[1:], dates, 'UNKNOWN', 'held'),
        ('no_overnight', rights, overnight[1:], dates, 'UNKNOWN', 'overnight'),
        ('duplicate_right', rights + rights[:1], overnight, dates, 'STOP', 'key'),
        ('duplicate_overnight', rights, overnight + overnight[:1], dates, 'STOP', 'key'),
        ('wrong_prior', rights, [('H', ex, 'X', ex, '1')] + overnight[1:], dates, 'STOP', 'previous_close'),
        ('no_prior', rights, overnight, dates[1:], 'UNKNOWN', 'previous_close'),
        ('fractional_position', rights, [('H', ex, 'X', start, '1/2')] + overnight[1:], dates, 'STOP', 'held'),
        ('bad_iso', [('H', ex, 'X', '1', '2020-01-45')], overnight, dates, 'STOP', 'scheduled_date'),
        ('early_payment', [('H', ex, 'X', '1', start)], overnight, dates, 'STOP', 'scheduled_date'),
        ('duplicate_calendar', rights, overnight, dates[:2] + dates[1:], 'STOP', 'calendar'),
    ]:
        reject_case(name, rr, oo, cc, cert, field)
    save(source / 'calendar.csv', CALENDAR, dates)
    save(source / 'overnight.csv', OVERNIGHT, overnight)
    save(source / 'rights.csv', RIGHTS, [('H', ex, 'X', '1/3', '2020-01-04')])
    out = work / 'weekend_payment'
    p = invoke(source, out)
    assert p.returncode == 0, p.stderr
    _, values = output(out / 'expected_events.csv')
    assert values == {('H', ex, 'X', ENT, ex): Fraction(1, 3),
                      ('H', '2020-01-04', 'X', PAY, ex): Fraction(1, 3)}

    (source / 'rights.csv').rename(source / 'unlisted.csv')
    (source / 'rights.csv').symlink_to('unlisted.csv')
    out = work / 'same_folder_alias'
    p = invoke(source, out)
    assert p.returncode != 0 and not out.exists(), (p.stdout, p.stderr)
    status = json.loads(p.stderr)
    assert (status['status'], status['key'], status['field']) == ('STOP', {'file': 'rights.csv'}, 'path')
    print('PASS | exact fraction | zero | ex sale uses previous close | distinct origins | scheduled weekend | final-day payment | pending after window | 12 rejections')


with TemporaryDirectory(prefix='r20-review-') as tmp:
    work = Path(tmp)
    archive(work)
    synthetic(work)

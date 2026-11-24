"""Value actually retained incumbent MetLife beyond S04's last signal path."""

from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path

import pandas as pd

from tools.s09 import m03_early_basis as early
from tools.s09 import s04_economic_rights as rights
from tools.stage_close.s03 import ROOT, file_info, load_json


SOURCE = ROOT / 'data/release_v1/prices/raw/events_MET.json'
ISSUER = 'https://investor.metlife.com/resources/stock-info/dividend-history/'
TERMS = (
    ('2017-11-03', '2017-11-06', '2017-12-13', '.40'),
    ('2018-02-02', '2018-02-05', '2018-03-13', '.40'),
    ('2018-05-04', '2018-05-07', '2018-06-13', '.42'),
    ('2018-08-03', '2018-08-06', '2018-09-13', '.42'),
    ('2018-11-05', '2018-11-06', '2018-12-13', '.42'),
    ('2019-02-04', '2019-02-05', '2019-03-13', '.42'),
)


def apply(tape, insert):
    marks, events, signals, clocks, releases, cta, halts, trading, instruments, files = tape
    native = early.provider_prices('MET', 'US.CIK0001099219.COMMON', '2017-11-02', str(max(clocks)))
    assert native.source_split_normalization_factor.eq(1).all()
    assert set(native.index) == {str(day) for day in clocks if day >= date(2017, 11, 2)}
    values = native.close_provider.round(2)
    assert values.loc['2017-11-02'] == 55.73
    valued = marks.xs(early.MET, level='security_id')[rights.MARK].dropna()
    for stamp, value in valued.items():
        key = str(stamp.date())
        if key in values:
            assert abs(value - values.loc[key]) <= .0100001
    raw = load_json(SOURCE)['chart']['result'][0]['events']
    amounts = {datetime.fromtimestamp(row['date'], tz=timezone.utc).date().isoformat(): Decimal(str(row['amount']))
               for row in raw.get('dividends', {}).values()}
    known = {key: Decimal(amount) for key, _, _, amount in TERMS}
    assert {key: value for key, value in amounts.items() if '2017-11-02' <= key <= str(max(clocks))} == known
    assert not {str(datetime.fromtimestamp(row['date'], tz=timezone.utc).date()) for row in raw.get('splits', {}).values()
                if date(2017, 11, 2) <= datetime.fromtimestamp(row['date'], tz=timezone.utc).date() <= max(clocks)}
    mark_table, review_marks = insert(marks, values, early.MET)
    amended = dict(events)
    reference = events[date(2018, 11, 5)][early.MET]
    issued = []
    for session, record, pay, value in TERMS:
        ex = date.fromisoformat(session)
        assert session <= record <= pay and ex in clocks
        earlier = amended.get(ex, {}).get(early.MET)
        if earlier:
            assert not earlier.basis_failure and not earlier.cash_failure and earlier.split_ratio == 1
            assert earlier.cash_usd == float(value) and earlier.payable_on == pd.Timestamp(pay)
        else:
            action = reference._replace(date=pd.Timestamp(ex), cash_usd=float(value), payable_on=pd.Timestamp(pay),
                                        event_evidence=ISSUER, event_status='issuer_confirmed_retained_parent_dividend')
            amended[ex] = {**amended.get(ex, {}), early.MET: action}
            issued.append(session)
    updated = mark_table, amended, signals, clocks, releases, cta, halts, trading - review_marks, instruments, files
    return updated, {'nominal_close_usd_on_first_gap': '55.73', 'supplemental_mark_count': len(review_marks),
                     'cash_events_new': issued, 'issuer_ex_record_pay_amount': list(TERMS), 'issuer': ISSUER,
                     'inputs': [file_info(path) for path in (SOURCE, early.series.BARS, Path(__file__))]}

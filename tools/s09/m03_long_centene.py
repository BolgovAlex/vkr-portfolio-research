"""Add the confirmed Centene split and its valuation-only marks to the long S04 tape."""

from datetime import date
from pathlib import Path

import pandas as pd

from tools.stage_close.s03 import ROOT, file_info, load_json


DAY = date(2019, 2, 7)
KEY = 'CUSIP.15135B101'
PANEL = ROOT / 'data/release_v1/prices/daily_panel.parquet'
MANIFEST = PANEL.with_name('component_manifest.json')
ISSUER = 'https://investors.centene.com/2019-02-07-Centene-Corporation-Announces-Two-For-One-Stock-Split-Is-Effective'
OCC = 'https://www.miaxglobal.com/sites/default/files/alert-files/CNC_Split_44493.pdf'
QUOTE_CHECK = 'https://www.stocksxray.com/us/cnc/stock-split'


def apply(tape):
    marks, events, signals, clocks, releases, cta, halts, trade, universe, files = tape
    day_before = max(day for day in clocks if day < DAY)
    old = events[DAY][KEY]
    assert old.basis_failure and not old.cash_failure and old.event_type == 'splits'
    assert old.source_symbol == 'CNC' and old.v1_security_id == 'US.CIK0001071739.COMMON'
    receipt = file_info(PANEL)
    component = load_json(MANIFEST)
    assert any(row == receipt for section in component.values() if isinstance(section, dict)
               for row in section.values() if isinstance(row, dict))
    panels = pd.read_parquet(PANEL,
        columns=['date', 'close_provider', 'source_split_normalization_factor'],
        filters=[('security_id', '=', old.v1_security_id), ('source_symbol', '=', old.source_symbol),
                 ('date', '>=', str(day_before)), ('date', '<=', str(max(clocks)))],
    ).set_index('date', verify_integrity=True)
    assert set(panels.index) == {str(day) for day in clocks if day >= day_before}
    before = panels.loc[str(day_before)]
    assert before.source_split_normalization_factor == 2
    assert round(float(before.close_provider) * 2, 2) == marks.at[
        (pd.Timestamp(day_before), KEY), 'nominal_close_candidate_usd'] == 126.16
    placed = panels.loc[str(DAY):]
    assert placed.source_split_normalization_factor.eq(1).all()
    nominal = placed.close_provider.round(2)
    assert nominal.gt(0).all() and nominal.loc[str(DAY)] == 63.91
    marks = marks.copy()
    valuation = set()
    for day, close in nominal.items():
        point = pd.Timestamp(day), KEY
        current = marks.at[point, 'nominal_close_candidate_usd']
        if pd.isna(current):
            marks.at[point, 'nominal_close_candidate_usd'] = close
            marks.at[point, 'quote_status'] = 'issuer_confirmed_split_valuation_only'
            marks.at[point, 'basis_failure'] = False
            valuation.add((date.fromisoformat(day), KEY))
        else:
            assert abs(current - close) <= .01
    assert (DAY, KEY) in valuation
    fix = old._replace(split_ratio=2., basis_failure=False, event_status='issuer_confirmed_integer_split',
                       event_evidence=ISSUER + ' | ' + OCC)
    events = {**events, DAY: {**events[DAY], KEY: fix}}
    tradable = trade - valuation
    return (marks, events, signals, clocks, releases, cta, halts, tradable, universe, files), {
        'key': KEY, 'ex_date': str(DAY), 'whole_share_ratio': [2, 1], 'close_before_usd': '126.16',
        'close_at_split_usd': '63.91', 'valuation_only_sessions': sorted(str(day) for day, _ in valuation),
        'original_trade_keys_removed_for_valuation_only': len(trade & valuation),
        'sources': [ISSUER, OCC, QUOTE_CHECK],
        'inputs': [receipt, file_info(MANIFEST), file_info(Path(__file__))],
    }

"""Repeat frozen S04 stocks study with the one source-supported Fortive event."""

from datetime import date
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import dynamic_cushion_stocks as base
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = base.OUT / 'fortive'
PLAN = OUT / 'protocol.json'
NOTICE = OUT / 'issuer_notice.html'
CONSENSUS = ROOT / 'data/release_v1/dividends/paydates_consensus.csv'


def main():
    extension = load_json(PLAN)
    protocol = ROOT / extension['base_protocol']
    base_output = base.OUT
    base_load = base.load_market
    rule = {**load_json(protocol), **extension}
    terms = extension['terms']
    notice = NOTICE.read_text(encoding='utf-8')
    assert all(token in notice for token in ('$0.07 per share of its common stock', 'March 27, 2020',
                                              'February 28, 2020', 'Released January 28, 2020'))
    rows = pd.read_csv(CONSENSUS, dtype=str)
    found = rows.loc[rows.provider_symbol.eq(terms['ticker']) & rows.ex_date.eq(terms['ex_date'])].iloc[0]
    assert found.digrin_pay_dates == found.dividendhistory_pay_dates == terms['pay_date']
    witnesses = [ROOT / found.digrin_source_file, ROOT / found.dividendhistory_source_file]
    assert [file_info(path)['sha256'] for path in witnesses] == [found.digrin_sha256, found.dividendhistory_sha256]
    ex, pay = (date.fromisoformat(terms[key]) for key in ('ex_date', 'pay_date'))
    key = terms['security_id']

    def with_fortive(settings):
        market, input_hashes, code_hashes = base_load(settings)
        before = market.actions[ex][key]
        assert before.cash_failure and not before.basis_failure and before.split_ratio == 1 and before.cash_usd == 0
        assert ex in market.prices and key in market.prices[ex] and ex not in market.rosters
        known = before._replace(cash_failure=False, cash_usd=terms['amount_usd'], payable_on=pd.Timestamp(pay),
                                event_evidence=terms['issuer_notice'], event_status='fortive_confirmed_issuer_dividend')
        actions = {**market.actions, ex: {**market.actions[ex], key: known}}
        release = next(day for day in market.dates if day > pay)
        releases = {**market.distribution_release, (ex, key): release}
        return (replace(market, actions=actions, distribution_release=releases),
                [*input_hashes, *[file_info(path) for path in (protocol, NOTICE, CONSENSUS, *witnesses)]],
                [*code_hashes, file_info(Path(__file__))])

    def extended_rule(path):
        return rule if path == PLAN else load_json(path)

    with patch.object(base, 'OUT', OUT), patch.object(base, 'PROTOCOL', PLAN), \
            patch.object(base, 'load_json', extended_rule), patch.object(base, 'load_market', with_fortive):
        base.main()
    for name, column in (('daily.csv', 'date'), ('orders.csv', 'signal_date'), ('fills.csv', 'execution_date')):
        original = pd.read_csv(base_output / name, dtype=str)
        extended = pd.read_csv(OUT / name, dtype=str)
        pd.testing.assert_frame_equal(original.loc[original[column].lt(terms['ex_date'])].reset_index(drop=True),
                                      extended.loc[extended[column].lt(terms['ex_date'])].reset_index(drop=True))
    print('Verified prior marks, submitted orders and fills exactly match base run', flush=True)


if __name__ == '__main__':
    main()

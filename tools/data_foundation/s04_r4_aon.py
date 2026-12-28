"""Apply the dated AON cash correction and diagnose the duplicate return factor."""

from datetime import date
from pathlib import Path

import pandas as pd

from tools.data_foundation import s04_close_replay as control
from tools.data_foundation import s02_panel as s02
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


SOURCE = ROOT / 'research/stages/s04/evidence_r3/cash/aon_2018_dividend_correction.json'
OUT = ROOT / 'research/stages/s04/evidence_r4/aon'
VENDOR = ROOT / s02.ARCHIVE
D = control.D


def apply_aon(marks, actions, clocks, decisions):
    terms = load_json(SOURCE)
    key = terms['security_id']
    canceled = date.fromisoformat(terms['superseded_archive_ex_date'])
    effective = date.fromisoformat(terms['effective_ex_date'])
    pay = pd.Timestamp(terms['pay_date'])
    revised_at = pd.Timestamp(terms['correction_published_at_utc'])
    assert canceled < effective < pay.date()
    assert revised_at < clocks[canceled] < decisions[canceled].signal_at_utc.min()
    assert pd.Timestamp(terms['affected_monthly_signal_at_utc']) == decisions[canceled].signal_at_utc.min()
    before = actions[canceled][key]
    actual = actions[effective][key]
    amount = D(terms['cash_usd_per_share'])
    assert before.source_symbol == actual.source_symbol == terms['symbol']
    assert before.event_type == actual.event_type == 'dividends'
    assert before.cash_failure and not actual.cash_failure
    assert before.event_status == 'unresolved_cash_amount_or_payment'
    assert D(str(before.cash_usd)) == 0 and D(str(actual.cash_usd)) == amount
    assert before.split_ratio == actual.split_ratio == 1 and not before.basis_failure and not actual.basis_failure
    assert actual.payable_on == pay
    for day, expected in ((canceled, True), (effective, False)):
        row = marks.loc[(pd.Timestamp(day), key)]
        assert bool(row.cash_failure) == expected and not row.basis_failure
        assert row.nominal_close_candidate_usd > 0 and row.share_factor_from_anchor == 1
    del actions[canceled][key]
    marks.loc[(pd.Timestamp(canceled), key), 'cash_failure'] = False
    actions[effective][key] = actual._replace(
        event_status='confirmed_revised_nominal_cash_from_issuer',
        event_evidence=terms['official_correction_url'],
        cash_source_grade='issuer_revised_record_and_t2_verified',
    )
    check = check_cash_path(key, canceled, effective, pay.date(), amount, actions)
    return {'canceled_ex_date': canceled.isoformat(), 'actual_ex_date': effective.isoformat(),
            'held_example': check, 'nominal_prices_changed': 0, 'input': file_info(SOURCE)}


def check_cash_path(key, canceled, effective, pay, amount, actions):
    ledger = control.ledger
    book = ledger.Ledger([ledger.Instrument(key, key)], cash='20000',
                         data_mode=ledger.DataMode.SYNTHETIC)
    purchase = canceled.replace(day=30)
    initial = control.quote('143.39', purchase, ledger.Phase.OPEN, 'conditional prior nominal mark')
    book.apply(ledger.SetMark(event_id='aon-example-mark', when=initial.observed_at,
                              evidence=initial.evidence, instrument_id=key, price=initial))
    price = control.quote('143.39', purchase, ledger.Phase.TRADE, 'conditional prior nominal mark', fill=True)
    book.apply(ledger.Trade(event_id='aon-example-buy', when=ledger.Moment(purchase, ledger.Phase.TRADE),
                           evidence=price.evidence, instrument_id=key, quantity='100', price=price))
    available = book.state.cash
    shares = {key: D(100)}
    payments, audited = {}, {}
    assert control.post_events(book, canceled, actions[canceled], payments, shares, audited) is None
    assert not book.state.receivables and book.state.cash == available
    assert control.post_events(book, effective, actions[effective], payments, shares, audited) is None
    claim = f'{key}:{effective}'
    assert audited == {claim: 100 * amount} and payments == {claim: pay}
    assert book.state.receivables[claim].amount == 100 * amount and book.state.cash == available
    when = ledger.Moment(pay, ledger.Phase.PAYMENT)
    book.apply(ledger.PayClaim(event_id='aon-example-pay', when=when,
                             evidence=ledger.Evidence(ledger.EvidenceStatus.SYNTHETIC,
                                                      'modeled issuer payable date', when),
                             claim_id=claim))
    assert book.state.cash == available + 100 * amount and not book.state.receivables
    assert book.state.positions[key] == D(100)
    return {'shares': 100, 'old_date_right_usd': '0.00', 'actual_date_right_usd': str(100 * amount),
            'cash_before_pay_usd': str(available), 'cash_after_pay_usd': str(book.state.cash),
            'modeled_pay_date': pay.isoformat()}


def analytical_check():
    """Recover the pre-jump basis for relative-return inputs, leaving frozen releases intact."""
    terms = load_json(SOURCE)
    days = ['2018-07-30', terms['superseded_archive_ex_date'], '2018-08-08', terms['effective_ex_date']]
    stamps = list(map(pd.Timestamp, days))
    bars = pd.read_parquet(VENDOR, columns=['date', 'ticker', 'close', 'adj_close', 'source', 'dividends', 'stock_splits'],
                           filters=[('ticker', '==', terms['symbol']), ('date', 'in', stamps)]).set_index('date')
    bars = bars.loc[stamps]
    assert bars.index.is_unique and bars.source.nunique() == 1 and bars.source.iloc[0] == 'yahoo'
    assert bars.stock_splits.eq(0).all() and bars.close.gt(0).all() and bars.adj_close.gt(0).all()
    before, old_day, pre_ex, revised_day = bars.itertuples()
    amount = float(terms['cash_usd_per_share'])
    assert [row.dividends for row in (before, old_day, pre_ex, revised_day)] == [0, amount, 0, amount]
    k = (old_day.adj_close / old_day.close) / (before.adj_close / before.close)
    actual_ratio = (revised_day.adj_close / revised_day.close) / (pre_ex.adj_close / pre_ex.close)
    implied_canceled = before.close * (1 - 1 / k)
    implied_actual = pre_ex.close * (1 - 1 / actual_ratio)
    assert abs(implied_canceled - amount) < 0.01
    assert abs(implied_actual - amount) < 0.00001
    original_return = old_day.adj_close / before.adj_close - 1
    corrected_return = old_day.adj_close / (before.adj_close * k) - 1
    assert abs(corrected_return - (old_day.close / before.close - 1)) < 1e-12
    result = {'id': 'aon-canceled-ex-date-analytical-sensitivity', 'security_id': terms['security_id'],
              'only_apply_to_exact_archive_alias': terms['symbol'], 'canceled_ex_date': days[1],
              'before_ex_multiply_price_level_by': k, 'original_return_bps': 10000 * original_return,
              'implied_canceled_cash_usd': implied_canceled, 'implied_actual_cash_usd': implied_actual,
              'corrected_return_bps': 10000 * corrected_return, 'removed_effect_bps':
              10000 * (original_return - corrected_return), 'confirmed_ex_date_ratio_preserved': actual_ratio,
              'diagnostic_rows': bars.reset_index().assign(date=days).to_dict('records'),
              'requires_rebuild_of_overlapping_features': True, 'changes_to_frozen_release': 0,
              'inputs': [file_info(VENDOR), file_info(SOURCE)], 'code': file_info(Path(__file__))}
    OUT.mkdir(parents=True, exist_ok=True)
    save_json(OUT / 'analytical_check.json', result)
    return result


if __name__ == '__main__':
    print(analytical_check()['removed_effect_bps'])

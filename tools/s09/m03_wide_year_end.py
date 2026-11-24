"""Extend the conditional M03 development replay with documented year-end rights."""

from argparse import ArgumentParser
from datetime import date, datetime
import gzip
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.s09 import fortive_vontier_replay as issuer
from tools.s09 import m03_rollins as rollins
from tools.s09 import m03_wide_development as development
from tools.s09 import pvh_date_sensitivity as sources
from tools.stage_close.s03 import ROOT, file_info, load_json


OUT = development.OUT / 'year_end.json.gz'
SUMMARY = development.OUT / 'year_end_summary.json'
DD_EX = date(2020, 11, 27)
DD_PRIMARY = 'https://www.sec.gov/ixviewer/ix.html?doc=%2FArchives%2Fedgar%2Fdata%2F1666700%2F000166670020000053%2Fdd-20200930.htm'
DD_RELEASE = 'https://www.prnewswire.com/news-releases/dupont-declare-regular-quarterly-dividend-on-common-stock-301151728.html'
HCA_PRIMARY = 'https://www.sec.gov/Archives/edgar/data/860730/000119312520112965/d921064d8k.htm'
ROL_RELEASE_ID = 'US.CIK0000084839.COMMON'
ROL_CASH_RIGHT = 'ROL-CIL-2020'
MARK = development.gate.replay.joint.MARK


def archive_matches(path, registry):
    receipt = file_info(path)
    assert registry[receipt['path']] == receipt
    return receipt


def validated_nasdaq_marks(sessions):
    manifest = load_json(issuer.PFE_PRICE_INPUTS[0])
    registry = {receipt['path']: receipt for rows in manifest.values() if isinstance(rows, list)
                for receipt in rows if isinstance(receipt, dict) and 'path' in receipt}
    result = {}
    for key, path, price in zip((issuer.PFE, issuer.VTRS), issuer.PFE_PRICE_INPUTS[1:], (36.04, 16.34), strict=True):
        archive_matches(path, registry)
        data = load_json(path)['data']['tradesTable']['rows']
        closes = {datetime.strptime(row['date'], '%m/%d/%Y').date(): float(row['close'].strip('$').replace(',', ''))
                  for row in data if row['close']}
        assert closes[issuer.PFIZER_EX_DATE] == price
        result[key] = {session: closes[session] for session in sessions if session >= issuer.PFIZER_EX_DATE}
    return result


def verified_rollins_marks(marks, sessions):
    date_before = max(day for day in sessions if day < issuer.ROL_SPLIT)
    frame = pd.read_parquet(sources.DAILY_PANEL, columns=['date', 'close_provider', 'source_split_normalization_factor'],
                            filters=[('source_symbol', '=', 'ROL'), ('security_id', '=', ROL_RELEASE_ID),
                                     ('date', '>=', str(date_before)), ('date', '<=', str(sessions[-1]))])
    panel = frame.set_index('date', verify_integrity=True)
    assert round(float(panel.at[str(date_before), 'close_provider']) * 1.5, 2) == marks.at[
        (pd.Timestamp(date_before), issuer.ROL), MARK]
    assert panel.loc[str(issuer.ROL_SPLIT):].source_split_normalization_factor.eq(1).all()
    result = {day: round(float(panel.at[str(day), 'close_provider']), 2)
              for day in sessions if day >= issuer.ROL_SPLIT}
    assert result[issuer.ROL_SPLIT] == 36.67
    return result


def insert_holding_marks(marks, quotes, trade_keys):
    updates = {}
    for key, values in quotes.items():
        for day, price in values.items():
            date_key = (pd.Timestamp(day), key)
            if date_key in marks.index and pd.notna(marks.at[date_key, MARK]):
                assert abs(marks.at[date_key, MARK] - price) < .011
                continue
            assert price > 0 and (day, key) not in trade_keys
            updates[date_key] = price
    result = marks.reindex(marks.index.union(pd.MultiIndex.from_tuples(updates, names=marks.index.names))).copy()
    for key, price in updates.items():
        result.at[key, MARK] = price
        result.at[key, 'quote_status'] = 'supplemental_nominal_valuation_only'
    return result.sort_index(), frozenset((day.date(), key) for day, key in updates)


def confirmed_cash(events, consensus, ticker, key, ex_date, payable, amount, announcement):
    old = events[ex_date][key]
    assert old.cash_failure and not old.basis_failure and not old.cash_usd and pd.isna(old.payable_on)
    match, = consensus.loc[consensus.provider_symbol.eq(ticker) & consensus.ex_date.eq(str(ex_date))].to_dict('records')
    assert match['digrin_pay_dates'] == match['dividendhistory_pay_dates'] == str(payable)
    files = [file_info(ROOT / match[f'{vendor}_source_file']) for vendor in ('digrin', 'dividendhistory')]
    assert [row['sha256'] for row in files] == [match['digrin_sha256'], match['dividendhistory_sha256']]
    events[ex_date] = {**events[ex_date], key: old._replace(
        cash_failure=False, cash_usd=amount, payable_on=pd.Timestamp(payable),
        event_status=f'{ticker.lower()}_issuer_cash_amount', event_evidence=announcement,
    )}
    return {'ticker': ticker, 'ex_date': str(ex_date), 'payable': str(payable), 'nominal_usd': amount,
            'issuer': announcement, 'date_receipts': files}


def extend(tape):
    from tools.s09 import s04_economic_rights as rights

    marks, events, signals, clocks, releases, tape_quotes, halts, trades, universe, files = tape
    sessions = sorted(clocks)
    published = load_json(issuer.RESULT)
    registry = {row['path']: row for row in [*published['inputs'], *published['code']]}
    inputs = [archive_matches(path, registry) for path in
              (*issuer.PFE_PRICE_INPUTS, sources.DAILY_PANEL, sources.CONSENSUS, Path(issuer.__file__))]
    pfe = published['pfizer_event']
    assert (pfe['effective_for_regular_way'], pfe['parent'], pfe['child'], pfe['published_approximate_ratio']) == (
        str(issuer.PFIZER_EX_DATE), issuer.PFE, issuer.VTRS, .124079)
    assert pfe['cash_in_lieu_amount'] is None and pfe['cash_in_lieu_credit_date'] is None
    assert all(issuer.VTRS not in set(frame.security_id) for frame in signals.values())

    actions = dict(events)
    pfe_day = issuer.PFIZER_EX_DATE
    old = actions[pfe_day][issuer.PFE]
    assert old.basis_failure and old.event_status == 'unresolved_basis_distribution_or_multiple_actions'
    actions[pfe_day] = {key: item for key, item in actions[pfe_day].items() if key != issuer.PFE}
    quote_book = validated_nasdaq_marks(sessions)
    quote_book[issuer.ROL] = verified_rollins_marks(marks, sessions)
    marks, valuation_only = insert_holding_marks(marks, quote_book, trades)

    rol_day = issuer.ROL_SPLIT
    unit_terms = published['year_end_events']['rollins_split']
    assert (unit_terms['effective_for_trading'], unit_terms['ratio'], unit_terms['issuer'], unit_terms['occ']) == (
        str(rol_day), [3, 2], issuer.ROL_NOTICE, issuer.ROL_OCC)
    old = actions[rol_day][issuer.ROL]
    assert old.basis_failure and old.event_status == 'unresolved_basis_distribution_or_multiple_actions'
    actions[rol_day] = {**actions[rol_day], issuer.ROL: old._replace(
        split_ratio=1.5, basis_failure=False, cash_failure=False,
        event_status='rol_whole_split_with_cash_in_lieu_right', event_evidence=issuer.ROL_NOTICE + ' | ' + issuer.ROL_OCC,
    )}

    consensus = pd.read_csv(sources.CONSENSUS, dtype=str)
    assert issuer.DD_CASH_NOTICE in published['supplemental_events']['confirmed_cash_sources']
    dd = confirmed_cash(actions, consensus, 'DD', issuer.DD, DD_EX, date(2020, 12, 15), .30, DD_PRIMARY)
    dd['issuer_contemporaneous_release'] = DD_RELEASE
    assert published['year_end_events']['zbh_december_right_payable_after_horizon'] == issuer.ZBH_NOTICE
    last_event = issuer.YEAR_END_EVENT
    zbh = confirmed_cash(actions, consensus, 'ZBH', sources.ZBH, last_event, date(2021, 1, 29), .24, issuer.ZBH_NOTICE)
    assert published['year_end_events']['hca_no_dividend_2020_q2_q4'] == issuer.HCA_NOTICE
    hca = actions[last_event][issuer.HCA]
    assert hca.cash_failure and not hca.basis_failure and hca.event_type == 'dividends' and not hca.cash_usd
    actions[last_event] = {key: item for key, item in actions[last_event].items() if key != issuer.HCA}

    rights_tape = rights.RightsTape(
        spin_offs={(pfe_day, issuer.PFE): rights.SpinOff(issuer.VTRS, 124079, 1000000)},
        valuation_only=valuation_only, split_fractions={(rol_day, issuer.ROL): ROL_CASH_RIGHT},
    )
    evidence = {
        'sources': [file_info(issuer.RESULT), *inputs],
        'PFE_VTRS': {**pfe, 'parent_retained': True, 'entitlement_at': 'after regular-way Close on 2020-11-16',
                    'initial_parent_close_usd': 36.04, 'initial_child_close_usd': 16.34,
                    'delivery_and_cash_in_lieu_credit': 'unobserved; units retained as blocked valuation rights'},
        'ROL_split': {**unit_terms, 'fractional_units': 'blocked cash-in-lieu right marked against the stock Close',
                      'cash_in_lieu_amount': None, 'cash_in_lieu_credit_date': None, 'initial_close_usd': 36.67},
        'cash': [dd, zbh],
        'HCA_unconfirmed_vendor_cash_removed': {'issuer_suspension': HCA_PRIMARY},
        'valuation_only': {key: sum(other == key for _, other in valuation_only) for key in quote_book},
    }
    amended = (marks, actions, signals, clocks, releases, tape_quotes, halts, trades, universe, files)
    return rights_tape.prepare(amended), rights_tape, evidence


def compare_prior(prior, current):
    for label, old in prior['pvh_cases'].items():
        new = current['pvh_cases'][label]
        assert new['common_marks'] >= old['common_marks']
        for method, before in old['methods'].items():
            after = new['methods'][method]
            fields = ('orders_common', 'fills_common', 'daily_common')
            cutoff = before['daily_common'][-1]['date']
            for field in fields:
                order_date = (lambda row: row['date']) if field == 'daily_common' else (lambda row: row[0])
                assert before[field] == [row for row in after[field] if order_date(row) <= cutoff], (label, method, field)
    return True


def run():
    from tools.s09 import s04_economic_rights as rights

    prior = json.loads(gzip.decompress(rollins.OUT.read_bytes()))
    apply_rollins = rollins.overlay(development.actions.apply)
    evaluate_native = development.evaluate
    rights_by_tape = {}

    def apply_year_end(*args, **kwargs):
        tape, evidence = apply_rollins(*args, **kwargs)
        corrected, rights_tape, late_evidence = extend(tape)
        rights_by_tape[id(corrected)] = rights_tape
        return corrected, {**evidence, 'year_end': late_evidence}

    def evaluate_year_end(tape, *args, **kwargs):
        with rights_by_tape[id(tape)].adapt():
            return evaluate_native(tape, *args, **kwargs)

    with patch.object(development.actions, 'apply', apply_year_end), patch.object(development, 'evaluate', evaluate_year_end):
        result = development.run()
    result = json.loads(json.dumps(result, ensure_ascii=False, allow_nan=False))
    result['prior_2020_prefix_exact'] = compare_prior(prior, result)
    result['year_end_sources'] = [file_info(path) for path in
                                  (rollins.OUT, Path(rollins.__file__), Path(rights.__file__), Path(__file__))]
    return result


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    result = run()
    payload = (json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n').encode()
    result['pvh_cases'] = {
        name: {**case, 'methods': {
            method: {key: value for key, value in row.items()
                     if key not in {'daily_common', 'orders_common', 'fills_common', 'decisions'}}
            for method, row in case['methods'].items()
        }}
        for name, case in result['pvh_cases'].items()
    }
    result['full_result'] = OUT.name
    summary = json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + '\n'
    if args.check:
        assert gzip.decompress(OUT.read_bytes()) == payload
        assert SUMMARY.read_text(encoding='utf-8') == summary
        print('PASS: M03 year-end replay and exact prior prefix')
    else:
        OUT.write_bytes(gzip.compress(payload, mtime=0))
        SUMMARY.write_text(summary, encoding='utf-8')


if __name__ == '__main__':
    main()

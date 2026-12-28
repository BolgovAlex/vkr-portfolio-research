"""Run the original broad development entry through the first unresolved S04 holding."""

import argparse
from datetime import date
from decimal import Decimal as D, localcontext
import json
from pathlib import Path
from unittest.mock import patch

import pandas as pd

from tools.data_foundation import s04_long_3bp as long_baseline
from tools.s09 import conditional_path_2020 as s09
from tools.s09 import released_2020_crosscheck as released
from tools.s09.wide_2020_first_trade import ledger_hash
from tools.stage_close.s03 import ROOT, file_info, load_json

OUT = ROOT / 'research/completion/m03_wide_development/long_entry.json'
CFO_PROVENANCE = ROOT / 'research/data_foundation/s03/provenance_development.parquet'
START = date(2017, 3, 31)
END = date(2019, 4, 1)
MIN_WIDTH = 200
WARMUP = 253
POLICY = 'equal_weight_wide_probe'
# The issuer sources adjudicate the local, unresolved cash terms.
ISSUER_CONFIRMED_TERMS = [
    {
        "security_id": "CUSIP.46625H100",
        "ex_date": "2017-04-04",
        "amount": "0.50",
        "pay_date": "2017-04-30",
        "issuer_notice": "https://www.jpmorganchase.com/ir/news/2017/common-stock-dividend-032117",
        "issuer_ex_date": "https://jpmorganchaseco.gcs-web.com/ir/shareholder-information/dividend-history/",
        "ticker": "JPM",
        "declared_date": "2017-03-21",
        "record_date": "2017-04-06"
    },
    {
        "security_id": "CUSIP.574599106",
        "ex_date": "2017-04-12",
        "amount": "0.10",
        "pay_date": "2017-05-08",
        "issuer_notice": "https://investor.masco.com/stock-info/dividend-history/default.aspx?languageid=1",
        "archive_ex_date": "https://www.slickcharts.com/symbol/MAS/dividend",
        "record_date": "2017-04-17",
        "declared_date": "2017-03-24",
        "ticker": "MAS",
        "source_assessment": "Issuer payment date resolves the May 8 versus May 15 archive disagreement."
    },
    {
        "security_id": "CUSIP.G7S00T104",
        "ex_date": "2017-04-19",
        "amount": "0.345",
        "pay_date": "2017-05-05",
        "issuer_notice": "https://investors.pentair.com/static-files/eadd7420-e911-4828-8cbb-a631ca85e3c6",
        "issuer_ex_date": "https://investors.pentair.com/stock-information/dividends",
        "record_date": "2017-04-21",
        "declared_date": "2017-02-21",
        "ticker": "PNR",
        "source_assessment": "Form 10-Q supplies the original nominal amount; the history identifies the ex-date."
    },
    {
        "security_id": "CUSIP.59156R108",
        "ex_date": "2017-05-04",
        "amount": "0.40",
        "pay_date": "2017-06-13",
        "issuer_notice": "https://www.sec.gov/Archives/edgar/data/1099219/000093783418000052/R32.htm",
        "archive_ex_date": "data/release_v1/dividends/paydates_consensus.csv",
        "record_date": "2017-05-08",
        "declared_date": "2017-04-25",
        "ticker": "MET"
    }
]

PVH_SENSITIVITY_TERMS = {
    "security_id": "CUSIP.693656100",
    "ex_date": "2017-05-16",
    "amount": "0.0375",
    "pay_date": "2017-06-20",
    "issuer_notice": "https://www.sec.gov/Archives/edgar/data/78239/000007823917000037/a10q2q2017.htm",
    "archive_ex_date": "https://www.dividendmax.com/united-states/nyse/personal-goods/pvh-corp/dividends",
    "alternate_vendor": "https://www.topdivs.com/stocks/pvh",
    "record_date": "2017-05-18",
    "declared_date": "2017-05-01",
    "source_assessment": "Issuer Form 10-Q corroborates quarterly amount only; exact dates come from vendor archives. Sensitivity only.",
    "ticker": "PVH"
}


def stage_inputs():
    observed = load_json(long_baseline.PROTOCOL)
    plan = load_json(ROOT / observed['base_protocol'])
    prior, terms = long_baseline.prior, long_baseline.terms
    inputs = prior.load_r4_inputs()
    exit_rows = load_json(prior.exit_check.OUT)['sale_references']
    assert prior.exit_check.verified_exits(inputs, plan) == exit_rows
    references = {(date.fromisoformat(row['date']), prior.aph.SECURITY): row for row in exit_rows}
    for path, count in [(terms.early.TERMS, 5), (terms.TERMS, 9), (terms.ALTRIA, 1), (terms.AGILENT, 1)]:
        assert terms.r3.apply_cash(inputs[1], path) == {'added': count}
    inputs = prior.with_liquidations(inputs, references)
    marks, events, signals, clocks, *rest = inputs
    signals = {day: frame for day, frame in signals.items() if START <= day < END
               and pd.Timestamp(frame.next_scheduled_session.iloc[0]).date() <= END}
    assert min(signals) == START
    clocks = {day: stamp for day, stamp in clocks.items() if START <= day <= END}
    return plan, (marks, events, signals, clocks, *rest)


def nominations(signals):
    calendar = pd.read_csv(s09.s06_scenarios.CALENDAR,
                           usecols=['date', 'daily_bar_available_at_utc'], parse_dates=['date']).set_index('date')
    calendar['daily_bar_available_at_utc'] = pd.to_datetime(calendar.daily_bar_available_at_utc, utc=True, format='mixed')
    bounds = [('signal_date', '>=', pd.Timestamp(START)), ('signal_date', '<', pd.Timestamp(END))]
    admissions = pd.read_parquet(released.ADMISSIONS, filters=bounds)
    admissions = admissions.merge(pd.read_parquet(released.WINDOWS, filters=bounds),
                                  on=['signal_date', 'security_id', 'provider_ticker'], validate='one_to_one')
    first = calendar.loc[:pd.Timestamp(START)].tail(WARMUP).index[0]
    bars = pd.read_parquet(released.BARS, filters=[('session_date', '>=', first),
                                                   ('session_date', '<=', pd.Timestamp(END))])
    cfo = pd.read_parquet(CFO_PROVENANCE, filters=[('signal_date', '>=', START.isoformat()),
                                                  ('signal_date', '<', END.isoformat())])
    eligible = {}
    coverage = {}
    cfo_metric = 'reported_operating_cashflow_total_to_assets_end'
    for day, signal in signals.items():
        names, prices = released.month_inputs(signal, pd.Timestamp(day), WARMUP, admissions, bars, calendar)
        complete = set(prices.columns[prices.notna().all()])
        priced = signal[['security_id', 'close_nominal_candidate_usd']].merge(names, on='security_id', validate='one_to_one')
        priced = priced.loc[priced.provider_ticker.isin(complete) & priced.close_nominal_candidate_usd.gt(0)]
        cfo_known = cfo.loc[cfo.signal_date.eq(day.isoformat()) & cfo[cfo_metric].notna()]
        ids = tuple(sorted(priced.security_id))
        cfo_ids = tuple(sorted(set(ids) & set(cfo_known.security_id)))
        day_str = day.isoformat()
        coverage[day_str] = {'candidates_price_only': len(ids), 'candidates_also_with_cfo': len(cfo_ids)}
        assert len(ids) >= MIN_WIDTH, (day, len(ids))
        eligible[day] = ids
    return eligible, coverage


def execute(inputs, plan, targets, *, mutation=None):
    def proposed(day):
        ids = targets[day]
        return dict.fromkeys(ids, D(plan['risky_weight']) / len(ids))

    def batch(snapshot, signal, nav, cash, policy, settings, fee, *, round_limits):
        assert round_limits and policy == POLICY
        day = signal.signal_date.iloc[0].date()
        held = {key: qty for key, qty in snapshot.positions.items() if qty}
        marks = {key: snapshot.marks[key].value for key in held}
        references = {row.security_id: D(str(row.close_nominal_candidate_usd)) for row in signal.itertuples()}
        return s09.nominal_orders(proposed(day), {**references, **marks}, held, nav, cash, fee,
                                  D(settings['limit_band']))

    def independent(case, settings, signal, held, closing, nav, cash, funds, fee):
        day = signal.signal_date.iloc[0].date()
        references = {row.security_id: D(str(row.close_nominal_candidate_usd)) for row in signal.itertuples()}
        return s09.independent_orders(proposed(day), {**references, **closing}, held, nav, cash, fee,
                                      D(settings['limit_band']))

    with localcontext() as context:
        context.prec = 40
        with patch.object(s09.ENGINE, 'order_batch', batch):
            trace = s09.ENGINE.replay(plan, inputs, start=START, policy=POLICY,
                                      bps=plan['commission_bps_per_side'], mutation=mutation)
        with patch.object(s09.VERIFIER, 'recalculate_orders', independent):
            audit, daily = s09.VERIFIER.reconcile({'name': POLICY}, plan, inputs, trace, {}, mutation=mutation)
    return trace, audit


def trace_receipt(trace, audit):
    summary, decisions, fills, marks = trace
    return {
        'last_mark': summary['last_completed_session'],
        'marks': summary['daily_marks'],
        'decisions': summary['decisions'],
        'fills': summary['fills'],
        'maximum_independent_nav_error_usd': audit['maximum_nav_error_usd'],
        'first_unresolved': summary['unknown'],
        'trace_hashes': {'decisions': ledger_hash(decisions), 'fills': ledger_hash(fills), 'marks': ledger_hash(marks)},
    }


def issue_evidence(inputs, trace):
    issue = trace[0]['unknown']
    if not issue:
        return None
    day, key = date.fromisoformat(issue['day']), issue['key']
    index = (pd.Timestamp(day), key)
    mark = inputs[0].loc[index] if index in inputs[0].index else None
    event = inputs[1].get(day, {}).get(key)
    value = None if mark is None or pd.isna(mark.nominal_close_candidate_usd) else str(mark.nominal_close_candidate_usd)
    return {
        'ticker': event.source_symbol if event is not None else None,
        'mark_usd': value,
        'mark_status': mark.quote_status if mark is not None else None,
        'previous_cash_source_grade': event.cash_source_grade if event is not None else None,
        'first_fill_for_issue': next((row for row in trace[2] if row[1] == key), None),
    }


def reviewed_overlay(inputs, trace, terms, *, event_status):
    ex, key = date.fromisoformat(terms['ex_date']), terms['security_id']
    issue = trace[0]['unknown']
    assert (issue['day'], issue['key']) == (terms['ex_date'], key)
    original = inputs[1][ex][key]
    assert original.cash_failure and not original.basis_failure and original.split_ratio == 1
    assert original.source_symbol == terms['ticker']
    assert terms['declared_date'] < terms['ex_date'] <= terms['record_date'] <= terms['pay_date']
    event = original._replace(cash_failure=False, cash_usd=float(terms['amount']),
                              payable_on=pd.Timestamp(terms['pay_date']), event_evidence=terms['issuer_notice'],
                              event_status=event_status)
    marks, events, *rest = inputs
    return marks, {**events, ex: {**events[ex], key: event}}, *rest


def run():
    base, inputs = stage_inputs()
    targets, coverage = nominations(inputs[2])
    plan = {**base, 'first_session': START.isoformat(), 'last_session': END.isoformat(),
            'last_signal': max(inputs[2]).isoformat(), 'commission_bps_per_side': '3'}
    trace, audit = execute(inputs, plan, targets)
    baseline = {**trace_receipt(trace, audit), 'issue_evidence': issue_evidence(inputs, trace)}
    mutation = trace[2][0][:2]
    changed, _ = execute(inputs, plan, targets, mutation=mutation)
    for index in (1, 2, 3):
        assert [row for row in trace[index] if row[0] < mutation[0]] == [
            row for row in changed[index] if row[0] < mutation[0]]
    assert [row for row in trace[2] if row[0] == mutation[0]] != [
        row for row in changed[2] if row[0] == mutation[0]]

    checkpoints = []
    for terms in ISSUER_CONFIRMED_TERMS:
        prior_mark = trace[0]['last_completed_session']
        prior_issue = {key: value for key, value in trace[0]['unknown'].items() if key != 'state_at_stop'}
        evidence = issue_evidence(inputs, trace)
        inputs = reviewed_overlay(inputs, trace, terms, event_status='issuer_dividend_evidenced')
        updated, audit = execute(inputs, plan, targets)
        ex = date.fromisoformat(terms['ex_date'])
        for index in (1, 2, 3):
            assert [row for row in trace[index] if row[0] < ex] == [row for row in updated[index] if row[0] < ex]
        checkpoints.append({
            'terms': terms, 'first_issue_before_overlay': prior_issue,
            'issue_evidence_before_overlay': evidence, 'unchanged_prefix_through': prior_mark,
            **trace_receipt(updated, audit), 'next_issue_evidence': issue_evidence(inputs, updated),
        })
        trace = updated

    vendor_terms = PVH_SENSITIVITY_TERMS
    sensitivity_inputs = reviewed_overlay(inputs, trace, vendor_terms, event_status='vendor_date_sensitivity')
    sensitivity, sensitivity_audit = execute(sensitivity_inputs, plan, targets)
    ex = date.fromisoformat(vendor_terms['ex_date'])
    for index in (1, 2, 3):
        assert [row for row in trace[index] if row[0] < ex] == [
            row for row in sensitivity[index] if row[0] < ex]

    parent_report = ROOT / 'research/stages/s04/long_3bp/result.json'
    saved = load_json(parent_report)
    for receipt in saved['inputs']:
        assert file_info(ROOT / receipt['path']) == receipt
    files = [parent_report, released.ADMISSIONS, released.BARS, released.WINDOWS, released.MANIFEST,
             CFO_PROVENANCE, s09.s06_scenarios.CALENDAR,
             ROOT / 'data/release_v1/dividends/paydate_quarantine.csv',
             ROOT / 'data/release_v1/dividends/paydates_consensus.csv']
    code = [Path(__file__), Path(s09.__file__), Path(s09.ENGINE.__file__),
            Path(s09.VERIFIER.__file__), Path(released.__file__), ROOT / 'tools/s09/wide_2020_first_trade.py']
    return {
        'scope': 'Equal-weight S04 accounting entry probe. Common price-only nominations chosen at the signal. CFO intersection is diagnostic. No full-window backtest or comparison.',
        'start_signal': START, 'planned_last_session': END, 'nomination_width_threshold': MIN_WIDTH,
        'equity_target': base['risky_weight'], 'coverage': coverage, 'baseline': baseline,
        'changed_execution_quote': mutation, 'reviewed_checkpoint_limit': 5, 'checkpoints': checkpoints,
        'fifth_stop_sensitivity': {'terms': vendor_terms, **trace_receipt(sensitivity, sensitivity_audit),
                                   'next_issue_evidence': issue_evidence(sensitivity_inputs, sensitivity)},
        'inputs': [*saved['inputs'], *map(file_info, files)],
        'code': list(map(file_info, code)),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    payload = json.dumps(run(), indent=2, default=str, allow_nan=False) + '\n'
    if args.check:
        assert OUT.read_text() == payload, OUT
        print('PASS: long development entry probe reproduced')
    else:
        OUT.parent.mkdir(exist_ok=True)
        OUT.write_text(payload)


if __name__ == '__main__':
    main()

"""Extend the broad conditional S09 Close replay through the FTV separation."""

import argparse
from dataclasses import replace
from datetime import date, datetime
from itertools import product
from math import isclose
from types import SimpleNamespace
from unittest.mock import patch

import pandas as pd

from tools.s09 import dynamic_cushion_stocks as base
from tools.s09 import pvh_date_sensitivity as pvh
from tools.s09 import stock_spin_off_ledger as spin
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json

FTV = "CUSIP.34959J108"
VNT = "CUSIP.928881101"
EVENT = date(2020, 10, 9)
OUT = base.OUT / "vontier"
QUOTES = OUT / "vnt_candidate_quotes.csv"
RESULT = OUT / "replay.json"
ISSUER_NOTICE = ("https://investors.fortive.com/news-events/press-releases/detail/109/"
                 "fortive-announces-expected-completion-date-of-october-9-2020-for-spin-off-of-vontier")
FORM10 = "https://www.sec.gov/Archives/edgar/data/1786842/000119312520249546/d49928dex991.htm"
FORM8937 = ("https://d1io3yog0oux5.cloudfront.net/_9e83720912b2cac706416262579e9c94/"
            "fortive/db/1000/9306/file/Tax-Basis-Memo-and-Form-8937-VNT-Spin-Amended.pdf")
VNT_SOURCE = "https://uncoveringvalue.com/spinoffs/companies/vontier/"
LEN = "CUSIP.526057104"
LEN_DIVIDEND = date(2020, 10, 15)
LEN_NOTICE = "https://investors.lennar.com/press-releases/2020/10-01-2020-213115218"
NEE = "CUSIP.65339F101"
NEE_SPLIT = date(2020, 10, 27)
NEE_NOTICE = "https://www.sec.gov/Archives/edgar/data/753308/000075330820000165/nee8-kdated09x14x2020.htm"
NEE_CASH_NOTICE = "https://newsroom.nexteraenergy.com/2020-10-16-NextEra-Energy-board-declares-quarterly-dividend"
DD = "CUSIP.26614N102"
DD_CASH_NOTICE = ("https://www.investors.dupont.com/news-and-media/press-release-details/2020/"
                  "DuPont-Declare-Regular-Quarterly-Dividend-on-Common-Stock/default.aspx")
REALTY = "CUSIP.756109104"
REALTY_DIVIDEND = date(2020, 10, 30)
REALTY_NOTICE = "https://www.prnewswire.com/news-releases/604th-consecutive-common-stock-monthly-dividend-declared-by-realty-income-301153742.html"
ROL = "CUSIP.775711104"
ROL_DIVIDEND = date(2020, 11, 9)
ROL_SPLIT = date(2020, 12, 11)
ROL_OCC = "https://infomemo.theocc.com/infomemos?number=47856"
YEAR_END_EVENT = date(2020, 12, 24)
HCA = "CUSIP.40412C101"
HCA_NOTICE = "https://d18rn0p25nwr6d.cloudfront.net/CIK-0000860730/f6d377d5-5458-4955-beb4-c5ed6c598c45.pdf"
ZBH_NOTICE = "https://investor.zimmerbiomet.com/news-and-events/news/archive/12-16-2020-120133630"
ROL_NOTICE = ("https://www.rollins.com/investors/press-releases/detail/25/"
              "rollins-inc-announces-three-for-two-stock-split-regular-quarterly-and-special-cash-dividend")
FTV_DIVIDEND = date(2020, 11, 25)
FTV_NOTICE = ("https://investors.fortive.com/news-events/press-releases/detail/104/"
              "fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock")


def october_market(market, pvh_date):
    case = pvh.with_pvh_dividend(market, pvh_date)
    for ticker, key, event_date, payable, amount, _, issuer in pvh.OVERLAYS:
        case = pvh.resolve_cash_dividend(case, key, event_date, event_date, payable, amount, issuer,
                                         f"{ticker.lower()}_confirmed_issuer_dividend", "issuer_and_vendor_dates")
    case, ccl_marks = pvh.add_ccl_valuation(case)
    case = pvh.resolve_cash_dividend(case, pvh.LNC, pvh.OCTOBER, pvh.OCTOBER, date(2020, 11, 1), 0.40,
                                     pvh.LNC_ISSUER + " | " + pvh.LNC_DATES + " | " + pvh.DTC_OCTOBER,
                                     "lnc_secondary_dates_sensitivity", "sensitivity_only")
    case = pvh.resolve_cash_dividend(case, pvh.UDR, pvh.OCTOBER, pvh.OCTOBER, date(2020, 11, 2), 0.36,
                                     pvh.UDR_ISSUER + " | " + pvh.DTC_OCTOBER,
                                     "udr_issuer_and_dtc_holiday", "issuer_and_dtc_dates")
    return case, ccl_marks


def fortive_nominal_marks(days):
    frame = pd.read_parquet(
        pvh.DAILY_PANEL,
        columns=["date", "close_provider", "high_provider", "low_provider", "source_split_normalization_factor"],
        filters=[("source_symbol", "==", "FTV"), ("security_id", "==", "US.CIK0001659166.COMMON"),
                 ("date", ">=", str(EVENT)), ("date", "<=", str(days[-1]))],
    )
    prices = frame.set_index("date", verify_integrity=True)
    assert set(prices.index) == {str(day) for day in days}
    factor = prices.source_split_normalization_factor
    assert factor.sub(1.327).abs().max() < 1e-7
    midpoint = (prices.high_provider + prices.low_provider) * factor / 2
    assert round(float(midpoint.at[str(EVENT)]), 2) == 70.16
    marks = (prices.close_provider * factor).round(2)
    assert marks.at[str(EVENT)] == 69.82 and marks.gt(0).all()
    return {day: float(marks.at[str(day)]) for day in days}


def vontier_nominal_marks(days):
    quotes = pd.read_csv(QUOTES, dtype={"date": str}).set_index("date", verify_integrity=True)
    assert quotes.open_usd.between(quotes.low_usd, quotes.high_usd).all()
    assert quotes.close_usd.between(quotes.low_usd, quotes.high_usd).all()
    assert quotes.close_usd.gt(0).all() and quotes.provider_volume_shares.gt(0).all()
    assert quotes.at[str(EVENT), "close_usd"] == 28.28
    return {day: float(quotes.at[str(day), "close_usd"]) for day in days}


def add_separation(case, parent_marks, child_marks):
    old = case.actions[EVENT][FTV]
    assert old.basis_failure and old.event_status == "unresolved_basis_distribution_or_multiple_actions"
    assert old.cash_usd == 0 and (EVENT, FTV) not in case.distribution_release
    assert FTV not in case.prices[EVENT] and VNT not in case.prices[EVENT]
    assert all(VNT not in choices for _, _, baskets in case.rosters.values() for choices in baskets.values())
    actions = {**case.actions, EVENT: {key: row for key, row in case.actions[EVENT].items() if key != FTV}}
    prices = dict(case.prices)
    valuation_only = set()
    for day, parent in parent_marks.items():
        marks = dict(prices[day])
        if FTV in marks:
            assert abs(marks[FTV] - parent) < 0.011, (day, marks[FTV], parent)
        else:
            marks[FTV] = parent
            valuation_only.add((day, FTV))
        assert VNT not in marks
        marks[VNT] = child_marks[day]
        valuation_only.add((day, VNT))
        prices[day] = marks
    market = replace(case, actions=actions, prices=prices)
    return spin.StockSpinOffMarket(**vars(market), spin_offs={(EVENT, FTV): spin.SpinOff(VNT, 2, 5)},
                                    valuation_only=frozenset(valuation_only))


def without_ccl_execution(ccl_marks):
    execute = base.execute

    def gated(day, order, amounts, cash, quotes, current, mode, whole, fee_rate):
        if day in ccl_marks:
            quotes = {key: value for key, value in quotes.items() if key != pvh.CCL}
        return execute(day, order, amounts, cash, quotes, current, mode, whole, fee_rate)

    return patch.object(base, "execute", gated)


def cash_overlay(market, ticker, key, ex_date, payable, amount, notice, consensus):
    match, = consensus.loc[consensus.provider_symbol.eq(ticker) & consensus.ex_date.eq(str(ex_date))].to_dict("records")
    assert match["digrin_pay_dates"] == match["dividendhistory_pay_dates"] == str(payable)
    for vendor in ("digrin", "dividendhistory"):
        assert file_info(ROOT / match[f"{vendor}_source_file"])["sha256"] == match[f"{vendor}_sha256"]
    return pvh.resolve_cash_dividend(market, key, ex_date, ex_date, payable, amount, notice,
                                     f"{ticker.lower()}_confirmed_issuer_dividend", "issuer_and_vendor_dates")


def add_split(market, ticker, key, release_key, ex_date, ratio, ex_close, issuer):
    old = market.actions[ex_date][key]
    assert old.basis_failure and old.event_status == "unresolved_basis_distribution_or_multiple_actions"
    assert old.cash_usd == 0 and (ex_date, key) not in market.distribution_release
    quote_dates = [day for day in market.dates if day >= ex_date]
    previous_day = market.dates[market.dates.index(ex_date) - 1]
    columns = ["date", "close_provider", "source_split_normalization_factor"]
    panel = pd.read_parquet(
        pvh.DAILY_PANEL, columns=columns,
        filters=[("source_symbol", "==", ticker), ("security_id", "==", release_key),
                 ("date", ">=", str(previous_day)), ("date", "<=", str(quote_dates[-1]))],
    ).set_index("date", verify_integrity=True)
    before = round(float(panel.at[str(previous_day), "close_provider"] * ratio), 2)
    assert isclose(before, market.prices[previous_day][key], abs_tol=0.011)
    assert panel.loc[str(ex_date):].source_split_normalization_factor.eq(1).all()
    assert round(float(panel.at[str(ex_date), "close_provider"]), 2) == ex_close
    actions = dict(market.actions)
    actions[ex_date] = {**actions[ex_date], key: old._replace(
        split_ratio=ratio, cash_failure=False, basis_failure=False,
        event_status="issuer_confirmed_continuous_lot_split", event_evidence=issuer,
    )}
    prices = dict(market.prices)
    valuation_only = set(market.valuation_only)
    for day in quote_dates:
        value = round(float(panel.at[str(day), "close_provider"]), 2)
        assert value > 0
        if key in prices[day]:
            assert abs(prices[day][key] - value) < 0.011, (day, prices[day][key], value)
        else:
            prices[day] = {**prices[day], key: value}
            valuation_only.add((day, key))
    return replace(market, actions=actions, prices=prices, valuation_only=frozenset(valuation_only),
                   split_boundaries=market.split_boundaries | {(ex_date, key)})


def resolve_year_end_events(market, consensus):
    actions = {**market.actions, YEAR_END_EVENT: dict(market.actions[YEAR_END_EVENT])}
    hca = actions[YEAR_END_EVENT][HCA]
    assert hca.cash_failure and not hca.basis_failure and hca.cash_usd == 0 and hca.event_type == "dividends"
    assert (YEAR_END_EVENT, HCA) not in market.distribution_release
    del actions[YEAR_END_EVENT][HCA]
    zbh = actions[YEAR_END_EVENT][pvh.ZBH]
    assert zbh.cash_failure and not zbh.basis_failure and zbh.cash_usd == 0 and zbh.event_type == "dividends"
    match, = consensus.loc[consensus.provider_symbol.eq("ZBH")
                           & consensus.ex_date.eq(str(YEAR_END_EVENT))].to_dict("records")
    assert match["digrin_pay_dates"] == match["dividendhistory_pay_dates"] == "2021-01-29"
    for vendor in ("digrin", "dividendhistory"):
        assert file_info(ROOT / match[f"{vendor}_source_file"])["sha256"] == match[f"{vendor}_sha256"]
    calendar = pd.read_csv(base.joint.funds.CALENDAR, usecols=["date"], dtype=str).date
    release = date.fromisoformat(calendar.loc[calendar.gt("2021-01-29")].iloc[0])
    assert release == date(2021, 2, 1) and release > market.dates[-1]
    actions[YEAR_END_EVENT][pvh.ZBH] = zbh._replace(
        cash_usd=0.24, cash_failure=False, payable_on=pd.Timestamp("2021-01-29"),
        event_status="zbh_issuer_cash_claim_after_horizon", event_evidence=ZBH_NOTICE,
    )
    return replace(market, actions=actions, distribution_release={
        **market.distribution_release, (YEAR_END_EVENT, pvh.ZBH): release,
    })


NOV_START = date(2020, 11, 3)
NOV_MARKS = (
    ("AAPL", "CUSIP.037833100", "US.CIK0000320193.COMMON", date(2020, 11, 6), 0.205, date(2020, 11, 12),
     "https://www.apple.com/newsroom/2020/10/apple-reports-fourth-quarter-results/"),
    ("HOG", "CUSIP.412822108", "US.CIK0000793952.COMMON", date(2020, 12, 3), 0.02, date(2020, 12, 18),
     "https://investor.harley-davidson.com/news/news-details/2020/Harley-Davidson-Sharpens-Focus-And-Reignites-Culture-Delivers-Best-Third-Quarter-Net-Income-Since-2015/default.aspx"),
    ("HP", "CUSIP.423452101", "US.CIK0000046765.COMMON", date(2020, 11, 12), 0.25, date(2020, 12, 1),
     "https://www.sec.gov/Archives/edgar/data/46765/000004676520000025/hp-202009098xk.htm"),
    ("M", "CUSIP.55616P104", "US.CIK0000794367.COMMON", None, None, None, None),
)


def add_holding_marks(market):
    prices, actions = ({day: dict(entries) for day, entries in source.items()}
                       for source in (market.prices, market.actions))
    releases = dict(market.distribution_release)
    valuation_only = set(market.valuation_only)
    events = pd.read_csv(pvh.EVENTS, dtype=str)
    for ticker, key, release_key, ex_date, amount, payable, issuer in NOV_MARKS:
        columns = ["date", "close_nominal", "execution_admitted", "source_split_normalization_factor"]
        marks = pd.read_parquet(
            pvh.DAILY_PANEL, columns=columns,
            filters=[("source_symbol", "==", ticker), ("security_id", "==", release_key),
                     ("date", ">=", "2020-10-01"), ("date", "<=", str(market.dates[-1]))],
        ).set_index("date", verify_integrity=True)
        assert marks.execution_admitted.all() and marks.source_split_normalization_factor.eq(1).all()
        overlap = {day: values[key] for day, values in prices.items()
                   if date(2020, 10, 1) <= day < NOV_START and key in values}
        assert len(overlap) == 23
        assert all(round(float(marks.at[str(day), "close_nominal"]), 2) == value for day, value in overlap.items())
        recorded = events.loc[events.security_id.eq(release_key)
                              & events.event_date.between(str(NOV_START), str(market.dates[-1]))]
        if ex_date:
            row, = recorded.to_dict("records")
            assert (row["event_date"], row["payment_date"], float(row["nominal_amount"]), row["event_type"]) == (
                str(ex_date), str(payable), amount, "dividends")
            assert key not in actions[ex_date] and (ex_date, key) not in releases
            actions[ex_date][key] = SimpleNamespace(
                event_type="dividends", cash_usd=amount, split_ratio=1., basis_failure=False, cash_failure=False,
                event_status="issuer_confirmed_cash_on_carry", payable_on=pd.Timestamp(payable), event_evidence=issuer,
            )
            releases[ex_date, key] = next(day for day in market.dates if day > payable)
        else:
            assert recorded.empty
        for day in market.dates:
            if day >= NOV_START and key not in prices[day]:
                value = round(float(marks.at[str(day), "close_nominal"]), 2)
                assert value > 0
                if day in market.rosters:
                    assert all(key not in selected for selected in market.rosters[day][2].values())
                prices[day][key] = value
                valuation_only.add((day, key))
    return replace(market, prices=prices, actions=actions, distribution_release=releases,
                   valuation_only=frozenset(valuation_only))


PFE = "CUSIP.717081103"
VTRS = "CUSIP.92556V106"
PFIZER_EX_DATE = date(2020, 11, 17)
PFE_NOTICE = ("https://www.pfizer.com/news/press-release/"
              "press-release-detail/pfizer-completes-transaction-combine-its-upjohn-business")
PFE_DUE_BILLS = ("https://www.pfizer.com/news/press-release/"
                 "press-release-detail/pfizer-announces-details-when-issued-and-ex-distribution")
VALIDATED_PRICES = ROOT / "data/validated_pilot"
PFE_PRICE_INPUTS = [VALIDATED_PRICES / "manifest.json", *(
    VALIDATED_PRICES / "raw" / f"{ticker}_nasdaq_full.json" for ticker in ("PFE", "VTRS")
)]


def with_pfizer_distribution(market):
    old = market.actions[PFIZER_EX_DATE][PFE]
    assert old.basis_failure and old.event_status == "unresolved_basis_distribution_or_multiple_actions"
    assert old.cash_usd == 0 and (PFIZER_EX_DATE, PFE) not in market.distribution_release
    assert PFE not in market.prices[PFIZER_EX_DATE]
    assert all(VTRS not in choices for _, _, baskets in market.rosters.values() for choices in baskets.values())
    manifest = load_json(PFE_PRICE_INPUTS[0])
    receipts = {receipt["path"]: receipt for value in manifest.values() if isinstance(value, list)
                for receipt in value if isinstance(receipt, dict) and "path" in receipt}
    prices = dict(market.prices)
    valuation_only = set(market.valuation_only)
    for key, path, initial in zip((PFE, VTRS), PFE_PRICE_INPUTS[1:], (36.04, 16.34), strict=True):
        receipt = file_info(path)
        assert receipt == receipts[receipt["path"]]
        rows = load_json(path)["data"]["tradesTable"]["rows"]
        marks = {datetime.strptime(row["date"], "%m/%d/%Y").date(): float(row["close"].replace("$", "").replace(",", ""))
                 for row in rows if row["close"]}
        assert marks[PFIZER_EX_DATE] == initial
        for day in market.dates:
            if day >= PFIZER_EX_DATE:
                value = marks[day]
                assert value > 0
                if key in prices[day]:
                    assert abs(prices[day][key] - value) < 0.011, (day, key, prices[day][key], value)
                else:
                    prices[day] = {**prices[day], key: value}
                    valuation_only.add((day, key))
    actions = {**market.actions, PFIZER_EX_DATE: {
        key: row for key, row in market.actions[PFIZER_EX_DATE].items() if key != PFE
    }}
    return replace(market, prices=prices, actions=actions, valuation_only=frozenset(valuation_only),
                   spin_offs={**market.spin_offs, (PFIZER_EX_DATE, PFE): spin.SpinOff(VTRS, 124079, 1000000)})


def baseline_traces(market, ccl_marks, rule, stored):
    traces = {}
    with without_ccl_execution(ccl_marks):
        for mode, lag in product(rule["execution_modes"], rule["delay_sessions"]):
            pair, stats = pvh.collect_pair(market, rule, mode, lag)
            for row in stats:
                expected = stored[mode, lag, row["policy"]]
                for field in ("last_nav_usd", "goal_shortfall_usd", "maximum_common_close_loss_usd"):
                    assert abs(row[field] - expected[field]) < 1e-6
                assert row["paired_end"] == expected["paired_end"] == "2020-10-08"
                assert row["stop"] == expected["stop"]
            traces[mode, lag] = pair
    return traces


def run_pair(market, rule, mode, lag, baseline):
    traces = [spin.replay(market, rule, "all_fractional", lag, mode, dynamic) for dynamic in (False, True)]
    length = min(len(trace[0]) for trace in traces)
    results = []
    for dynamic, prior, trace in zip((False, True), baseline, traces, strict=True):
        daily, orders, fills, rejected, _ = trace
        pvh.check_prefix(prior, (daily[prior[0].columns], *trace[1:]), EVENT)
        assert all((when, key) not in market.valuation_only for _, when, key, *_ in fills)
        error = spin.reconcile(market, rule, lag, mode, trace)
        summary = base.summarize(trace, length, "all_fractional", mode, lag, dynamic, rule, error)
        common = daily.iloc[:length]
        if len(common) > len(prior[0]):
            entitlement = sum(quantity for _, when, key, quantity, *_ in fills if key == FTV and when < EVENT) * 0.4
            assert 0 < entitlement < 1
            summary["vnt_fractional_units"] = entitlement
            summary["first_vnt_reference_usd"] = entitlement * market.prices[EVENT][VNT]
        if len(common) and common.iloc[-1].date >= PFIZER_EX_DATE:
            summary["vtrs_entitlement_units"] = sum(
                quantity for _, when, key, quantity, *_ in fills if key == PFE and when < PFIZER_EX_DATE
            ) * 0.124079
        summary["last_cash_in_lieu_reference_mark_usd"] = float(common.iloc[-1].spin_off_cash_in_lieu_mark_usd)
        summary["last_locked_child_mark_usd"] = float(common.iloc[-1].spin_off_undelivered_equity_mark_usd)
        summary["maximum_common_close_loss_usd"] = float((rule["initial_usd"] - common.nav - common.paid).max())
        summary["ftv_orders_crossing_the_event"] = sum(
            signal < EVENT <= when and key == FTV for signal, when, key, *_ in orders
        )
        results.append(summary)
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Compare with the saved result without writing it")
    args = parser.parse_args()
    market, rule, _, _ = pvh.load_fortive()
    previous = load_json(pvh.OUT)
    for receipt in [*previous["inputs"], *previous["code"]]:
        assert file_info(ROOT / receipt["path"]) == receipt
    days = tuple(day for day in market.dates if day >= EVENT)
    parent_marks, child_marks = fortive_nominal_marks(days), vontier_nominal_marks(days)
    consensus = pd.read_csv(pvh.CONSENSUS, dtype=str)
    quarantine = pd.read_csv(pvh.QUARANTINE, dtype=str)
    cases = {}
    for label, ex_date in (("issuer_record_nyse_rule", pvh.RULE_DATE), ("vendor", pvh.VENDOR_DATE)):
        case, ccl_marks = october_market(market, ex_date)
        published = previous["cases"][label + "_with_ccl_valuation_and_october_events"]["results"]
        expected = {(row["execution"], row["lag"], row["policy"]): row for row in published}
        baseline = baseline_traces(case, ccl_marks, rule, expected)
        extended = add_separation(case, parent_marks, child_marks)
        extended = cash_overlay(extended, "LEN", LEN, LEN_DIVIDEND, date(2020, 10, 30), 0.25, LEN_NOTICE, consensus)
        extended = add_split(extended, "NEE", NEE, "US.CIK0000753308.COMMON",
                             NEE_SPLIT, 4., 75.78, NEE_NOTICE)
        extended = add_holding_marks(extended)
        extended = cash_overlay(extended, "O", REALTY, REALTY_DIVIDEND, date(2020, 11, 13), 0.234,
                                REALTY_NOTICE, consensus)
        extended = cash_overlay(extended, "ROL", ROL, ROL_DIVIDEND, date(2020, 12, 10), 0.21,
                                ROL_NOTICE, quarantine)
        extended = cash_overlay(extended, "FTV", FTV, FTV_DIVIDEND, date(2020, 12, 28), 0.07, FTV_NOTICE, consensus)
        extended = with_pfizer_distribution(extended)
        extended = cash_overlay(extended, "NEE", NEE, date(2020, 11, 25), date(2020, 12, 15), 0.35,
                                NEE_CASH_NOTICE, consensus)
        extended = cash_overlay(extended, "DD", DD, date(2020, 11, 27), date(2020, 12, 15), 0.30,
                                DD_CASH_NOTICE, consensus)
        extended = add_split(extended, "ROL", ROL, "US.CIK0000084839.COMMON",
                             ROL_SPLIT, 1.5, 36.67, ROL_NOTICE + " | " + ROL_OCC)
        extended = resolve_year_end_events(extended, consensus)
        cases[label] = []
        with without_ccl_execution(ccl_marks):
            for mode, lag in product(rule["execution_modes"], rule["delay_sessions"]):
                cases[label].extend(run_pair(extended, rule, mode, lag, baseline[mode, lag]))
        print(label, sorted({(row["paired_end"], str(row["stop"])) for row in cases[label]}), flush=True)
    result = {
        "scope": "Conditional historical replay at Close. Unresolved cash in lieu marked, unavailable for spending.",
        "prior_experiment": file_info(pvh.OUT),
        "event": {"effective": str(EVENT), "parent": FTV, "child": VNT, "units": [2, 5],
                  "sources": [pvh.FORTIVE_SEPARATION, ISSUER_NOTICE, FORM10, FORM8937],
                  "cash_in_lieu_amount": None, "cash_in_lieu_credit_date": None},
        "pfizer_event": {"effective_for_regular_way": str(PFIZER_EX_DATE), "parent": PFE, "child": VTRS,
                          "published_approximate_ratio": 0.124079, "later_exact_ratio": 0.1240788849,
                          "sources": [PFE_NOTICE, PFE_DUE_BILLS, "https://infomemo.theocc.com/infomemos?number=47861"],
                          "cash_in_lieu_amount": None, "cash_in_lieu_credit_date": None},
        "year_end_events": {"hca_no_dividend_2020_q2_q4": HCA_NOTICE,
                            "zbh_december_right_payable_after_horizon": ZBH_NOTICE,
                            "rollins_split": {"effective_for_trading": str(ROL_SPLIT), "ratio": [3, 2],
                                              "issuer": ROL_NOTICE, "occ": ROL_OCC,
                                              "fractional_units": "continuous-lot sensitivity"}},
        "supplemental_events": {
            "confirmed_cash_sources": [LEN_NOTICE, REALTY_NOTICE, ROL_NOTICE, NEE_CASH_NOTICE, DD_CASH_NOTICE, FTV_NOTICE],
            "restored_holding_sources": [issuer for *_, issuer in NOV_MARKS if issuer],
            "nee_split_source": NEE_NOTICE,
        },
        "valuation": {"vnt_quote_source": VNT_SOURCE, "execution_allowed_from_supplemental_marks": False,
                      "first_ftv_close": parent_marks[EVENT], "first_vnt_close": child_marks[EVENT]},
        "inputs": [file_info(path) for path in (QUOTES, pvh.DAILY_PANEL, pvh.EVENTS, pvh.CONSENSUS, pvh.QUARANTINE, *PFE_PRICE_INPUTS)],
        "code": [file_info(ROOT / relative) for relative in (
            "tools/s09/fortive_vontier_replay.py", "tools/s09/stock_spin_off_ledger.py")],
        "cases": cases,
    }
    if args.check:
        assert result == load_json(RESULT)
    else:
        save_json(RESULT, result)


if __name__ == "__main__":
    main()

"""Compare the two documented PVH ex-date interpretations in the S09 2020 replay."""

from dataclasses import replace
from datetime import date
from itertools import product
from unittest.mock import patch

import pandas as pd

from tools.s09 import dynamic_cushion_stocks as base
from tools.s09 import dynamic_cushion_stocks_fortive as fortive
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json

PVH = "CUSIP.693656100"
VENDOR_DATE = date(2020, 3, 19)
RULE_DATE = date(2020, 3, 3)
PAYABLE = date(2020, 3, 31)
VENDOR_CAPTURE = ROOT / "data/release_v1/dividends/raw/digrin_PVH.html"
QUARANTINE = ROOT / "data/release_v1/dividends/paydate_quarantine.csv"
ISSUER = "https://www.sec.gov/Archives/edgar/data/78239/000007823920000061/pvh-20200503.htm"
NYSE = "https://www.nyse.com/publicdocs/nyse/regulation/nyse/NYSE_Rules.pdf"
ZBH = "CUSIP.98956P102"
ZBH_EX_DATE = date(2020, 3, 26)
ZBH_PAYABLE = date(2020, 4, 30)
ZBH_NOTICE = "https://investor.zimmerbiomet.com/tools/viewpdf.aspx?page=%7BA8FBEB92-30F7-49DF-870E-A8043238D767%7D"
RJF = "CUSIP.754730109"
RJF_EX_DATE = date(2020, 3, 31)
RJF_PAYABLE = date(2020, 4, 15)
RJF_NOTICE = "https://www.sec.gov/Archives/edgar/data/720005/000072000520000017/rjf8-kshareholdermeeti.htm"
CONSENSUS = ROOT / "data/release_v1/dividends/paydates_consensus.csv"
OVERLAYS = (
    ("ZBH", ZBH, ZBH_EX_DATE, ZBH_PAYABLE, 0.24, date(2020, 3, 27), ZBH_NOTICE),
    ("RJF", RJF, RJF_EX_DATE, RJF_PAYABLE, 0.37, date(2020, 4, 1), RJF_NOTICE),
    ("FTV", "CUSIP.34959J108", date(2020, 5, 28), date(2020, 6, 26), 0.07, date(2020, 5, 29),
     "https://investors.fortive.com/news-events/press-releases/detail/126/fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock"),
    ("ZBH", ZBH, date(2020, 6, 26), date(2020, 7, 31), 0.24, date(2020, 6, 29),
     "https://investor.zimmerbiomet.com/tools/viewpdf.aspx?page=%7B520B37B3-F004-4E90-841F-3B1B42B827E3%7D"),
    ("RJF", RJF, date(2020, 6, 30), date(2020, 7, 15), 0.37, date(2020, 7, 1),
     "https://www.sec.gov/Archives/edgar/data/720005/000072000520000032/exhibit992rjfreleasema.htm"),
    ("ROL", "CUSIP.775711104", date(2020, 8, 7), date(2020, 9, 10), 0.08, date(2020, 8, 10),
     "https://www.rollins.com/investors/financial-information/sec-filings/content/0001171200-20-000501/i20440_rol-10q.htm"),
    ("FTV", "CUSIP.34959J108", date(2020, 8, 27), date(2020, 9, 25), 0.07, date(2020, 8, 28),
     "https://investors.fortive.com/news-events/press-releases/detail/115/fortive-declares-regular-quarterly-dividend-on-its-common-stock-and-its-preferred-stock"),
    ("ZBH", ZBH, date(2020, 9, 29), date(2020, 10, 30), 0.24, date(2020, 9, 30),
     "https://investor.zimmerbiomet.com/news-and-events/news/archive/09-10-2020-213022249"),
    ("RJF", RJF, date(2020, 9, 30), date(2020, 10, 15), 0.37, date(2020, 10, 1),
     "https://www.sec.gov/Archives/edgar/data/720005/000072000520000048/ex991rjfrelease2020aug.htm"),
)
OUT = base.OUT / "pvh_date_sensitivity.json"
CCL = "CUSIP.143658300"
CCL_RELEASE_ID = "US.CIK0000815097.COMMON"
CCL_MARK_START = date(2020, 6, 2)
OCTOBER = date(2020, 10, 8)
LNC = "CUSIP.534187109"
UDR = "CUSIP.902653104"
LNC_ISSUER = "https://www.sec.gov/Archives/edgar/data/59558/000005955820000051/lnc-20200930x10q.htm"
LNC_DATES = "https://use-ny-p1-a2-rs.kineticpanel.net/symbol/nyse-lnc/historical/dividends/"
UDR_ISSUER = "https://www.sec.gov/Archives/edgar/data/74208/000007420820000090/udr-20201029ex991128500.pdf"
DTC_OCTOBER = "https://www.dtcc.com/-/media/Files/pdf/2020/9/25/14015-20.pdf"
CCL_IDENTITY = "https://www.sec.gov/Archives/edgar/data/815097/000142284921000130/SEC13G_Filing.htm"
FORTIVE_SEPARATION = "https://www.sec.gov/Archives/edgar/data/1659166/000119312520268470/d35176d8k.htm"
DAILY_PANEL = ROOT / "data/release_v1/prices/daily_panel.parquet"
EVENTS = ROOT / "data/release_v1/prices/events.csv.gz"


def load_fortive():
    loaded = []

    def capture_market():
        rule = base.load_json(base.PROTOCOL)
        market, inputs, code = base.load_market(rule)
        loaded.append((market, rule, inputs, code))

    # Keep the official Fortive input/evidence checks and use its market without
    # writing to the previous experiment's output directory.
    with patch.object(base, "main", capture_market):
        fortive.main()
    market, rule, inputs, code = loaded[0]
    original = load_json(fortive.OUT / "result.json")
    assert inputs == original["inputs"] and code == original["code"]
    for receipt in original["outputs"]:
        assert file_info(ROOT / receipt["path"]) == receipt
    return market, rule, inputs, code


def resolve_cash_dividend(market, key, observed, ex_date, payable, amount, evidence, status, grade):
    old = market.actions[observed][key]
    assert old.cash_failure and not old.basis_failure and old.split_ratio == 1
    assert old.cash_usd == 0 and pd.isna(old.payable_on)
    assert (observed, key) not in market.distribution_release
    assert key not in market.actions[ex_date] or observed == ex_date
    assert market.prices[ex_date][key] > 0
    actions = {**market.actions, observed: dict(market.actions[observed])}
    del actions[observed][key]
    actions[ex_date] = {**actions[ex_date], key: old._replace(
        date=pd.Timestamp(ex_date), cash_usd=amount, cash_failure=False,
        payable_on=pd.Timestamp(payable), event_evidence=evidence,
        event_status=status, cash_source_grade=grade,
    )}
    release = next(day for day in market.dates if day > payable)
    return replace(market, actions=actions, distribution_release={
        **market.distribution_release, (ex_date, key): release,
    })


def with_pvh_dividend(market, ex_date):
    assert [day for day, rows in market.actions.items() if PVH in rows] == [VENDOR_DATE]
    basis = "standard NYSE rule: " + NYSE if ex_date == RULE_DATE else "Digrin snapshot"
    return resolve_cash_dividend(market, PVH, VENDOR_DATE, ex_date, PAYABLE, 0.0375,
                                 ISSUER + " | " + basis, "pvh_ex_date_sensitivity", "sensitivity_only")


def add_ccl_valuation(market):
    """Restore missing valuation rows without changing the set of tradable keys."""
    origin, through = market.dates[0], market.dates[-1]
    panel = pd.read_parquet(
        DAILY_PANEL,
        columns=["date", "close_nominal", "execution_admitted", "source_split_normalization_factor"],
        filters=[("security_id", "==", CCL_RELEASE_ID), ("source_symbol", "==", "CCL"),
                 ("date", ">=", str(origin)), ("date", "<=", str(through))],
    )
    events = pd.read_csv(EVENTS, usecols=["security_id", "event_date"], dtype=str)
    assert not (events.security_id.eq(CCL_RELEASE_ID)
                & events.event_date.between(str(CCL_MARK_START), str(through))).any()
    marks = panel.set_index("date", verify_integrity=True)
    assert marks.execution_admitted.all() and marks.source_split_normalization_factor.eq(1).all()
    overlap = {day: market.prices[day][CCL] for day in market.dates if day < CCL_MARK_START and CCL in market.prices[day]}
    assert len(overlap) == 105
    assert all(round(float(marks.at[str(day), "close_nominal"]), 2) == value for day, value in overlap.items())
    assert round(float(marks.at[str(CCL_MARK_START), "close_nominal"]), 2) == 16.87
    missing = [day for day in market.dates if day >= CCL_MARK_START and CCL not in market.prices[day]]
    assert missing and missing[0] == CCL_MARK_START
    assert all(CCL not in market.actions[day] and (day, CCL) not in market.volume for day in missing)
    assert all(CCL not in roster for day in missing if day in market.rosters
               for roster in market.rosters[day][2].values())
    restored = {day: round(float(marks.at[str(day), "close_nominal"]), 2) for day in missing}
    assert all(value > 0 for value in restored.values())
    return replace(market, prices={**market.prices, **{
        day: {**market.prices[day], CCL: value} for day, value in restored.items()
    }}), restored


def check_prefix(baseline, variant, before):
    for row_index, timestamp_column in ((1, 0), (2, 1), (3, 1)):
        assert ([row for row in baseline[row_index] if row[timestamp_column] < before]
                == [row for row in variant[row_index] if row[timestamp_column] < before])
    left, right = baseline[0], variant[0]
    pd.testing.assert_frame_equal(left.loc[left.date.lt(before)], right.loc[right.date.lt(before)])


def collect_pair(market, rule, mode, lag, basket="all_fractional"):
    traces = [base.replay(market, rule, basket, lag, mode, dynamic) for dynamic in (False, True)]
    length = min(len(trace[0]) for trace in traces)
    results = []
    for dynamic, trace in zip((False, True), traces, strict=True):
        error = base.reconcile(market, rule, lag, mode, trace)
        summary = base.summarize(trace, length, basket, mode, lag, dynamic, rule, error)
        daily, orders, fills, _, _ = trace
        common = daily.iloc[:length]
        loss = rule["initial_usd"] - common.nav - common.paid
        summary["maximum_common_close_loss_usd"] = float(loss.max())
        summary["maximum_common_close_loss_date"] = str(common.loc[loss.idxmax(), "date"])
        summary["common_floor_breach_closes"] = int(loss.gt(rule["annual_loss_limit_usd"]).sum())
        summary["pvh_order_trace_2020_03_18_19"] = [
            [str(signal), str(when), key, quantity, limit]
            for signal, when, key, quantity, limit in orders
            if key == PVH and signal == date(2020, 3, 18) and when == VENDOR_DATE
        ]
        summary["pvh_fills_2020_03_19"] = [
            [str(signal), str(when), key, quantity, price, fee]
            for signal, when, key, quantity, price, fee in fills if key == PVH and when == VENDOR_DATE
        ]
        results.append(summary)
    return traces, results


def main():
    market, rule, inputs, code = load_fortive()
    quarantine = pd.read_csv(QUARANTINE, dtype=str)
    row, = quarantine.loc[quarantine.provider_symbol.eq("PVH") & quarantine.ex_date.eq(str(VENDOR_DATE))].to_dict("records")
    assert file_info(VENDOR_CAPTURE)["sha256"] == row["digrin_sha256"]
    assert row["digrin_pay_dates"] == str(PAYABLE)
    capture = VENDOR_CAPTURE.read_text(encoding="utf-8")
    assert all(item in capture for item in ("2020-03-19", "2020-03-31", "0.0375 USD"))
    consensus = pd.read_csv(CONSENSUS, dtype=str)
    witnesses = []
    for ticker, _, ex_date, payable, _, _, _ in OVERLAYS:
        match, = consensus.loc[consensus.provider_symbol.eq(ticker) & consensus.ex_date.eq(str(ex_date))].to_dict("records")
        assert match["digrin_pay_dates"] == match["dividendhistory_pay_dates"] == str(payable)
        for vendor in ("digrin", "dividendhistory"):
            witness = ROOT / match[f"{vendor}_source_file"]
            assert file_info(witness)["sha256"] == match[f"{vendor}_sha256"]
            witnesses.append(witness)

    cases = {}
    prior = {}
    configurations = [("strict", None, 0)]
    for count in range(len(OVERLAYS) + 1):
        suffix = f"_with_{count}_verified_cash_events" if count else ""
        configurations.extend((label + suffix, ex_date, count) for label, ex_date in
                              (("issuer_record_nyse_rule", RULE_DATE), ("vendor", VENDOR_DATE)))
    for label, ex_date, count in configurations:
        case = with_pvh_dividend(market, ex_date) if ex_date else market
        for ticker, key, event_date, payable, amount, _, issuer in OVERLAYS[:count]:
            case = resolve_cash_dividend(case, key, event_date, event_date, payable, amount, issuer,
                                         f"{ticker.lower()}_confirmed_issuer_dividend", "issuer_and_vendor_dates")
        results = []
        for mode, lag in product(rule["execution_modes"], rule["delay_sessions"]):
            traces, stats = collect_pair(case, rule, mode, lag)
            if ex_date:
                base_key = (ex_date, count - 1) if count else (None, 0)
                before = OVERLAYS[count - 1][2] if count else ex_date
                for baseline, trace, stat in zip(prior[(*base_key, mode, lag)], traces, stats, strict=True):
                    check_prefix(baseline, trace, before)
                    stat["pvh_dividend_accrual_usd"] = 0.0375 * sum(
                        quantity for _, when, key, quantity, *_ in trace[2] if key == PVH and when < ex_date
                    )
            else:
                assert all(trace[-1]["unknown_events"].keys() == {PVH}
                           and trace[-1]["date"] == str(VENDOR_DATE) for trace in traces)
            prior[ex_date, count, mode, lag] = traces
            results.extend(stats)
        cases[label] = {"assumed_ex_date": str(ex_date) if ex_date else None,
                        "confirmed_cash_overlays": [overlay[0] for overlay in OVERLAYS[:count]], "results": results}
        print(label, sorted({row["paired_end"] for row in results}),
              sorted({str(row["stop"]) for row in results}), flush=True)

    october_witnesses = []
    for ticker, vendor in (("LNC", "dividendhistory"), ("UDR", "digrin")):
        match, = quarantine.loc[quarantine.provider_symbol.eq(ticker) & quarantine.ex_date.eq(str(OCTOBER))].to_dict("records")
        witness = ROOT / match[f"{vendor}_source_file"]
        assert file_info(witness)["sha256"] == match[f"{vendor}_sha256"]
        assert match[f"{vendor}_pay_dates"] == ("2020-11-01" if ticker == "LNC" else "2020-11-02")
        october_witnesses.append(witness)

    ccl_restored = {}
    for label, ex_date in (("issuer_record_nyse_rule", RULE_DATE), ("vendor", VENDOR_DATE)):
        count = len(OVERLAYS)
        case = with_pvh_dividend(market, ex_date)
        for ticker, key, event_date, payable, amount, _, issuer in OVERLAYS:
            case = resolve_cash_dividend(case, key, event_date, event_date, payable, amount, issuer,
                                         f"{ticker.lower()}_confirmed_issuer_dividend", "issuer_and_vendor_dates")
        case, ccl_restored = add_ccl_valuation(case)
        execute = base.execute

        def without_new_trade_prices(day, order, amounts, cash, quotes, market, mode, whole, fee_rate):
            if day in ccl_restored:
                quotes = {key: value for key, value in quotes.items() if key != CCL}
            return execute(day, order, amounts, cash, quotes, market, mode, whole, fee_rate)

        previous = {(mode, lag): prior[ex_date, count, mode, lag]
                    for mode, lag in product(rule["execution_modes"], rule["delay_sessions"])}
        for october_events in (False, True):
            if october_events:
                case = resolve_cash_dividend(case, LNC, OCTOBER, OCTOBER, date(2020, 11, 1), 0.40,
                                             LNC_ISSUER + " | " + LNC_DATES + " | " + DTC_OCTOBER,
                                             "lnc_secondary_dates_sensitivity", "sensitivity_only")
                case = resolve_cash_dividend(case, UDR, OCTOBER, OCTOBER, date(2020, 11, 2), 0.36,
                                             UDR_ISSUER + " | " + DTC_OCTOBER,
                                             "udr_issuer_and_dtc_holiday", "issuer_and_dtc_dates")
            results = []
            with patch.object(base, "execute", without_new_trade_prices):
                for mode, lag in product(rule["execution_modes"], rule["delay_sessions"]):
                    traces, stats = collect_pair(case, rule, mode, lag)
                    for baseline, trace in zip(previous[mode, lag], traces, strict=True):
                        check_prefix(baseline, trace, OCTOBER if october_events else CCL_MARK_START)
                        assert all(key != CCL or day not in ccl_restored for _, day, key, *_ in trace[2])
                    previous[mode, lag] = traces
                    results.extend(stats)
            case_name = label + "_with_ccl_valuation" + ("_and_october_events" if october_events else "")
            cases[case_name] = {"assumed_ex_date": str(ex_date), "ccl_valuation_only": True,
                                "october_cash_assumptions": october_events, "results": results}
            print(case_name, sorted({row["paired_end"] for row in results}),
                  sorted({str(row["stop"]) for row in results}), flush=True)

    year_controls = []
    for basket, mode, lag in product(("identifier_30", "low_volatility_20"),
                                     rule["execution_modes"], rule["delay_sessions"]):
        _, results = collect_pair(market, rule, mode, lag, basket)
        year_controls.extend(results)

    saved = load_json(fortive.OUT / "result.json")["summary"]
    strict_results = [*cases["strict"]["results"], *year_controls]
    saved_keyed = {(row["basket"], row["execution"], row["lag"], row["policy"]): row for row in saved}
    assert len(strict_results) == len(saved_keyed) == 24
    maximum_difference = 0.
    for row in strict_results:
        stored = saved_keyed[row["basket"], row["execution"], row["lag"], row["policy"]]
        for key, expected in stored.items():
            if isinstance(expected, (int, float)) and not isinstance(expected, bool):
                maximum_difference = max(maximum_difference, abs(row[key] - expected))
                assert abs(row[key] - expected) < 1e-6, (key, row[key], expected)
            else:
                assert row[key] == expected, (key, row[key], expected)

    save_json(OUT, {
        "base": "a9fb83d17089554d701ec3c3ab2f560dc4c4a904",
        "scope": "Development. One historical 252-session origin, conditional nominal Close, same policies and inputs.",
        "case_definition": "Compare two PVH entitlement dates, then add issuer-verified cash events one at a time. "
                           "Stop at the next unresolved event or mark.",
        "reference": {"security_id": PVH, "amount_usd": 0.0375, "issuer_record_date": "2020-03-04",
                      "payable": str(PAYABLE), "issuer": ISSUER, "nyse_rule": NYSE,
                      "quarantine_row": row, "modeled_cash_release": "2020-04-01"},
        "risk_definition": "Terminal loss is initial capital minus terminal NAV and paid withdrawals. "
                           "Path loss is measured on common observed closes. Partial paths do not enter annual risk.",
        "overlays": [{"ticker": ticker, "security_id": key, "ex_date": str(day), "amount_usd": amount,
                      "record_date": str(record), "payable": str(payable), "issuer": issuer}
                     for ticker, key, day, payable, amount, record, issuer in OVERLAYS],
        "inputs": [*inputs, *[file_info(path) for path in dict.fromkeys((QUARANTINE, VENDOR_CAPTURE, CONSENSUS, *witnesses, *october_witnesses))]],
        "ccl_valuation": {
            "security_id": CCL, "release_security_id": CCL_RELEASE_ID, "trade_eligible": False,
            "marks_usd": {str(day): value for day, value in ccl_restored.items()},
            "date_price_crosscheck": "https://www.schwab.wallst.com/ser/perfMonitor/public/dmFetch.asp?doctag=SERP_C_952_20210602&feed=7276&pageID=C",
            "identity": CCL_IDENTITY, "matched_prior_closes": 105,
            "no_second_dividend": "https://www.sec.gov/Archives/edgar/data/815097/000081509721000027/ccl-20201130.htm",
        },
        "october": {
            "ex_date": str(OCTOBER), "record_date": "2020-10-12", "settlement_calendar": DTC_OCTOBER,
            "lnc": {"amount_usd": 0.40, "payable": "2020-11-01", "status": "secondary_dates_sensitivity",
                    "issuer": LNC_ISSUER, "secondary_dates": LNC_DATES},
            "udr": {"amount_usd": 0.36, "payable": "2020-11-02", "issuer": UDR_ISSUER},
        },
        "remaining_event": {
            "date": "2020-10-09", "parent": "CUSIP.34959J108", "distributed_ticker": "VNT",
            "shares_per_parent_share": 0.4, "fractional_distribution": "cash in lieu, cash amount/date not resolved",
            "source": FORTIVE_SEPARATION,
        },
        "fortive_reproduction": {"branches": len(strict_results), "maximum_numeric_summary_difference": maximum_difference},
        "unchanged_2020_controls": year_controls,
        "code": [*code, file_info(ROOT / "tools/s09/pvh_date_sensitivity.py")],
        "cases": cases,
    })


if __name__ == "__main__":
    main()

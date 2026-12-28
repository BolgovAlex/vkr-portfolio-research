"""Build the S04 round-three dividend overlay from saved issuer evidence."""

import argparse
from bisect import bisect_left, bisect_right
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from decimal import Decimal
from pathlib import Path

import pandas as pd
import requests

from tools.data_foundation import s04_replay_continuity as r2
from tools.stage_close.s03 import ROOT, file_info, load_json, save_json


OUT = ROOT / "research/stages/s04/evidence_r3/cash"
PUBLISHER = OUT / "publisher_tables.csv"
Q4 = OUT / "publisher_feeds.csv"
TARGETED = OUT / "stop_terms.csv"
OUTPUT = OUT / "cash_overlay.csv"
CALENDAR = ROOT / "research/stages/s04/next/daily_calendar.csv"
R2_OVERLAY = r2.OUT / "cash_overlay.csv"
R2_REPLAY = r2.OUT / "replay.json"
FIRST_DATE = "2010-07-01"
END_DATE = "2021-12-31"
T2_START = "2017-09-05"
Q4_HOSTS = {
    "AAP": "ir.advanceautoparts.com",
    "APH": "investors.amphenol.com",
    "BAX": "investor.baxter.com",
    "BBY": "investors.bestbuy.com",
    "JNJ": "www.investor.jnj.com",
}
SOURCE_COLUMNS = [
    "symbol", "source_ex_date", "record_date", "pay_date", "declared_date",
    "source_amount_usd", "payment_type", "source_url",
]
TERMS_COLUMNS = [
    "date", "security_id", "symbol", "pay_date", "amount_usd", "source_url",
    "evidence_grade", "record_date", "additional_source_url",
]
KEY = ["date", "security_id"]

BAX_2011 = "https://www.sec.gov/Archives/edgar/data/10456/000119312512075661/R21.htm"
BAX_2013 = "https://www.sec.gov/Archives/edgar/data/10456/000119312514061654/d596470d10k.htm"
BAX_2015 = "https://www.sec.gov/Archives/edgar/data/10456/000119312516479471/R20.htm"
BAX_2017 = "https://s22.q4cdn.com/911189824/files/doc_financials/annual_reports/2017/Baxter-10-K-final.pdf"
APH_2012 = "https://www.sec.gov/Archives/edgar/data/820313/000110465912069534/a12-24312_1ex99d1.htm"
APH_2014 = "https://www.sec.gov/Archives/edgar/data/820313/000110465915012575/a14-25561_110k.htm"
APH_2021 = "https://www.sec.gov/Archives/edgar/data/820313/000155837022000961/aph-20211231x10k.htm"
APH_2024 = "https://investors.amphenol.com/news-and-events/news-details/2024/Amphenol-Corporation-Announces-Two-for-One-Stock-Split/default.aspx"
BBY_2012 = "https://www.sec.gov/Archives/edgar/data/764478/000076447812000062/exhibit9962112.htm"
BBY_2015 = "https://www.sec.gov/Archives/edgar/data/764478/000076447815000014/bby-2015x10k.htm"
BBY_2015_SPECIAL = "https://www.sec.gov/Archives/edgar/data/764478/000076447815000010/exhibit993315.htm"
FEED_CALIBRATION = {
    ("AAP", "2020-06-18"): ({"0.25"}, "2020-07-03"),
    ("APH", "2016-03-11"): ({"0.035"}, "2016-04-06"),
    ("APH", "2021-03-22"): ({"0.0725"}, "2021-04-14"),
    ("BAX", "2014-06-04"): ({"0.2825"}, "2014-07-01"),
    ("BAX", "2015-09-02"): ({"0.115"}, "2015-10-01"),
    ("BBY", "2015-03-20"): ({"0.2269", "0.5031"}, "2015-04-14"),
    ("BBY", "2016-03-15"): ({"0.28", "0.45"}, "2016-04-07"),
    ("JNJ", "2016-02-19"): ({"0.75"}, "2016-03-08"),
}


def read_csv(path):
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def fetch_issuer_feed(issuer):
    symbol, host = issuer
    url = f"https://{host}/feed/StockQuote.svc/GetDividendList?exchange=XNYS&symbol={symbol}&pageSize=-1"
    response = requests.get(url, timeout=25)
    response.raise_for_status()
    records = response.json(parse_float=Decimal)["GetDividendListResult"]
    rows = []
    for record in records:
        if record["Currency"] != "USD":
            continue
        dates = {
            column: datetime.strptime(record[field][:10], "%m/%d/%Y").date().isoformat() if record[field] else ""
            for column, field in [("source_ex_date", "ExDate"), ("record_date", "RecordDate"),
                                  ("pay_date", "PayDate"), ("declared_date", "DeclaredDate")]
        }
        if FIRST_DATE <= dates["source_ex_date"] <= dates["pay_date"] <= END_DATE:
            rows.append({"symbol": symbol, **dates, "source_amount_usd": str(record["DividendAmount"]),
                         "payment_type": record["Type"], "source_url": url})
    if not rows:
        raise ValueError(f"No development-period events for {symbol}")
    return rows


def refresh_feeds():
    with ThreadPoolExecutor(max_workers=len(Q4_HOSTS)) as executor:
        snapshots = list(executor.map(fetch_issuer_feed, Q4_HOSTS.items()))
    pd.DataFrame([row for snapshot in snapshots for row in snapshot], columns=SOURCE_COLUMNS
                 ).sort_values(["symbol", "source_ex_date", "payment_type"]).to_csv(Q4, index=False)


def nominal_amount(row):
    """Use contemporaneous filings where the publisher restates pre-event values."""
    amount = Decimal(row.source_amount_usd)
    if row.symbol == "BAX":
        if row.source_ex_date < "2015-07-01":
            amounts = {"0.1575": "0.29", "0.1684": "0.31", "0.182": "0.335",
                       "0.2445": "0.45", "0.2662": "0.49", "0.2825": "0.52"}
            original = (BAX_2011 if row.source_ex_date < "2012-01-01" else
                        BAX_2013 if row.source_ex_date < "2014-01-01" else BAX_2015)
            return Decimal(amounts[row.source_amount_usd]), original, "issuer_filing_reversed_baxalta_adjustment"
        return amount, BAX_2017, "issuer_feed_post_baxalta_nominal"
    if row.symbol == "BBY" and row.source_ex_date < "2016-03-15":
        amounts = {"0.1364": "0.14", "0.1462": "0.15", "0.1559": "0.16", "0.1657": "0.17",
                   "0.1851": "0.19", "0.2269": "0.23", "0.5031": "0.51"}
        original = (BBY_2012 if row.source_ex_date < "2014-07-01" else
                    BBY_2015 if row.source_ex_date < "2015-03-20" else BBY_2015_SPECIAL)
        # The 2012 exhibit verifies 0.16 and 0.17. Earlier adjustments remain outside admission.
        if row.source_ex_date < "2011-09-30":
            return None, "", "unconfirmed_early_bby_nominal"
        return Decimal(amounts[row.source_amount_usd]), original, "issuer_filing_reversed_special_dividend_adjustment"
    if row.symbol == "APH":
        if row.source_ex_date < "2014-10-10":
            amounts = {"0.0019": "0.015", "0.0131": "0.105", "0.025": "0.20", "0.0312": "0.25"}
            original = APH_2012 if row.source_ex_date < "2013-07-01" else APH_2014
            return Decimal(amounts[row.source_amount_usd]), original, "issuer_filing_pre_2014_split_nominal"
        if row.source_ex_date < "2021-03-05":
            nominal = Decimal("0.125") if amount == Decimal("0.0312") else amount * 4
            return nominal, APH_2021, "issuer_feed_reversed_2021_and_2024_split_factors"
        return amount * 2, APH_2024, "issuer_feed_reversed_2024_split_factor"
    if row.symbol == "O":
        return amount, "", "issuer_cusip_tax_table_gross_nominal"
    return amount, "", "issuer_history_nominal"


def ex_date_from_record(trading, settlements, record_date):
    record_index = bisect_right(settlements, record_date) - 1
    regular_record = record_date == settlements[record_index]
    lag = 2 if record_date >= T2_START else 3
    # A trade on a banking holiday can still settle on the same day as the preceding trade.
    first_ineligible_settlement_day = settlements[record_index - lag + 1]
    ex_date = trading[bisect_left(trading, first_ineligible_settlement_day)]
    if not regular_record and ex_date >= record_date:
        raise ValueError(f"Ex date not before non-delivery record date {record_date}")
    return ex_date


def event_catalog():
    marks, actions, _, _, _, tape, halts, trade, _, originals = r2.previous.load_inputs(False)
    marks, _ = r2.extend_positions(marks, actions, tape, halts, trade)
    r2.restore_splits(marks, actions)
    all_events = {(day.isoformat(), key): event for day, day_actions in actions.items()
                  for key, event in day_actions.items()}
    prior = read_csv(R2_OVERLAY).set_index(KEY)
    return all_events, prior, originals


def check_previous(row, prior, event):
    amount = Decimal(row.amount_usd)
    key = (row.date, row.security_id)
    if key in prior.index:
        saved = prior.loc[key]
        return amount == Decimal(saved.amount_usd) and saved.pay_date == row.pay_date
    if not event.cash_failure:
        return amount == Decimal(str(event.cash_usd)) and event.payable_on.date().isoformat() == row.pay_date
    return None


def candidate_rows(ex_date_for_record, permitted, stop_keys):
    feeds = read_csv(Q4)
    for (symbol, date), (amounts, pay_date) in FEED_CALIBRATION.items():
        reference = feeds.loc[feeds.symbol.eq(symbol) & feeds.source_ex_date.eq(date)]
        assert set(reference.source_amount_usd) == amounts
        assert reference.pay_date.eq(pay_date).all()
    sources = pd.concat([read_csv(PUBLISHER), feeds])
    sources["expected_ex_date"] = sources.record_date.map(ex_date_for_record)
    audit = []
    candidates = []
    for row in sources.itertuples(index=False):
        amount, extra_url, scale_method = nominal_amount(row)
        day = row.source_ex_date or row.expected_ex_date
        key = (day, permitted[row.symbol])
        relation = "issuer_published_ex_date" if row.source_ex_date else "record_settlement_calendar"
        result = "candidate"
        if amount is None:
            result = "unverified_amount_scale"
        elif not FIRST_DATE <= day <= row.record_date <= row.pay_date <= END_DATE:
            result = "outside_date_bounds"
        elif key in stop_keys:
            result = "targeted_term_has_priority"
        elif row.symbol == "O" and row.source_ex_date and row.source_ex_date != row.expected_ex_date:
            result = "tax_table_ex_date_calendar_conflict"
        if result == "candidate":
            candidates.append({"date": day, "security_id": key[1], "symbol": row.symbol, "pay_date": row.pay_date,
                               "amount_usd": amount, "source_url": row.source_url,
                               "evidence_grade": f"{scale_method}_{relation}", "record_date": row.record_date,
                               "additional_source_url": extra_url})
        audit.append({**{column: getattr(row, column) for column in SOURCE_COLUMNS}, "modeled_ex_date": day,
                      "expected_ex_date": row.expected_ex_date, "cash_amount_usd": amount, "amount_basis": scale_method,
                      "decision": result})
    pd.DataFrame(audit).to_csv(OUT / "series_candidate_audit.csv", index=False)
    return pd.DataFrame(candidates, columns=TERMS_COLUMNS)


def main(refresh=False):
    if refresh:
        refresh_feeds()
    calendar = read_csv(CALENDAR)
    trading = calendar.loc[calendar.xnys_trading_session.eq("1"), "date"].tolist()
    settlements = calendar.loc[calendar.candidate_standard_equity_settlement_day.eq("1"), "date"].tolist()

    def ex_date_for_record(record_date):
        return ex_date_from_record(trading, settlements, record_date)

    targeted = read_csv(TARGETED)
    prior_stops = load_json(R2_REPLAY)["runs"]
    events, prior, originals = event_catalog()
    permitted = targeted.drop_duplicates("symbol").set_index("symbol").security_id.to_dict()
    stop_keys = set(targeted[KEY].itertuples(index=False, name=None))
    for row in targeted.itertuples(index=False):
        key = (row.date, row.security_id)
        event = events[key]
        assert FIRST_DATE <= row.date <= row.record_date <= row.pay_date <= END_DATE
        assert event.source_symbol == row.symbol and event.event_type == "dividends"
        assert event.cash_failure and not event.basis_failure and key not in prior.index
        assert ex_date_for_record(row.record_date) == row.date
    cash_stop_runs = 0
    for run in prior_stops:
        stop = run["unknown"]
        if stop["reason"] != "unresolved_cash_amount_or_payment":
            continue
        failures = {key for key, value in stop["pending_unknown_events"].items()
                    if value == "unresolved_cash_amount_or_payment"}
        assert failures and all((stop["day"], key) in stop_keys for key in failures)
        cash_stop_runs += 1
    candidates = candidate_rows(ex_date_for_record, permitted, stop_keys)
    combined = [targeted]
    coverage = Counter()
    accepted = []
    for (day, security_id), group in candidates.groupby(KEY, sort=True):
        event = events.get((day, security_id))
        if not event or event.event_type != "dividends" or event.basis_failure:
            coverage["no_admissible_cash_event"] += 1
            continue
        if group[["record_date", "pay_date"]].drop_duplicates().shape[0] != 1:
            coverage["conflicting_entitlement_or_payment"] += 1
            continue
        row = group.iloc[0].copy()
        row["amount_usd"] = str(sum(group.amount_usd))
        if len(group) > 1:
            row["evidence_grade"] += "_combined_same_entitlement_cash"
        assert row.symbol == event.source_symbol
        previous_check = check_previous(row, prior, event)
        if previous_check is not None:
            coverage["previous_terms_agree" if previous_check else "previous_terms_disagree"] += 1
            continue
        assert event.event_status == "unresolved_cash_amount_or_payment"
        accepted.append(row)
        coverage["additional_terms_accepted"] += 1
    if accepted:
        combined.append(pd.DataFrame(accepted))
    release = pd.concat(combined).sort_values(KEY)
    assert not release.duplicated(KEY).any()
    assert (release.amount_usd.astype(float) > 0).all()
    assert release.source_url.str.startswith("https://").all()
    release.to_csv(OUTPUT, index=False, columns=TERMS_COLUMNS)
    summary = {"cash_terms": len(release), "cash_stop_terms": len(targeted),
               "r2_runs_with_all_first_cash_stops_covered": cash_stop_runs,
               "by_symbol": release.symbol.value_counts().sort_index().to_dict(),
               "series_checks": dict(coverage), "cutoff": END_DATE, "reserved_outcomes_read": False,
               "inputs": [file_info(path) for path in [TARGETED, PUBLISHER, Q4, R2_OVERLAY, R2_REPLAY,
                                                       CALENDAR, r2.MARKS, r2.EVENTS, r2.SPLITS, *originals]],
               "result": file_info(OUTPUT), "code": file_info(Path(__file__))}
    save_json(OUT / "verification.json", summary)
    print({key: value for key, value in summary.items() if key not in {"inputs", "result", "code"}})


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--refresh-feeds", action="store_true")
    main(parser.parse_args().refresh_feeds)

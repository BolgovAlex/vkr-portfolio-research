"""Build the verified S04 cash terms and audit their exact event intersections."""

from pathlib import Path

import pandas as pd


ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "research/stages/s04/cash_continuity/issuer"
S04 = ROOT / "research/data_foundation/s04/development_path_events.parquet"
SESSIONS = ROOT / "research/data_foundation/s02_daily/development_warmup_closes.parquet"
SYMBOLS = "BDX ETR DTE IP NEE VFC BWA FMC DOV".split()
END = pd.Timestamp("2021-12-31")

URL = {
    "BDX": "https://investors.bd.com/news-events/press-releases",
    "ETR": "https://investors.entergy.com/investors/stock-info/dividend-history/default.aspx",
    "DTE": "https://ir.dteenergy.com/financials/#dividend-history",
    "IP": "https://www.internationalpaper.com/investors/stock-information",
    "NEE": "https://www.investor.nexteraenergy.com/stock-information/dividend-history",
    "VFC": "https://www.vfc.com/investors/stock-information/dividends-and-splits",
    "BWA": "https://www.borgwarner.com/docs/default-source/investors/dividend-history_current-02-06-2025.pdf",
    "FMC": "https://investors.fmc.com/feed/StockQuote.svc/GetDividendList?exchange=XNYS&symbol=FMC&pageSize=-1",
    "DOV": "https://investors.dovercorporation.com/dividend-history",
}

# Nominal per common share, corroborated in contemporaneous reports (see README).
DTE = {
    0.4509: 0.53, 0.4765: 0.56, 0.4999: 0.5875, 0.5275: 0.62,
    0.5573: 0.655, 0.5871: 0.69, 0.6211: 0.73, 0.6552: 0.77,
    0.702: 0.825, 0.7509: 0.8825, 0.8041: 0.945,
    0.8615: 1.0125, 0.9232: 1.085,
}
IP = {
    0.0233: 0.025, 0.1167: 0.125, 0.175: 0.1875, 0.245: 0.2625,
    0.28: 0.30, 0.3267: 0.35, 0.3314: 0.35, 0.3788: 0.40,
    0.4166: 0.44, 0.4379: 0.4625, 0.4498: 0.475,
    0.4734: 0.50, 0.4853: 0.5125,
}
FMC = {
    0.0542: 0.125, 0.065: 0.15, 0.078: 0.09, 0.117: 0.135,
    0.13: 0.15, 0.143: 0.165, 0.3466: 0.40,
}
DOV = {
    0.174091: 0.26, 0.184135: 0.275, 0.210918: 0.315, 0.234354: 0.35,
    0.251093: 0.375, 0.302692: 0.375, 0.322872: 0.40,
    0.339015: 0.42, 0.355159: 0.44, 0.379374: 0.47,
}
NEE = {
    2006: 0.375, 2007: 0.41, 2008: 0.445, 2009: 0.4725,
    2010: 0.50, 2011: 0.55, 2012: 0.60, 2013: 0.66,
    2014: 0.725, 2015: 0.77, 2016: 0.87, 2017: 0.9825,
    2018: 1.11, 2019: 1.25, 2020: 1.40,
}


def read_source(name: str, symbol: str | None = None) -> pd.DataFrame:
    frame = pd.read_csv(OUT / name)
    if symbol:
        frame["symbol"] = symbol
    for col in ("declared", "ex", "record", "pay"):
        frame[col] = pd.to_datetime(frame[col], format="mixed") if col in frame else pd.NaT
    if "source_url" not in frame:
        frame["source_url"] = frame["symbol"].map(URL)
    frame["amount_usd"] = frame["source_amount_usd"]
    frame["amount_basis"] = "nominal_at_record_date"
    frame["ex_date_evidence"] = "source_explicit"
    return frame


def replace_amounts(frame, selected, nominal):
    assert nominal.loc[selected].notna().all(), frame.loc[selected & nominal.isna()]
    frame.loc[selected, "amount_usd"] = nominal.loc[selected]
    frame.loc[selected, "amount_basis"] = "nominal_reconciled_from_contemporaneous_filing"


def prepare_widgets():
    widget = read_source("widget_history.csv")
    for symbol, last, mapping in (
        ("DTE", "2021-07-01", DTE),
        ("IP", "2021-10-01", IP),
        ("FMC", "2019-03-01", FMC),
    ):
        selected = widget["symbol"].eq(symbol) & widget["record"].lt(last)
        nominal = widget["source_amount_usd"].map(mapping)
        if symbol == "FMC":
            nominal.loc[widget["source_amount_usd"].eq(0.078) & widget["record"].lt("2012-05-24")] = 0.18
        replace_amounts(widget, selected, nominal)
    return widget


def prepare_primary_tables(sessions):
    nee = read_source("nee_history.csv", "NEE")
    replace_amounts(nee, nee["ex"].lt("2020-10-26"), nee["ex"].dt.year.map(NEE))

    dov = read_source("dov_history.csv", "DOV")
    replace_amounts(dov, dov["record"].lt("2018-05-09"), dov["source_amount_usd"].map(DOV))
    bwa = read_source("bwa_history.csv", "BWA")
    bwa["source_adjusted_amount_usd"] = bwa["adjusted_amount_usd"]
    supplementary = [bwa, dov]
    for name, symbol in (("bdx_announcements.csv", "BDX"), ("vfc_announcements.csv", "VFC")):
        supplementary.append(read_source(name, symbol))
    for frame in supplementary:
        absent = frame["ex"].isna() & frame["record"].isin(sessions)
        missing_record_session = frame["ex"].isna() & ~frame["record"].isin(sessions)
        frame.loc[missing_record_session, "ex_date_evidence"] = "no_rule_date_for_non_session_record"
        record_date = frame.loc[absent, "record"]
        # Normal distributions disclosed before the exchange settlement deadline.
        offset = record_date.ge("2017-09-07").map({True: 1, False: 2})
        frame.loc[absent, "ex"] = sessions[sessions.searchsorted(record_date, side="left") - offset]
        frame.loc[absent, "ex_date_evidence"] = "regular_settlement_rule_checked_against_s04"
    return pd.concat([nee, *supplementary], ignore_index=True)


def main():
    sessions = pd.DatetimeIndex(
        pd.read_parquet(SESSIONS, columns=["session_date"])["session_date"].unique()
    ).sort_values()
    terms = pd.concat([prepare_widgets(), prepare_primary_tables(sessions)], ignore_index=True)
    terms = terms.loc[terms["ex"].fillna(terms["record"]).between(pd.Timestamp("2010-01-01"), END)].copy()
    terms = terms.drop_duplicates(subset=["symbol", "ex", "record", "pay", "amount_usd"])
    assert not terms.loc[terms["ex"].notna()].duplicated(["symbol", "ex"]).any()
    terms.rename(columns={"declared": "announced_date", "ex": "event_date", "record": "record_date", "pay": "pay_date"}, inplace=True)
    events = pd.read_parquet(S04)
    regular = events["event_type"].eq("dividends") & events["source_symbol"].isin(SYMBOLS) & events["date"].le(END)
    observed = events.loc[regular].rename(columns={"source_symbol": "symbol", "date": "event_date"})
    assert observed.groupby("symbol")["security_id"].nunique().eq(1).all()
    pairs = observed.groupby(["symbol", "event_date"], as_index=False).agg(
        path_rows=("cash_failure", "size"), unresolved_path_rows=("cash_failure", "sum"))
    terms = terms.merge(pairs, on=["symbol", "event_date"], how="left", validate="many_to_one")
    valid = (
        (terms["announced_date"].isna() | terms["announced_date"].le(terms["event_date"]))
        & terms["event_date"].le(terms["record_date"]) & terms["record_date"].le(terms["pay_date"])
        & terms["record_date"].notna() & terms["pay_date"].notna() & terms["amount_usd"].gt(0)
    )
    inferred = terms["ex_date_evidence"].ne("source_explicit")
    terms["evidence_grade"] = "issuer_explicit_dates_and_reconciled_nominal"
    terms.loc[inferred, "evidence_grade"] = "issuer_nominal_and_rule_implied_ex_date"
    terms.loc[~valid | (inferred & terms["path_rows"].isna()), "evidence_grade"] = "excluded_incomplete_or_unmatched_rule_date"
    terms["usable"] = terms["evidence_grade"].ne("excluded_incomplete_or_unmatched_rule_date")
    terms["source_amount_basis"] = terms["amount_basis"].map({
        "nominal_at_record_date": "nominal",
        "nominal_reconciled_from_contemporaneous_filing": "historically_adjusted_excluded_from_cash",
    })
    cols = ["symbol", "event_date", "record_date", "pay_date", "amount_usd",
            "source_url", "evidence_grade", "announced_date", "amount_basis",
            "source_amount_usd", "source_amount_basis", "source_adjusted_amount_usd", "ex_date_evidence",
            "usable", "path_rows", "unresolved_path_rows"]
    terms = terms[cols].sort_values(["symbol", "event_date"])
    terms.to_csv(OUT / "dividend_source_audit.csv", index=False)
    terms.loc[terms["usable"] & terms["path_rows"].notna(), cols[:8]].to_csv(
        OUT / "dividend_terms.csv", index=False)
    keys = ["symbol", "event_date"]
    reference = observed.loc[~observed["cash_failure"], keys + ["cash_usd", "payable_on"]]
    checked = reference.merge(terms.loc[terms["usable"], keys + ["amount_usd", "pay_date"]],
                              on=keys, validate="many_to_one")
    checked["amount_agrees"] = checked["cash_usd"].sub(checked["amount_usd"]).abs().lt(1e-9)
    checked["pay_date_agrees"] = checked["payable_on"].eq(checked["pay_date"])
    checked.sort_values(keys).to_csv(OUT / "supported_event_checks.csv", index=False)
    assert checked[["amount_agrees", "pay_date_agrees"]].all().all()
    coverage = pairs.merge(terms.loc[terms["usable"], keys + ["evidence_grade"]], on=keys, how="left", validate="one_to_one")
    coverage["matched"] = coverage["evidence_grade"].notna()
    coverage["unresolved"] = coverage["unresolved_path_rows"].gt(0)
    coverage["matched_unresolved"] = coverage["matched"] & coverage["unresolved"]
    coverage["covered_path_rows"] = coverage["unresolved_path_rows"].where(coverage["matched"], 0)
    summary = coverage.groupby("symbol").agg(
        observed_events=("matched", "size"), matched_events=("matched", "sum"),
        unresolved_events=("unresolved", "sum"), matched_unresolved_events=("matched_unresolved", "sum"),
        unresolved_path_rows=("unresolved_path_rows", "sum"),
        matched_unresolved_path_rows=("covered_path_rows", "sum"),
    )
    coverage.sort_values(keys).to_csv(OUT / "event_checks.csv", index=False)
    summary.to_csv(OUT / "coverage.csv")
    print(summary.to_string())


if __name__ == "__main__":
    main()

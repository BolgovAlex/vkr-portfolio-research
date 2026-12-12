"""Независимо восстановить входы допуска S01 за октябрь по исходным свидетельствам."""

from argparse import ArgumentParser
from collections import Counter, defaultdict
from datetime import date
from decimal import Decimal
import csv
import gzip
from hashlib import sha256
from io import StringIO, TextIOWrapper
import json
from pathlib import Path
import sys
from zipfile import ZipFile

SIGNAL = "2023-09-29"
ENTRY = "2023-10-02"
EXIT = "2023-11-01"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
B_ZIP = "71ff0187afba6ed578efa0aae4de9292e7a853b465a672297cc9d143a734709f"
A_TABLE = "7e4d20252ecd9847c513b2ba2a7de78e5128cc7752fa909d1a15ba6455290127"
PRICE_ZIP = "9c24b0382c302611b9b4bba66d00da257d5d0f0b89b81bf9a46705be4ef18841"
A_NAME = "S01_A_2026-12-12_draft"
B_NAME = "S01_B_2026-12-12_R2"


def csv_rows(file):
    if file.suffix == ".gz":
        with gzip.open(file, "rt", encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))
    with file.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def json_rows(file):
    return json.loads(file.read_bytes())


def keyed(rows, *columns):
    result = {tuple(row[name] for name in columns): row for row in rows}
    assert len(result) == len(rows), columns
    return result


def file_hash(file):
    return sha256(file.read_bytes()).hexdigest()


def frozen_roster(repo):
    """Отобрать только данные, доступные к сигналу, отдельно проверить A и B."""
    sys.path.insert(0, str(repo))
    import pandas as pd
    from tools.data_foundation import m02_reserved_cfo_crosscheck as cfo
    from tools.data_foundation import m02_reserved_join as join
    from tools.data_foundation import m02_reserved_quotes as quotes

    filter_signal = [("signal_date", "==", SIGNAL)]
    _, book, _ = cfo.run(cfo.SOURCES)
    ledger = {r["security_id"]: r["status"] for r in csv.DictReader(StringIO(book))
              if r["signal_date"] == SIGNAL}
    flags = pd.read_parquet(join.ANCHORS, columns=["security_id", "signal_nominal_and_window"],
                            filters=filter_signal).set_index("security_id", verify_integrity=True)
    symbols = pd.read_parquet(quotes.OUT / "signal_coverage.parquet",
                              columns=["security_id", "ticker"], filters=filter_signal).set_index(
                                  "security_id", verify_integrity=True)["ticker"].to_dict()
    assert len(ledger) == 437 and ledger.keys() == symbols.keys() == set(flags.index)
    nominal = set(flags[flags["signal_nominal_and_window"]].index)
    cfo_known = {identity for identity, source in ledger.items() if source == "observed_asof_in_saved_snapshot"}
    identifiers = sorted(nominal & cfo_known)
    assert len(identifiers) == 313
    return {i: symbols[i] for i in identifiers}


def frozen_sessions(repo):
    completion = repo / "research/completion"
    cal = json_rows(completion / "s01_48_source_admission/price_calendar.json")
    sessions = cal["sessions_by_signal"][SIGNAL]
    from_long = [r["date"] for r in csv_rows(repo / "data/long_history/market/sessions.csv")
                 if ENTRY <= r["date"] <= EXIT]
    assert len(sessions) == 23 and sessions == from_long and sessions[0] == ENTRY and sessions[-1] == EXIT
    return sessions


def cta_for_session(stream, expected, symbols, session):
    """Реконструировать последнюю свежую цену участника основной площадки."""
    tape = stream.read()
    assert len(tape) == expected["bytes"] and sha256(tape).hexdigest() == expected["sha256"]
    source = StringIO(tape.decode("ascii"))
    header = source.readline()
    trading_day = date.fromisoformat(session)
    assert f"{trading_day:%b %d}" in header and str(trading_day.year) in header
    latest = defaultdict(dict)
    for line, row in enumerate(csv.DictReader(source), start=3):
        symbol = (row["Symbol"] or "").strip()
        if symbol not in symbols or row["instrumentType"] != "Equity":
            continue
        category = row["Msg Cat/Type"]
        if category == "ConsolidatedEODSummary":
            key = "market"
        elif category == "ParticipantEODSummary":
            key = row["partiId"]
        else:
            continue
        sequence = (row["TransTime"], int(row["SeqNum"].lstrip("_")), line)
        old = latest[symbol].get(key)
        if old is None or old[0] < sequence:
            latest[symbol][key] = sequence, row
    marks = {}
    for symbol, lookup in latest.items():
        if "market" not in lookup:
            continue
        venue = lookup["market"][1]["primaryListingMarketPartiId"]
        if venue not in lookup:
            continue
        _, row = lookup[venue]
        close = row["lastClosePrice"].strip(" _")
        volume = row["totalVolume"].strip(" _")
        if close and volume and Decimal(close) > 0 and Decimal(volume) > 0 and not row["prevClosePriceDate"].strip(" _"):
            marks[symbol] = Decimal(close)
    return marks


def price_evidence(repo, path, roster, days):
    receipts = json_rows(repo / "research/completion/s01_oct23/prices_evidence.json")["cta_source_receipts"]
    assert set(receipts) == set(days) | {SIGNAL}
    symbols = {"FI" if ticker == "FISV" else ticker: identity for identity, ticker in roster.items()}
    daily = {}
    with ZipFile(path) as archive:
        for day in [SIGNAL, *days]:
            receipt = receipts[day]
            with archive.open("cta/" + receipt["file"]) as raw:
                marks = cta_for_session(raw, receipt, symbols, day)
            daily.update({(symbols[t], day): p for t, p in marks.items()})
    funds = csv_rows(repo / "research/completion/s01_oct23_fund_prices/without_cta.csv")
    corroborated = {(r["security_id"], r["date"]) for r in funds
                    if r["security_id"] in roster and r["date"] in days and r["archive_within_5bp"] == "True"}
    assert not corroborated & daily.keys()
    return daily, corroborated


def nyse_boundary(path, roster, daily):
    """Повторить классификацию входных сделок по исходным сообщениям 3/34/220."""
    ticker = {"FI" if t == "FISV" else ("BRK B" if t == "BRK.B" else t): i for i, t in roster.items()}
    venue = defaultdict(set)
    status = defaultdict(list)
    trades = defaultdict(list)
    with gzip.open(path / "EQY_US_TAQ_NYSE_TRADES_20231002.gz", "rt", encoding="ascii") as f:
        for line in f:
            fields = line.rstrip().split(",")
            typ = fields[0]
            if typ == "3" and fields[2] in ticker:
                venue[fields[2]].add((fields[3], fields[5]))
                continue
            if typ not in ("34", "220") or fields[3] not in ticker:
                continue
            symbol, time, sequence = fields[3], fields[2], int(fields[4])
            if typ == "220":
                if fields[9] == "6" and Decimal(fields[6]) > 0 and int(fields[7]) > 0:
                    trades[symbol].append((time, sequence, fields[5], Decimal(fields[6]), int(fields[7])))
            else:
                code, detail = fields[5:7]
                if code in {"4", "5", "6"}:
                    status[symbol].append((time, sequence, code == "5"))
                elif code in {"P", "B", "E", "O", "L", "X"}:
                    status[symbol].append((time, sequence, detail == "~"))

    result = {}
    for symbol, evidence in trades.items():
        identity = ticker[symbol]
        price = daily.get((identity, ENTRY))
        if venue[symbol] != {("1", "N")} or price is None or {t[3] for t in evidence} != {price}:
            continue
        before_all = [max((s for s in status[symbol] if s[:2] <= t[:2]), default=None) for t in evidence]
        if all(s and s[2] for s in before_all):
            result[identity] = evidence
    return result


def market_checks(a, roster, sessions, daily):
    manifest = json_rows(a / "sources.json")
    assert manifest["revision"] == BASE
    for name, metadata in manifest["files"].items():
        assert file_hash(a / "inputs" / name) == metadata["sha256"], name
    table = a / "output/issue_sessions.csv"
    assert file_hash(table) == A_TABLE
    boundary = keyed(csv_rows(table), "security_id", "session_date")
    assert boundary.keys() == {(i, d) for i in roster for d in (ENTRY, EXIT)}
    trades = nyse_boundary(a / "inputs", roster, daily)
    counts = {}
    for d in (ENTRY, EXIT):
        counts[d] = Counter()
        for i, ticker in roster.items():
            row = boundary[i, d]
            assert row["ticker_signal"] == ticker and row["signal_date"] == SIGNAL
            assert row["order_execution"] == "unknown"
            mark = daily.get((i, d))
            assert (Decimal(row["cta_valuation_price_usd"]) if row["cta_valuation_price_usd"] else None) == mark
            expected_trade = trades.get(i, []) if d == ENTRY else []
            if expected_trade:
                assert set(row["market_trade_ids"].split("|")) == {r[2] for r in expected_trade}
                assert Decimal(row["market_trade_price_usd"]) == mark
                assert int(row["market_trade_volume"]) == sum(r[4] for r in expected_trade)
            else:
                assert not row["market_trade_ids"] and not row["market_trade_price_usd"]
            assert (row["market_status_before_print"] == "not_halted") == bool(expected_trade)
            counts[d].update({"marks": mark is not None, "prints": bool(expected_trade),
                              "crossstats": bool(int(row["nasdaq_cross_volume"] or "0"))})
    assert counts[ENTRY] == {"marks": 223, "prints": 222, "crossstats": 92}
    assert counts[EXIT] == {"marks": 223, "prints": 0, "crossstats": 92}
    return boundary, trades, counts


def transition_checks(repo, b):
    """Проверить фильтр прежних покупок и его границу по фактической позиции."""
    import pandas as pd

    signal_range = [("signal_date", ">=", "2022-01-31"), ("signal_date", "<=", SIGNAL)]
    anchors = pd.read_parquet(
        repo / "research/completion/m02_reserved_anchor_supplement/valuation_candidates.parquet",
        columns=["signal_date", "security_id", "signal_nominal_and_window"], filters=signal_range)
    candidates = anchors[anchors.security_id.isin(["CUSIP.00507V109", "CUSIP.487836108"])]
    assert candidates.groupby("security_id").signal_date.nunique().to_dict() == {
        "CUSIP.00507V109": 21, "CUSIP.487836108": 21,
    }
    assert not candidates["signal_nominal_and_window"].any()
    # Сохраненная копия имеет тот же хеш, что и файл замороженного репозитория.
    relative = Path("research/data_foundation/s02/admissions.parquet")
    assert file_hash(repo / relative) == file_hash(b / "inputs" / relative)
    universe = pd.read_parquet(b / "inputs" / relative, columns=["signal_date", "security_id", "ticker", "issuer_name"])
    universe = universe[universe.signal_date.between("2022-01-31", SIGNAL)]
    assert universe.signal_date.nunique() == 21
    mmp = ((universe.ticker == "MMP") | (universe.security_id == "CUSIP.559080106") |
           universe.issuer_name.str.contains("MAGELLAN MIDSTREAM", case=False, na=False))
    assert not mmp.any()
    crossovers = csv_rows(b / "transition_evidence.csv")
    assert len(crossovers) == 9 and not {"ATVI", "K"} & {r["recipient"] for r in crossovers}


def corporate_checks(repo, b, archive, roster, days):
    assert file_hash(archive) == B_ZIP
    with ZipFile(archive) as z:
        names = {n for n in z.namelist() if not n.endswith("/")}
        expected = {B_NAME + "/" + f.relative_to(b).as_posix() for f in b.rglob("*") if f.is_file()}
        assert len(names) == 324 and names == expected
        for n in names:
            assert sha256(z.read(n)).hexdigest() == file_hash(b.parent / n), n

    transition_checks(repo, b)

    issue_table = b / "inputs/research/completion/s01_oct23/rights_by_issue.csv"
    issue_rows = csv_rows(issue_table)
    assert len(keyed(issue_rows, "security_id")) == 437
    assert {r["security_id"] for r in issue_rows if r["joint_candidate"] == "True"} == roster.keys()

    events = csv_rows(b / "events.csv")
    assert len(keyed(events, "event_id")) == 112
    lookup = keyed([r for r in events if r["scope"].startswith("313:")], "security_id", "ex_date_provider")
    assert len(lookup) == 108 and {i for i, _ in lookup} <= roster.keys()

    completion = repo / "research/completion"
    rights = csv_rows(completion / "s01_oct23/rights_events.csv")
    month_dividends = {(r["security_id"], r["date"]) for r in rights
                       if r["kind"] == "dividends" and r["security_id"] in roster}
    terms = [r for r in csv_rows(completion / "s01_dividend_basis/cash_terms.csv.gz")
             if r["security_id"] in roster and r["provider_ex_date"] < ENTRY]
    unpaid_announcements = {(r["security_id"], r["provider_ex_date"])
                            for r in terms if r["scheduled_pay_date"] >= ENTRY}
    delayed_witnesses = {(r["security_id"], r["ex_date_provider"]) for r in lookup.values()
                         if r["payment_scheduled_date"] == "2023-10-01" and r["krs_reported_dates"] == ENTRY}
    assert [len(month_dividends), len(unpaid_announcements), len(delayed_witnesses)] == [54, 51, 3]
    assert month_dividends | unpaid_announcements | delayed_witnesses == lookup.keys()
    assert len(keyed(list(lookup.values()), "security_id", "payment_scheduled_date")) == len(lookup)
    assert all(not e[field] for e in events for field in
               ("actual_delivery_date", "actual_cash_posting_date", "actual_cash_available_date"))

    without_krs = keyed(csv_rows(b / "krs_match_by_event.csv"), "event_id")
    assert without_krs.keys() == {(r["event_id"],) for r in lookup.values()}
    krs = json_rows(b / "krs_dividend_witnesses.json")
    groups = krs["account_event_groups"]
    assert len(krs["matched_rows"]) == sum(g["component_count"] for g in groups) == 379
    group_counts = Counter(g["event_id"] for g in groups)
    assert len(groups) == 377 and len(group_counts) == 106
    assert {k[0]: int(v["matched_groups"]) for k, v in without_krs.items() if int(v["matched_groups"])} == group_counts
    assert sum(Decimal(g["difference_usd"]) == 0 for g in groups) == 376
    assert all(g["cash_available_for_purchase"] is None for g in groups)
    resids = {r["event_id"] for r in krs["unmatched_events"]}
    assert resids == {r["event_id"] for r in lookup.values()} - group_counts.keys()
    assert resids == {"D-CUSIP.00751Y106-2023-10-12", "D-CUSIP.534187109-2023-10-06"}

    outgoing = {k for k, row in lookup.items() if row["payment_scheduled_date"] > EXIT}
    assert len(outgoing) == 30
    in_exclusion = {r["ticker"] for r in lookup.values() if r["ex_date_provider"] == ENTRY}
    assert in_exclusion == {"A", "CAH"}
    cag = lookup["CUSIP.205887102", EXIT]
    assert cag["record_date"] == "2023-11-02" and cag["payment_scheduled_date"] == "2023-11-30"
    assert not {"ATVI", "K", "MMP", "DHR"} & set(roster.values()) and "OKE" in roster.values()
    crossovers = {r["event_id"] for r in events} - {r["event_id"] for r in lookup.values()}
    assert crossovers == {"C-MMP-OKE-2023-09-25", "X-ATVI-2023-10-13", "X-DHR-VLTO-2023-09-30", "X-K-KLG-2023-10-02"}
    assert len(csv_rows(b / "contingent_transitions.csv")) == 4

    exchange = [r["date"] for r in csv_rows(repo / "data/long_history/market/sessions.csv")
                if SIGNAL <= r["date"] <= "2023-11-06"]
    nscc = [d for d in exchange if d != "2023-10-09"]
    settle = keyed(csv_rows(b / "settlement_calendar.csv"), "trade_date")
    assert settle.keys() == {(d,) for d in (SIGNAL, *days)}
    for (d,), row in settle.items():
        t2 = [s for s in nscc if s > d][1]
        first_open = next(s for s in exchange if s > t2)
        assert row["candidate_settlement_date"] == t2 and row["candidate_first_open_with_proceeds"] == first_open
    return events, outgoing, group_counts, resids, settle


def run(repo, source):
    a = source / A_NAME
    b = source / "output" / B_NAME
    price_zip = source / "VKR_S01_OCT23_FUND_PRICE_SOURCES_2026-11-30.zip"
    assert file_hash(price_zip) == PRICE_ZIP
    roster = frozen_roster(repo)
    sessions = frozen_sessions(repo)
    daily, corroborated = price_evidence(repo, price_zip, roster, sessions)
    boundary, entry_trades, market_counts = market_checks(a, roster, sessions, daily)
    events, outgoing, group_counts, resids, settle = corporate_checks(
        repo, b, b.with_suffix(".zip"), roster, sessions)
    freeze = json_rows(repo / "research/completion/m06_freeze/protocol.json")["reserved"]
    assert {name: freeze[name] for name in ("minimum_common_completed_months", "minimum_primary_width",
                                            "fallback_width", "execution_fee_bps_per_side")} == {
        "minimum_common_completed_months": 24, "minimum_primary_width": 200, "fallback_width": 150,
        "execution_fee_bps_per_side": 10,
    }
    complete = {i for i in roster if all((i, d) in daily for d in sessions)}
    diagnostic = {i for i in roster if all((i, d) in daily or (i, d) in corroborated for d in sessions)}
    assert len(complete) == 223 and len(diagnostic) == 313 and len(complete & entry_trades.keys()) == 222
    market_both = {i for i in roster if all(boundary[i, d]["market_trade_ids"] and
                   boundary[i, d]["market_status_before_print"] == "not_halted" for d in (ENTRY, EXIT))}
    executable = {i for i in market_both if all(boundary[i, d]["order_execution"] != "unknown" for d in (ENTRY, EXIT))}
    strict_upper_bound = complete & executable
    assert not strict_upper_bound
    print(json.dumps({"pre_signal": len(roster), "holding_sessions": len(sessions),
                      "market": market_counts, "full_primary": len(complete),
                      "full_primary_with_entry": len(complete & entry_trades.keys()),
                      "full_diagnostic": len(diagnostic), "post_exit_dividend_terms": len(outgoing),
                      "krs_keys": len(group_counts), "krs_residuals": sorted(resids),
                      "strict_paths": len(strict_upper_bound)}, ensure_ascii=False))
    return roster, sessions, daily, corroborated, boundary, entry_trades, events, outgoing, group_counts, settle


def reason_set(row):
    values = row["reasons"].split("|") if row["reasons"] else []
    assert len(set(values)) == len(values), row
    return set(values)


def compare_results(result, frozen, transfer, *, require_fixes):
    roster, sessions, daily, corroborated, boundary, trades, events, outgoing, groups, settle = frozen
    pseudonyms = {identity: f"I{n:03}" for n, identity in enumerate(sorted(roster), 1)}
    periods = {ENTRY: "entry", EXIT: "exit"}
    states = keyed(csv_rows(result / "sessions.csv"), "issue", "session")
    assert states.keys() == {(pseudonyms[i], d) for i in roster for d in sessions}
    reasons = {}
    for identity, issue in pseudonyms.items():
        for day in sessions:
            raw = boundary.get((identity, day))
            expected = "primary_cta" if (identity, day) in daily else (
                "diagnostic_fund_archive" if (identity, day) in corroborated else "missing")
            row = states[issue, day]
            assert row["phase"] == periods.get(day, "hold")
            assert row["daily_price"] == expected, (identity, day)
            why = set() if expected == "primary_cta" else {"primary_daily_mark_missing"}
            if raw is not None:
                phase = periods[day]
                observed = identity in trades and day == ENTRY
                listed = bool(raw["listing_venue"])
                assert row["listing"] == ("dated" if listed else "unverified")
                assert row["positive_crossstats"] == str(bool(int(raw["nasdaq_cross_volume"] or "0")))
                assert row["market_print"] == ("observed" if observed else "unverified")
                assert row["trade_status"] == ("not_halted_before_print" if observed else "unverified")
                assert row["order_execution"] == "unverified"
                assert row["correction_chain"] == ("sampled_incomplete" if observed else "unverified")
                missing_legs = {"order_unverified"}
                if not listed:
                    missing_legs.add("listing_unverified")
                if observed:
                    missing_legs.add("correction_chain_incomplete")
                else:
                    missing_legs.update(("print_missing", "status_missing"))
                why |= {f"{phase}_{leg}" for leg in missing_legs}
                reasons[identity, day] = missing_legs
            else:
                assert row["positive_crossstats"] == "" and row["order_execution"] == "not_scheduled"
                assert {row[k] for k in ("listing", "market_print", "trade_status", "correction_chain")} == {"not_required"}
            assert reason_set(row) == why, (identity, day, reason_set(row), why)

    dividends = keyed(csv_rows(result / "dividends.csv"), "issue", "ex_date")
    asserted = {(pseudonyms[r["security_id"]], r["ex_date_provider"]): r
                for r in events if r["scope"].startswith("313:")}
    assert asserted.keys() == dividends.keys()
    for key, source in asserted.items():
        r = dividends[key]
        ex, pay = source["ex_date_provider"], source["payment_scheduled_date"]
        assert r["expected_pay_date"] == pay and r["record_date"] == source["record_date"]
        phase = "in_window" if ex >= ENTRY else "incoming" if pay >= ENTRY else "possible_late_payment"
        assert r["phase"] == phase
        assert r["expected_cash"] == "declared_gross_terms_only"
        assert r["scheduled_vs_exit"] == ("after" if pay > EXIT else "on" if pay == EXIT else "before")
        assert r["new_entry_buy_entitlement"] == ("excluded" if ex <= ENTRY else "conditional_on_holding")
        assert r["exit_treatment"] == "retain_if_entitled_and_unsettled"
        assert r["krs"] == ("other_account" if source["event_id"] in groups else "no_matching_dv")
        assert r["stock_delivery"] == "not_applicable"
        assert_cash_unknown(r)
        assert reason_set(r) == {"position_or_entitlement_unverified", "posting_unverified", "availability_unverified"}

    transfers = {row["transition"]: row for row in csv_rows(result / "transitions.csv")}
    assert len(transfers) == 8
    target_name = {"ATVI": "", "DHR_to_VLTO": "", "K_to_KLG": "", "MMP_to_OKE": "OKE",
                   "CT-DEN-XOM": "XOM", "CT-NEWCREST-NEM": "NEM", "CT-NEWCREST-SPECIAL": "NEM",
                   "CT-VMW-AVGO": "AVGO"}
    ticker_to_issue = {ticker: pseudonyms[iss] for iss, ticker in roster.items()}
    terms = {r["event_id"]: r for r in csv_rows(transfer / "output" / B_NAME / "contingent_transitions.csv")}
    special = {
        "ATVI": ("2023-10-13", "cash_merger", "eligible_ATVI_held_at_merger"),
        "DHR_to_VLTO": ("2023-09-30", "spin_off", "eligible_DHR_held_with_regular_way_right"),
        "K_to_KLG": ("2023-10-02", "spin_off", "eligible_K_held_before_ex_date_and_due_bills"),
        "MMP_to_OKE": ("2023-09-25", "cash_and_stock_merger", "eligible_MMP_held_before_merger"),
    }
    for key, successor in target_name.items():
        r = transfers[key]
        assert r["target_issue"] == ticker_to_issue.get(successor, "")
        assert_cash_unknown(r)
        assert reason_set(r) == {"opening_position_or_transition_unverified", "posting_unverified",
                                 "availability_unverified"}
        attributes = (r["effective_or_expected_date"], r["kind"], r["right_condition"])
        if key in special:
            assert attributes == special[key]
        elif require_fixes:
            expected_type = "contingent_cash_dividend" if key == "CT-NEWCREST-SPECIAL" else "contingent_control"
            assert attributes == (terms[key]["known_dates"], expected_type, "eligible_predecessor_held")
        if require_fixes:
            expects_stock = key not in {"ATVI", "CT-NEWCREST-SPECIAL"}
            assert r["stock_delivery"] == ("unverified" if expects_stock else "not_applicable")

    calendar = keyed(csv_rows(result / "settlement.csv"), "trade_date")
    assert calendar.keys() == settle.keys()
    for key, original in settle.items():
        r = calendar[key]
        assert r["expected_settlement"] == original["candidate_settlement_date"]
        assert r["expected_first_open"] == original["candidate_first_open_with_proceeds"]
        assert r["expected_proceeds"] == "conditional_T_plus_2_S04"
        assert r["model_settlement"] == "unverified"
        assert_cash_unknown(r)

    paths = keyed(csv_rows(result / "issues.csv"), "issue")
    assert paths.keys() == {(i,) for i in pseudonyms.values()}
    dividend_counts = Counter(k[0] for k in asserted)
    transfer_counts = Counter(ticker_to_issue[name] for name in target_name.values() if name)
    stock_successors = {ticker_to_issue[name] for key, name in target_name.items()
                        if name and key != "CT-NEWCREST-SPECIAL"}
    account_reasons = {
        "opening_book_unverified", "action_coverage_incomplete", "model_entitlements_unverified",
        "model_postings_unverified", "model_cash_availability_unverified", "model_trade_settlement_unverified",
    }
    for identity, issue in pseudonyms.items():
        row = paths[issue,]
        priced = {d for d in sessions if (identity, d) in daily}
        backup = {d for d in sessions if (identity, d) in corroborated}
        missing = set(sessions) - (priced | backup)
        assert int(row["primary_sessions"]) == len(priced)
        assert int(row["diagnostic_only_sessions"]) == len(backup)
        assert int(row["missing_all_price_sessions"]) == len(missing)
        assert row["nonprimary_dates"] == "|".join(sorted(set(sessions) - priced))
        assert row["unpriced_dates"] == "|".join(sorted(missing))
        assert row["entry_print_and_status"] == str(identity in trades)
        assert {row[c] for c in ("exit_print_and_status", "both_boundary_orders", "strict_path")} == {"False"}
        assert int(row["dividend_events"]) == dividend_counts[issue]
        assert int(row["contingent_successor_events"]) == transfer_counts[issue]
        expected = account_reasons.copy()
        expected.update(f"{periods[d]}_{r}" for d in periods for r in reasons[identity, d])
        if len(priced) < len(sessions):
            expected.add("primary_daily_path_incomplete")
        if require_fixes:
            assert row["model_stock_delivery"] == ("unverified" if issue in stock_successors else "not_applicable")
            if issue in stock_successors:
                expected.add("model_stock_delivery_unverified")
        assert reason_set(row) == expected, (identity, reason_set(row), expected)

    receipt = json_rows(result / "receipt.json")
    assert receipt["base_revision"] == BASE and receipt["strategy_outcomes_read"] is False
    assert receipt["scope"] == {"signal": SIGNAL, "entry": ENTRY, "exit": EXIT,
                                "sessions": len(sessions), "issues": len(roster)}
    assert receipt["output_sha256"] == {f.name: file_hash(f) for f in result.glob("*.csv")}
    assert receipt["interval_admitted"] is False and receipt["intersections"]["strict_paths"] == 0
    if require_fixes:
        assert receipt["rights"]["applicable_stock_deliveries"] == 6
        assert receipt["rights"]["model_stock_deliveries_confirmed"] == 0
    print(json.dumps({"compared_session_keys": len(states), "compared_issue_keys": len(paths),
                      "compared_dividend_keys": len(dividends), "compared_transition_keys": len(transfers),
                      "compared_settlement_keys": len(calendar)}, ensure_ascii=False))
    return boundary


def assert_cash_unknown(row):
    if "model_entitlement" in row:
        assert row["model_entitlement"] == "unverified"
    assert row["cash_posting"] == row["cash_availability"] == "unverified"
    assert row["cash_spendable"] == "False"


def negative_cases(boundary, *, require_fixes):
    from research.completion.s01_oct23_integration import rights, run as target

    # Положительный объем другой площадки и дневная цена не дают рыночный принт.
    exit_row = next(row for (identity, day), row in boundary.items() if day == EXIT
                    and row["listing_venue"] == "NYSE" and row["cta_valuation_price_usd"]
                    and int(row["nasdaq_cross_volume"] or "0") > 0)
    substitute = dict(exit_row, market_trade_volume=exit_row["nasdaq_cross_volume"],
                      market_trade_price_usd=exit_row["cta_valuation_price_usd"])
    detected = target.boundary(substitute, Decimal(exit_row["cta_valuation_price_usd"]))
    assert detected["positive_crossstats"] is True
    assert detected["market_print"] == detected["trade_status"] == detected["order_execution"] == "unverified"

    # Одни и те же даты дают разные статусы только по принадлежности счета.
    dates = ("2023-10-25", "2023-10-26")
    assert rights.verified_cash(*dates, same_account=True)["cash_spendable"] is True
    foreign = rights.verified_cash(*dates, same_account=False)
    assert foreign == {"cash_posting": "unverified", "cash_availability": "unverified", "cash_spendable": False}

    # Все условия, кроме выходного статуса, здесь приняты.
    clean = {"listing": "dated", "market_print": "observed", "trade_status": "not_halted_before_print",
             "order_execution": "confirmed", "correction_chain": "confirmed"}
    account = dict.fromkeys(rights.ACCOUNT_CRITERIA, "confirmed")
    assert target.strict_path_reasons(True, clean, clean, account) == []
    exit_status_missing = dict(clean, trade_status="unverified")
    assert target.strict_path_reasons(True, clean, exit_status_missing, account) == ["exit_status_missing"]
    print("Три обязательные мутации пройдены")
    if require_fixes:
        bogus = rights.verified_cash("unknown", "unknown", same_account=True)
        assert bogus == {"cash_posting": "unverified", "cash_availability": "unverified", "cash_spendable": False}
        delivery_missing = dict(account, model_stock_delivery="unverified")
        assert target.strict_path_reasons(True, clean, clean, delivery_missing) == ["model_stock_delivery_unverified"]
        delivery_na = dict(account, model_stock_delivery="not_applicable")
        assert target.strict_path_reasons(True, clean, clean, delivery_na) == []
        print("Обе пограничные проверки после исправлений пройдены")


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--compare", action="store_true")
    parser.add_argument("--require-fixes", action="store_true")
    args = parser.parse_args()
    evidence = run(args.repo, args.source)
    if args.compare:
        result = args.repo / "research/completion/s01_oct23_integration/result"
        boundary = compare_results(result, evidence, args.source, require_fixes=args.require_fixes)
        negative_cases(boundary, require_fixes=args.require_fixes)

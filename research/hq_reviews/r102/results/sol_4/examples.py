"""Изолированные вымышленные случаи датированного моста."""

from bridge import validate_bridge

STAMP = "2020-01-02T18:00:00Z"


def register(security, ticker, *, start="2020-01-02", end=None, interval="a", class_id="A"):
    return {
        "interval_id": f"{security}-{interval}", "security_id": security,
        "issuer_id": security.replace("ZZ.", "ISS."), "share_class": "COMMON",
        "class_id": class_id, "exchange": "NYSE", "country": "US", "ticker": ticker,
        "valid_from": start, "valid_to": end, "available_at_utc": STAMP,
    }


def link(series, security, *, start="2020-01-02", end=None, interval="a", state="LINKED",
         evidence_time=STAMP, share_class="COMMON", class_id="A"):
    return {
        "source_id": "SYNTHETIC", "series": series, "link_id": f"{series}-{interval}",
        "security_id": security, "issuer_id": security.replace("ZZ.", "ISS."),
        "share_class": share_class, "class_id": class_id, "primary_exchange": "NYSE",
        "state": state, "valid_from": start, "valid_to": end, "available_at_utc": STAMP,
        "evidence_id": f"DOC-{series}-{interval}",
        "evidence_kind": "EXCHANGE_TRADING_STATUS" if state == "NO_ACTIVE_LISTING" else "LISTING_NOTICE",
        "evidence_available_at_utc": evidence_time,
    }


def quote(series, day, *, observation=None, basis="RAW_NOMINAL", venue="NYSE"):
    return {
        "source_id": "SYNTHETIC", "series": series, "session_date": day,
        "observation_id": observation or f"QUOTE-{day}-{series}",
        "price_basis": basis, "venue": venue, "unit": "USD_PER_SHARE",
        "available_at_utc": f"{day}T21:00:00Z",
    }


def bridge_examples():
    registry = [
        register("ZZ.1", "OLD", end="2020-02-03"),
        register("ZZ.1", "NEW", start="2020-02-03", interval="b"),
        register("ZZ.2", "OLD", start="2020-02-10", class_id="B"),
        register("ZZ.3", "AGAIN", end="2020-01-31"),
        register("ZZ.3", "AGAIN", start="2020-02-17", interval="b"),
    ]
    linked = [
        link("OLD", "ZZ.1", end="2020-02-03"),
        link("NEW", "ZZ.1", start="2020-02-03"),
        link("OLD", "ZZ.2", start="2020-02-10", interval="b", class_id="B"),
        link("AGAIN", "ZZ.3", end="2020-01-31"),
        link("AGAIN", "ZZ.3", start="2020-02-17", interval="b"),
        link("AGAIN", "ZZ.3", start="2020-01-31", end="2020-02-17", interval="gap",
             state="NO_ACTIVE_LISTING"),
        link("WRONG_CLASS", "ZZ.1", class_id="B"),
        link("LATE", "ZZ.1", evidence_time="2020-03-02T22:00:00Z"),
        link("CONFLICT", "ZZ.1", state="CONFLICT"),
        link("DUP_FIRST", "ZZ.1"),
        link("DUP_SECOND", "ZZ.2", class_id="B"),
    ]
    measures = (
        ("before_rename", "2020-01-30", ("OLD",)),
        ("renamed_issue", "2020-02-03", ("NEW",)),
        ("old_symbol_during_gap", "2020-02-03", ("OLD",)),
        ("same_symbol_other_issuer", "2020-02-10", ("OLD",)),
        ("first_spell", "2020-01-30", ("AGAIN",)),
        ("documented_gap", "2020-01-31", ("AGAIN",)),
        ("second_spell", "2020-02-17", ("AGAIN",)),
        ("wrong_class", "2020-02-17", ("WRONG_CLASS",)),
        ("document_exact_cutoff", "2020-03-02", ("LATE",)),
        ("document_available", "2020-03-03", ("LATE",)),
        ("conflict", "2020-02-17", ("CONFLICT",)),
        ("one_quote_two_issues", "2020-02-17", ("DUP_FIRST", "DUP_SECOND")),
        ("adjusted_quote_basis", "2020-02-17", ("NEW",)),
        ("quote_wrong_venue", "2020-02-17", ("NEW",)),
    )
    output = []
    for case, day, symbols in measures:
        quotes = [
            quote(symbol, day,
                  observation="QUOTE-SHARED" if case == "one_quote_two_issues" else None,
                  basis="SPLIT_ADJUSTED" if case == "adjusted_quote_basis" else "RAW_NOMINAL",
                  venue="AMEX" if case == "quote_wrong_venue" else "NYSE")
            for symbol in symbols
        ]
        rows = validate_bridge(
            registry, linked, quotes, [("SYNTHETIC", symbol) for symbol in symbols],
            day, f"{day}T22:00:00Z",
        )
        output.extend({"case": case, **row} for row in rows)
    return output

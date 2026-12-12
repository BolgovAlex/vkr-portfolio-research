"""Контроль ложных допусков и новых требований S48-R1 из загружаемых записей."""

from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from research.completion.s48_hq_review import probe

from . import synthetic as s
from .confirmations import enrich_price


def check_counterexamples(folder):
    expected = {
        "missing_registration_201": ("reasons", ["order_registration_unverified"]),
        "crossstats_url": ("reasons", ["market_print_unverified"]),
        "blank_outcome": ("input_error", "orders: пустая ссылка outcome_ref"),
        "blank_opening": ("input_error", "books: пустая ссылка opening_ref"),
        "other_fill": ("input_error", "orders: outcome_ref не совпадает с типом, ключом или полями первичной записи"),
        "delivery_before_merger": ("input_error", "actions: stock_delivery_ref не совпадает с типом, ключом или полями первичной записи"),
        "cash_before_merger": ("input_error", "actions: posting_ref не совпадает с типом, ключом или полями первичной записи"),
        "wrong_event_link": ("input_error", "Связь события не соответствует выпуску или подтвержденному преемнику"),
    }
    outcomes = probe.run(folder)
    assert outcomes["positive"]["admitted"] and outcomes["positive"]["account_complete"]
    assert outcomes["missing_registration_201"]["strict_paths"] == 200
    assert set(outcomes) == expected.keys() | {"positive"}
    for case, (field, value) in expected.items():
        result = outcomes[case]
        assert result[field] == value, (case, result)
        assert not result.get("admitted") and not result.get("account_complete"), result
    return outcomes


def check_related_proofs(folder, baseline):
    data = deepcopy(baseline)
    row = s.find(data["markets"], signal=s.SIGNAL, issue=s.TARGET, session=s.SHARED)
    row.update(crossstats=True, crossstats_volume=180, crossstats_ref=s.reference("crossstats", s.TARGET, s.SHARED))
    positive, _ = s.replay(folder, "independent_volume_and_print", s.bind_primary(data))
    assert positive[1]["admitted"]
    closing = s.find(positive[0][s.TARGET][0], session=s.SHARED)
    assert closing["crossstats"] is True and closing["market_print"] == "observed"
    record = s.find(data["primary_records"], ref=row["print_ref"])
    record["source"] = "https://www.nasdaqtrader.com/Files/crosses/CrossStats20260102.txt"
    try:
        s.replay(folder, "volume_claimed_as_primary_trade", data)
    except ValueError as exc:
        assert str(exc) == "CrossStats не подтверждает принт", exc
    else:
        raise AssertionError("Принята первичная запись принта из объемов CrossStats")

    summary_only = deepcopy(baseline)
    summary = s.find(summary_only["markets"], signal=s.SIGNAL, issue=s.TARGET, session=s.SHARED)
    summary["source"] = "https://ftp.nyse.com/cts_summary_files/CTA.Summary.EODSUM.20260102.csv"
    first, _ = s.replay(folder, "daily_quote_is_not_a_print", s.bind_primary(summary_only))
    quote = s.checked_target(first, 199, ("market_print_unverified",))

    wrong_venue = deepcopy(baseline)
    for row in wrong_venue["markets"]:
        if row["issue"] == s.TARGET and row["session"] == s.SHARED:
            row["venue"] = "XNAS"
    first, _ = s.replay(folder, "conflicting_primary_venues", s.bind_primary(wrong_venue))
    venue_conflict = s.checked_target(first, 199, ("market_primary_venue_conflict",))

    strict_type = deepcopy(baseline)
    order = s.find(strict_type["orders"], order_id=s.SHARED_ORDER)
    order.update(lots=1, filled_lots=1)
    s.bind_primary(strict_type)
    s.find(strict_type["primary_records"], ref=order["outcome_ref"])["facts"]["filled_lots"] = True
    try:
        s.replay(folder, "boolean_is_not_quantity", strict_type)
    except ValueError as exc:
        assert str(exc) == (
            "orders: outcome_ref не совпадает с типом, ключом или полями первичной записи"
        ), exc
    else:
        raise AssertionError("Логическое значение принято за количество")

    early = deepcopy(baseline)
    action = s.find(early["actions"], event_id=s.EVENT)
    action.update(delivered_at="2025-12-01T10:00:00-05:00", posted_at="2025-12-01T11:00:00-05:00")
    first, _ = s.replay(folder, "early_facts_without_basis", s.bind_primary(early))
    rejected = s.checked_target(first, 199, (
        "stock_delivery_before_entitlement", "stock_delivery_unverified", "cash_posting_before_entitlement",
        "cash_posting_unverified", "cash_availability_unverified",
    ))
    action.update(early_delivery_ref=s.reference("early-delivery-document", s.EVENT),
                  early_posting_ref=s.reference("early-cash-document", s.EVENT))
    first, _ = s.replay(folder, "early_facts_with_separate_basis", s.bind_primary(early))
    assert first[1]["admitted"] and first[1]["strict_paths"] == 200

    unknown = deepcopy(baseline)
    s.find(unknown["actions"], event_id=s.EVENT)["earned_at"] = "unknown"
    first, _ = s.replay(folder, "unknown_entitlement_time", s.bind_primary(unknown))
    unknown_time = s.checked_target(first, 199, ("entitlement_timing_unverified",))
    wrong_date = deepcopy(baseline)
    s.find(wrong_date["events"], event_id=s.EVENT)["effective_at"] = "2025-12-01T10:00:00-05:00"
    first, _ = s.replay(folder, "wrong_effective_time", s.bind_primary(wrong_date))
    wrong_time = s.checked_target(first, 199, ("entitlement_timing_unverified",))

    previous = {"price": "cta_primary_raw", "venue": "NYSE", "identity": "ticker_mapped", "close": "100"}
    supplemental = {"price": "cta_primary_raw", "venue": "XNYS", "identity": "dated", "source": "fixture",
                    "close": "100.00", "identity_ref": "fixture:dated"}
    assert enrich_price(previous, supplemental)["identity"] == "dated"

    return {"recognized_print_with_crossstats": True, "identity_supplement_with_mic": True,
            "daily_quote_is_not_a_print": quote,
            "boolean_quantity_rejected": True, "conflicting_primary_venues": venue_conflict,
            "early_without_basis": rejected,
            "early_with_separate_basis": True, "unknown_entitlement_time": unknown_time,
            "wrong_effective_time": wrong_time}


def check_book(folder, baseline):
    late = deepcopy(baseline)
    late["books"][0]["opened_at"] = s.ENTRY + "T23:59:00-05:00"
    first, _ = s.replay(folder, "opening_after_trade", s.bind_primary(late))
    assert first[1]["strict_paths"] == 200 and not first[1]["account_complete"]

    pending = deepcopy(baseline)
    pending["books"][0]["pending_order_ids"] = [s.DEFERRED_ORDER]
    order = s.order(s.DEFERRED_ORDER, s.TARGET, s.TERMINAL, "sell", "2026-02-03", "2026-02-04")
    order["registration_ref"] = ""
    pending["orders"].append(order)
    pending["order_plans"].append(s.plan(s.TARGET, s.TERMINAL, s.DEFERRED_ORDER))
    first, _ = s.replay(folder, "unproved_carry", s.bind_primary(pending))
    assert first[1]["strict_paths"] == 200 and not first[1]["account_complete"]
    return {"book_after_first_actions_rejected": True, "pending_transfer_without_evidence_rejected": True}


def run():
    control = s.run()
    assert control["strict_width_sequence"] == [200, 199, 200]
    assert control["status_removed"]["reasons"] == ["trade_status_unverified"]
    with TemporaryDirectory(prefix="s48-r1-controls-") as directory:
        folder = Path(directory)
        baseline = s.fixture()
        return {
            "width_sequence": control["strict_width_sequence"], "status_loss": control["status_removed"],
            "hq_cases": check_counterexamples(folder), "record_controls": check_related_proofs(folder, baseline),
            "book_controls": check_book(folder, baseline),
        }


if __name__ == "__main__":
    print(json.dumps(run(), ensure_ascii=False, sort_keys=True, indent=2))

"""Независимый повтор критериев S48-R1 и реального CLI на изолированной копии ввода."""

import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import csv
import gzip
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

from research.completion.s48_admission import synthetic as s
from research.completion.s48_admission.confirmations import check_scope
from research.completion.s48_admission.engine import book_action_reasons, summarize_window
from research.completion.s48_hq_review import probe


STAGE = Path("research/completion/s48_admission")
TARGET = "CUSIP.001055102"
PUBLIC_KEY = "U0001"
SIGNAL, ENTRY, EXIT = "2023-09-29", "2023-10-02", "2023-11-01"


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def encode(path, body):
    path.write_text(json.dumps(body, ensure_ascii=False, sort_keys=True), encoding="utf-8")
    return digest(path)


def observe(folder, label, data):
    try:
        windows, evidence = s.load_fixture(folder, label, data)
        paths, result = summarize_window(windows[0], evidence, width=200)
    except ValueError as exc:
        return {"error": str(exc)}
    reasons = paths[s.TARGET][1] + book_action_reasons(windows[0], evidence)
    return {**result, "reasons": sorted({r[1] for r in reasons})}


def must_fail(result, fragments):
    if "error" in result:
        assert any(token.casefold() in result["error"].casefold() for token in fragments), result
    else:
        assert not result["account_complete"] and not result["admitted"], result
        assert any(token in result["reasons"] for token in fragments), result


def eight(folder):
    results = probe.run(folder)
    assert len(results) == 9
    assert results["positive"] == {
        "strict_paths": 200, "width_pass": True, "account_complete": True, "admitted": True, "reasons": []
    }
    assert results["missing_registration_201"] == {
        "strict_paths": 200, "width_pass": True, "account_complete": False, "admitted": False,
        "reasons": ["order_registration_unverified"],
    }
    assert results["crossstats_url"] == {
        "strict_paths": 199, "width_pass": False, "account_complete": False, "admitted": False,
        "reasons": ["market_print_unverified"],
    }
    fragments = {
        "blank_opening": "opening_ref",
        "blank_outcome": "outcome_ref",
        "other_fill": "outcome_ref",
        "delivery_before_merger": "stock_delivery_ref",
        "cash_before_merger": "posting_ref",
        "wrong_event_link": "не соответствует выпуску",
    }
    for case, reason in fragments.items():
        assert reason in results[case].get("input_error", ""), (case, results[case])
    return results


def economic_checks(folder):
    results = {}
    baseline = s.fixture()
    good = observe(folder, "full_book", baseline)
    assert good["admitted"] and good["strict_paths"] == 200 and good["account_complete"]
    # Сначала факты в обеих сторонах совпадают, затем меняется лишь наличие отдельного основания.
    data = deepcopy(baseline)
    action = data["actions"][0]
    action.update(delivered_at="2025-12-09T10:00:00-05:00",
                  posted_at="2025-12-09T10:01:00-05:00", available_at="2025-12-09T10:02:00-05:00")
    results["early_both"] = observe(folder, "early_both", s.bind_primary(data))
    must_fail(results["early_both"], ("stock_delivery_before_entitlement", "cash_posting_before_entitlement"))
    for ref, case in (("early_delivery_ref", "delivery_basis_only"),
                      ("early_posting_ref", "both_early_bases")):
        action[ref] = "independent://authority/" + ref
        results[case] = observe(folder, case, s.bind_primary(data))
    must_fail(results["delivery_basis_only"], ("cash_posting_before_entitlement",))
    assert results["both_early_bases"]["admitted"] and not results["both_early_bases"]["reasons"]

    data = deepcopy(baseline)
    action = data["actions"][0]
    data["events"][0]["effective_at"] = "2025-12-01T10:00:00-05:00"
    action.update(earned_at="2025-12-01T10:00:00-05:00", delivered_at="2025-12-01T10:01:00-05:00",
                  posted_at="2025-12-01T10:02:00-05:00", available_at="2025-12-01T10:03:00-05:00")
    results["contradictory_effective_at"] = observe(folder, "contradictory_effective_at", s.bind_primary(data))
    must_fail(results["contradictory_effective_at"], ("основан", "эффектив", "дата", "effective",
                                                      "stock_delivery_before_entitlement", "entitlement_timing_unverified"))

    data = deepcopy(baseline)
    data["actions"][0]["earned_at"] = "unknown"
    results["unknown_earned_at"] = observe(folder, "unknown_earned_at", s.bind_primary(data))
    must_fail(results["unknown_earned_at"], ("основан", "время", "earned", "right_unverified", "entitlement_timing_unverified"))

    data = deepcopy(baseline)
    data["books"][0]["opened_at"] = s.ENTRY + "T23:59:00-05:00"
    try:
        windows, extra = s.load_fixture(folder, "opening_too_late", s.bind_primary(data))
        check_scope(extra, windows)
    except ValueError as exc:
        results["opening_too_late"] = {"error": str(exc)}
    else:
        results["opening_too_late"] = observe(folder, "opening_too_late", data)
    must_fail(results["opening_too_late"], ("открыти", "opening", "входа"))

    data = deepcopy(baseline)
    pending_id = "independent-unverified-transfer"
    data["books"][0]["pending_order_ids"] = [pending_id]
    pending = s.order(pending_id, s.TARGET, s.TERMINAL, "sell", "2026-02-03", "2026-02-04")
    pending["registration_ref"] = ""
    data["orders"].append(pending)
    data["order_plans"].append(s.plan(s.TARGET, s.TERMINAL, pending_id))
    results["unverified_transfer"] = observe(folder, "unverified_transfer", s.bind_primary(data))
    must_fail(results["unverified_transfer"], ("перенос", "deferred", "pending", "order_registration_unverified", "pending_transfer_unverified"))

    for field, update in (("account", "wrong-account"), ("issue", s.ISSUES[1]), ("side", "sell"),
                          ("lots", 9), ("outcome_at", "2025-12-01T15:40:00-05:00")):
        data = deepcopy(baseline)
        order = s.find(data["orders"], order_id=f"entry-{s.TARGET}")
        order[field] = update
        result = observe(folder, "wrong_order_" + field, data)
        assert not result.get("admitted") and "error" in result, (field, result)
        results["wrong_order_" + field] = result
    data = deepcopy(baseline)
    for quote in data["markets"]:
        if (quote["issue"], quote["session"]) == (s.TARGET, s.SHARED):
            quote["source"] = "https://ftp.nyse.com/cts_summary_files/CTA.Summary.EODSUM.20260102.csv"
    results["eodsum_is_not_a_print"] = observe(folder, "eodsum_is_not_a_print", s.bind_primary(data))
    must_fail(results["eodsum_is_not_a_print"], ("принт", "EODSUM", "market_print_unverified"))

    data = deepcopy(baseline)
    for quote in data["markets"]:
        if (quote["issue"], quote["session"]) == (s.TARGET, s.SHARED):
            quote["venue"] = "XNAS"
    results["different_primary_venues"] = observe(folder, "different_primary_venues", s.bind_primary(data))
    must_fail(results["different_primary_venues"], ("площад", "venue", "market_primary_venue_conflict"))

    data = deepcopy(baseline)
    for quote in data["markets"]:
        if (quote["issue"], quote["session"]) == (s.TARGET, s.SHARED):
            quote["status_at"] = quote["print_at"]
    results["same_timestamp_without_sequence"] = observe(folder, "same_timestamp_without_sequence",
                                                         s.bind_primary(data))
    must_fail(results["same_timestamp_without_sequence"], ("Порядок статуса", "trade_status_unverified"))

    data = deepcopy(baseline)
    order = s.find(data["orders"], order_id=f"entry-{s.TARGET}")
    order.update(lots=1, filled_lots=1)
    s.bind_primary(data)
    s.find(data["primary_records"], ref=order["outcome_ref"])["facts"]["filled_lots"] = True
    results["boolean_lots_in_primary"] = observe(folder, "boolean_lots_in_primary", data)
    must_fail(results["boolean_lots_in_primary"], ("outcome_ref", "лот", "количеств"))

    data = deepcopy(baseline)
    order = s.find(data["orders"], order_id=f"entry-{s.TARGET}")
    order["outcome_at"] = s.ENTRY + "T15:40:00-05:00"
    results["confirmed_fill_before_decision"] = observe(folder, "confirmed_fill_before_decision", s.bind_primary(data))
    must_fail(results["confirmed_fill_before_decision"], ("хронолог", "время", "отсеч"))
    marker = s.run()
    assert marker["strict_width_sequence"] == [200, 199, 200]
    assert marker["status_removed"]["reasons"] == ["trade_status_unverified"]
    assert marker["shared_boundary"]["physical_orders"] == 1
    assert marker["terminal"]["without_deferred"] == "diagnostic_terminal_ready"
    return {"economic": results, "synthetic": marker["strict_width_sequence"]}


def external_market(day, records):
    mark = {"signal": SIGNAL, "issue": TARGET, "session": day, "venue": "XNYS",
            "source": "synthetic://isolated-review/venue", "print_ref": f"review-print-{day}",
            "print_at": day + "T16:00:00-04:00", "price": "101.23", "size": 20,
            "listing": "dated", "trade_status": "not_halted", "correction_chain": "confirmed",
            "status_at": day + "T15:59:59-04:00"}
    subject = {k: mark[k] for k in ("issue", "session", "venue")}
    trade = subject | {k: mark[k] for k in ("print_ref", "print_at")}
    mark["listing_ref"] = f"review-listing-{day}"
    mark["status_ref"] = f"review-status-{day}"
    mark["correction_ref"] = f"review-corrections-{day}"
    for field, kind, fact in (
        ("listing_ref", "primary_listing", subject | {"listing": "dated"}),
        ("print_ref", "venue_trade", trade | {k: mark[k] for k in ("source", "price", "size")}),
        ("status_ref", "pre_print_status", trade | {k: mark[k] for k in ("trade_status", "status_at")}),
        ("correction_ref", "trade_corrections", trade | {"correction_chain": "confirmed"}),
    ):
        ref = mark[field]
        records.append({"ref": ref, "kind": kind, "source": mark["source"], "record_id": f"raw-{ref}", "facts": fact})
    return mark


def external_volume(day, records):
    ref = f"review-volume-{day}"
    subject = {"issue": TARGET, "session": day, "crossstats_volume": 123987}
    records.append({"ref": ref, "kind": "cross_volume", "source": "https://nasdaqtrader.com/Files/crosses/CrossStats.txt",
                    "record_id": f"raw-{ref}", "facts": subject})
    return subject | {"signal": SIGNAL, "crossstats": True, "crossstats_ref": ref}


def external_identity(records):
    scope = {"issue": TARGET, "session": EXIT, "venue": "XNYS"}
    mark = {"price": "cta_primary_raw", "source": "synthetic://isolated-review/mark",
            "identity": "dated", "close": "101.23"}
    refs = {"mark_ref": "independent-mark-exit", "identity_ref": "independent-isin-exit"}
    for field, kind, fact in (
        ("mark_ref", "daily_mark", scope | {key: mark[key] for key in ("source", "price", "close")}),
        ("identity_ref", "dated_identity", scope | {"identity": "dated"}),
    ):
        ref = refs[field]
        records.append({"ref": ref, "kind": kind, "source": mark["source"], "record_id": f"raw-{ref}", "facts": fact})
    return scope | mark | refs | {"signal": SIGNAL}


def seek_cells(path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return {r["session"]: r for r in csv.DictReader(f) if r["signal"] == SIGNAL
                and r["issue"] == PUBLIC_KEY and r["session"] in {ENTRY, EXIT}}


def protected_hashes(repo):
    files = sorted((repo / STAGE / "result").iterdir())
    return {p.name: digest(p) for p in files if p.is_file()}


def execute_cli(repo, transfer, cta, folder, case, markets, records, failure=None, tamper=False, prices=None):
    scratch = folder / case
    scratch.mkdir()
    source_path = scratch / "primary.json"
    source_hash = encode(source_path, records)
    supplied = scratch / "confirmations.json"
    supplied_hash = encode(supplied, {
        "markets": markets, "prices": prices or [],
        "primary_sources": [{"file": source_path.name, "sha256": source_hash}],
    })
    if tamper:
        source_path.write_bytes(source_path.read_bytes() + b"\n")
    output = scratch / "separate-out"
    command = [sys.executable, "-B", "-m", "research.completion.s48_admission.run", "--transfer", str(transfer),
               "--cta", str(cta), "--confirmations", str(supplied), "--confirmations-sha256", supplied_hash,
               "--out", str(output)]
    completed = subprocess.run(command, cwd=repo, capture_output=True, text=True, timeout=600)
    if failure:
        assert completed.returncode and failure in completed.stderr and not output.exists(), (
            case, completed.returncode, completed.stderr, list(scratch.iterdir()),
        )
        return {"result": "refused", "reason": failure, "out_exists": False}
    assert completed.returncode == 0, (case, completed.returncode, completed.stderr)
    report = json.loads((output / "receipt.json").read_bytes())
    assert report["extra_evidence_sha256"] == supplied_hash
    assert report["admitted_intervals"] == report["strict_paths"] == report["account_complete_intervals"] == 0
    assert report["october_replay"]["cells"] == 7199 and report["october_replay"]["events"] == 108
    old = seek_cells(repo / STAGE / "result/sessions.csv.gz")
    new = seek_cells(output / "sessions.csv.gz")
    assert set(old) == set(new) == {ENTRY, EXIT}
    assert {k for k in old[ENTRY] if new[ENTRY][k] != old[ENTRY][k]} == {"crossstats"}
    assert new[ENTRY]["market_print"] == "observed" and new[ENTRY]["market_source"] == old[ENTRY]["market_source"]
    assert new[ENTRY]["crossstats"] == new[EXIT]["crossstats"] == "True"
    assert new[EXIT]["market_print"] == "observed" and new[EXIT]["trade_status"] == "not_halted"
    assert new[EXIT]["corrections"] == "confirmed" and new[EXIT]["order_outcome"] == "unknown"
    assert new[EXIT]["market_source"] == "synthetic://isolated-review/venue"
    if prices:
        assert old[EXIT]["identity"] == "ticker_mapped" and new[EXIT]["identity"] == "dated"
        assert old[EXIT]["price_source"] == new[EXIT]["price_source"]
    repeated = subprocess.run(command + ["--check"], cwd=repo, capture_output=True, text=True, timeout=600)
    assert repeated.returncode == 0, repeated.stderr
    return {"result": "confirmed", "out_check": repeated.returncode == 0, "package_sha256": supplied_hash,
            "older_print_unchanged": True, "strategy_order_not_created": True,
            "verdict": f"{report['admitted_intervals']}/{report['intervals']}"}


def cli_checks(repo, transfer, cta, folder):
    original = protected_hashes(repo)
    records = []
    volume_entry = external_volume(ENTRY, records)
    approved = [volume_entry, external_market(EXIT, records) | external_volume(EXIT, records)]
    conflict_records = []
    conflict = [external_market(ENTRY, conflict_records)]
    assert seek_cells(repo / STAGE / "result/sessions.csv.gz")[ENTRY]["market_print"] == "observed"
    incomplete = [{"signal": SIGNAL, "issue": TARGET, "session": EXIT, "trade_status": "not_halted",
                   "source": "synthetic://unrelated/status"}]
    cases = (
        ("legal", approved, records, None, False, [external_identity(records)]),
        ("incomplete", incomplete, [], "Неполная запись", False),
        ("conflict", conflict, conflict_records, "Конфликт подтвержденного ID принта", False),
        ("wrong_export_hash", approved, records, "Не совпал SHA-256 первичного источника", True),
    )
    with ThreadPoolExecutor(max_workers=2) as pool:
        pending = {case[0]: pool.submit(execute_cli, repo, transfer, cta, folder, *case) for case in cases}
        result = {key: job.result() for key, job in pending.items()}
    assert original == protected_hashes(repo)
    return {**result, "old_bytes_equal": True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    parser.add_argument("--transfer", type=Path, default=Path("/Users/asbolgov/Documents/ChatGPT/вкр"))
    parser.add_argument("--cta", type=Path, default=Path("/private/tmp/vkr-s01-48-cta.OeG9xR"))
    parser.add_argument("--revision")
    parser.add_argument("--cli", action="store_true")
    parser.add_argument("--only-cli", action="store_true")
    args = parser.parse_args()
    sha = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=args.repo, text=True).strip()
    if args.revision:
        assert args.revision == sha
    with TemporaryDirectory(prefix="s48-r1-verify-") as tmp:
        folder = Path(tmp)
        findings = {"revision": sha}
        if not args.only_cli:
            findings |= {"probe": eight(folder), **economic_checks(folder)}
        if args.cli or args.only_cli:
            findings["cli"] = cli_checks(args.repo, args.transfer, args.cta, folder)
        print(json.dumps(findings, ensure_ascii=False, indent=2, sort_keys=True))


if __name__ == "__main__":
    main()

"""Совместное применение подтвержденных полей к записям США, без формирования сделок"""

import csv
import importlib.util
import sys
from collections import defaultdict
from fractions import Fraction
from pathlib import Path

P = Path(__file__).resolve().parents[1]
SHARED = P / "shared"
RESULTS = P / "results"
MICRO = 1_000_000


def role(name):
    spec = importlib.util.spec_from_file_location("r120_" + name, RESULTS / name / "api.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = mod
    spec.loader.exec_module(mod)
    return mod


exchange, books, issuer = map(role, ("sol_1", "sol_2", "sol_3"))


def read(name, folder=SHARED):
    with (folder / (name + ".csv")).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def saved(name, table):
    return read(table, RESULTS / name / "output")


def check(ok, key):
    if not ok:
        raise ValueError(f"STOP {key}")


def index(rows, *cols):
    keyed = {}
    for row in rows:
        key = tuple(row[c] for c in cols)
        check(key not in keyed, ("повтор", key))
        keyed[key] = row
    return keyed


def cell(value):
    return "UNKNOWN" if value is None else str(value)


def changes(rows, sources):
    """Проверка уникальности и связи с выпуском. Только ретроспективное применение"""
    index(rows, "case_id", "field")
    docs = {
        (r["case_id"], r["evidence_id"])
        for r in sources
        if r["url"].startswith("https://") and r["locator"] and r["fact"]
    }
    for item in rows:
        key = item["case_id"], item["evidence_id"]
        check(item["scope"] == "RETROSPECTIVE", key)
        if item["status"] == "DOCUMENTED":
            check(key in docs and item["new"] not in ("UNKNOWN", ""), key)
        else:
            check(item["status"] == "UNKNOWN" and item["new"] == "UNKNOWN", key)
    return rows


def corrections(*names):
    return changes(
        [r for name in names for r in saved(name, "patches")],
        [r for name in names for r in saved(name, "sources")],
    )


def fe(patches):
    strict = read("strict_fe")
    checked = index(issuer.apply_strict_fe(strict, patches), "model")
    need = index(read("needs"), "symbol")["FE",]
    out = []
    for row in strict:
        m = row["model"]
        fact = checked[m,]
        entry = {
            "model": m,
            "issue": need["issue"],
            "origin": row["origin"],
            "prior": row["quantity_at_origin"],
            "source_rate_usd_per_share": need["source_rate_usd_per_share"],
            "source_due": row["planned_date"],
        }
        dates = [entry["origin"], row["first_decision_date"], "2020-03-03"]
        cal = [{"model": m, "date": t} for t in dates]
        daily, keys, _ = books.ledger_with_audit([entry], [], cal, patches)
        (key,) = keys
        for d in daily[1:]:
            check(
                d["rights_micro"]
                == MICRO * fact["nominal_receivable_usd"]
                == MICRO * Fraction(row["amount_usd"]),
                m,
            )
            check(d["paid_micro"] == d["available_from_prior_micro"] == 0, m)
            out.append(
                {
                    "model": m,
                    "date": d["date"],
                    "strict": row["decision_status"],
                    "quantity": entry["prior"],
                    "record_date": fact["record_date"],
                    "due": key["due"],
                    "rate_status": key["rate_status"],
                    "carry": key["status"],
                    "nominal_micro": d["rights_micro"],
                    "available_micro": d["available_from_prior_micro"],
                }
            )
    return out


def r68(patches):
    entries, paid, reference = map(read, ("accruals", "settlements", "reference"))
    cal = [{k: d[k] for k in ("model", "date")} for d in reference]
    original, old, _ = books.ledger_with_audit(entries, paid, cal, [])
    daily, keys, known = books.ledger_with_audit(entries, paid, cal, patches)
    unpaid, _, _ = books.ledger_with_audit(entries, [], cal, patches)
    check(daily == original, "в R120 поправки не меняют денежных сумм")
    check(len(entries) == len(keys) == 420 and len(paid) == 379 and len(daily) == 759, "охват")
    refs = index(reference, "model", "date")
    available = defaultdict(int)
    out = []
    for d, confirmed, carry in zip(daily, known, unpaid, strict=True):
        m, t = d["model"], d["date"]
        ref = refs[m, t]
        check(confirmed["known_available_from_prior_micro"] == available[m], (m, t))
        available[m] += confirmed["known_paid_micro"]
        check(carry["available_from_prior_micro"] == carry["paid_micro"] == 0, (m, t))
        flags = {}
        for field in ("earned_micro", "paid_micro", "rights_micro"):
            if not ref[field]:
                flags[field] = "NO_REFERENCE"
            elif d[field] is None:
                flags[field] = "UNKNOWN"
            else:
                check(d[field] == Fraction(ref[field]), (m, t, field))
                flags[field] = "MATCH"
        out.append(
            {
                **d,
                **confirmed,
                "without_receipts_micro": carry["rights_micro"],
                **{k.removesuffix("_micro") + "_check": v for k, v in flags.items()},
            }
        )
    changes_by_key = []
    for before, after in zip(old, keys, strict=True):
        if not after["case_id"]:
            check(before == after, "изменен посторонний ключ")
            continue
        changes_by_key.append(
            {
                "model": after["model"],
                "case_id": after["case_id"],
                "prior": after["prior"],
                "before_rate_status": before["rate_status"],
                "after_rate_status": after["rate_status"],
                "before_due_status": before["due_status"],
                "after_due_status": after["due_status"],
                "before_micro": before["accrued_micro"],
                "after_micro": after["accrued_micro"],
                "posted_micro": after["posted_micro"],
                "available_date": after["available_date"],
                "state": after["status"],
            }
        )
    check(len(changes_by_key) == 6, "FE и T")
    return out, changes_by_key


def normalized_bounds():
    """Дата в старом архиве не служит доказательством последней сделки"""
    rows = read("bounds")
    cutoffs = index(read("cutoffs"), "event_id")
    for row in rows:
        event = row["event_id"]
        legacy = row["confirmed_last_trade"] or None
        row["archive_reference_date"] = legacy
        row["last_positive_prc_date"] = None
        if (event,) in cutoffs:
            reported = cutoffs[event,]["last_positive_prc_date"]
            check(reported == legacy, (event, "дата отметки"))
            row["last_positive_prc_date"] = reported
        # Вход программы допускает сюда только подтвержденную дату последней сделки
        row["confirmed_last_trade"] = "UNKNOWN"
    return index(rows, "event_id")


def conversions(patches):
    bounds = normalized_bounds()
    terms = index(read("conversions"), "event_id")
    check(terms.keys() == bounds.keys() and len(terms) == 10, "состав обменов")
    check(all((r["case_id"],) in terms for r in patches), "посторонний обмен")
    estimates = index(saved("sol_4", "availability"), "case_id", "date")
    effects = index(
        (
            r
            for r in saved("astra", "openings")
            if r["basis"] == "PER_ONE_ELIGIBLE_SHARE" and r["scope"] == "RETROSPECTIVE"
        ),
        "case_id",
        "day",
    )
    check(len(effects) == 6 and effects.keys() == estimates.keys(), "фазы трех обменов")
    records = []
    for (event,), term in terms.items():
        b = bounds[event,]
        issue = term["issue"]
        source = exchange.resolve_terms(term, b, [])
        applied = exchange.resolve_terms(term, b, patches)
        qrecord = 1 if term["record"] else None
        account = {"positions": {issue: 1}, "available": {}, "free_cash": Fraction(0)}
        for day in dict.fromkeys((term["gap"], applied["economic_from"].isoformat())):
            before = exchange.convert(term, b, day, 1, qrecord, [])
            account, a = exchange.apply_conversion(account, term, b, day, qrecord, patches)
            again, _ = exchange.apply_conversion(account, term, b, day, qrecord, patches)
            check(account == again, (issue, "повторное списание"))
            check(
                a == before and not a["successor_available_delta"] and not a["free_cash_delta"],
                (issue, day),
            )
            journal = account["conversions"][event]
            check((issue in account["positions"]) == (a["state"] == "PENDING"), (issue, "остаток"))
            is_gap = day == term["gap"]
            if (event, day) in effects:
                fx, quote = effects[event, day], estimates[event, day]
                check(fx["state"] == a["state"] == quote["economic_state_at_open"], (issue, day))
                # В журнале до перехода нет проводки даже по нулевой части обмена
                if a["state"] == "PENDING":
                    check(journal["claims"] is None and journal["posted_on"] is None, issue)
                    for field in exchange.CLAIMS:
                        component = "cash" if field == "cash_claim" else "ratio"
                        if field != "special_claim":
                            check(a[field] == (0 if applied[component] == 0 else None), (issue, field))
                        a[field] = None
                for field in ("whole_claim", "fraction_claim", "cash_claim"):
                    check(cell(a[field]) == fx[field], (issue, day, field))
                check(quote["cash_claim_usd_per_old_share"] == cell(a["cash_claim"]), issue)
                qty = None if a["whole_claim"] is None else a["whole_claim"] + a["fraction_claim"]
                check(quote["successor_claim_per_old_share"] == cell(qty), issue)
                check(
                    fx["old_cusip"] == journal["old_cusip"]
                    and fx["successor_cusip"] == (journal["successor_cusip"] or "NOT_APPLICABLE"),
                    issue,
                )
                check(quote["regular_close_usable"] == quote["execution_allowed"] == "False", issue)
                check(
                    cell(b["last_positive_prc_date"]) == quote["prior_positive_price_reference_date"], issue
                )
                check(
                    applied["last_trade_date"] is None and journal["base"]["last_trade_date"] is None, issue
                )
                if is_gap:
                    check(quote["gap_price_kind"] == cell(applied["gap_price_kind"]), issue)
            records.append(
                dict(
                    event_id=event,
                    day=day,
                    per_eligible_old_share=1,
                    old_cusip_before=source["old_cusip"],
                    old_cusip=journal["old_cusip"],
                    successor_cusip=journal["successor_cusip"] if term["successor"] else "NOT_APPLICABLE",
                    fraction_rule=journal["fraction_rule"] if term["successor"] else "NOT_APPLICABLE",
                    archive_reference_date=b["archive_reference_date"],
                    last_positive_prc_date=b["last_positive_prc_date"],
                    last_trade_date=applied["last_trade_date"],
                    gap_price_kind=applied["gap_price_kind"],
                    gap_close_usd=applied["gap_close_usd"],
                    state_before=before["state"],
                    **a,
                    retained=account["positions"].get(issue, 0),
                )
            )
    return records


def run(target):
    dv = corrections("sol_3")
    stock = corrections("astra", "sol_4")
    daily, events = r68(dv)
    tables = {
        "r43_fe": fe(dv),
        "r68": daily,
        "events": events,
        "exchanges": conversions(stock),
        "applied": [p for p in dv + stock if p["status"] == "DOCUMENTED"],
    }
    target.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (target / (name + ".csv")).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=rows[0], lineterminator="\n")
            writer.writeheader()
            writer.writerows({k: cell(v) for k, v in row.items()} for row in rows)


if __name__ == "__main__":
    run(Path(sys.argv[1]))

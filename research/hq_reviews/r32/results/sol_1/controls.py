"""Сверка шести диагностик с коротким контролем после приема"""

from fractions import Fraction
import json
from math import ceil, floor

from .consumer import receive
from .sources import HQ, PILOT, SLOT_KEY, digest, encode, require


RECEIPTS = ("slot", "path", "model", "signal", "scope", "authorization", "status", "arithmetic",
            "source_sol1_status", "source_reason", "provenance_status", "submission_status",
            "certificates", "quantities", "nonzero", "quantity_match", "reserve_match",
            "settled_usd", "reserve_before_usd", "reserve_after_usd", "free_after_reserve_usd",
            "decisions", "kelly", "markowitz", "real_decisions", "real_kelly", "real_markowitz",
            "inventory_sha256", "bound_sha256", "previous_document_sha256", "before_sha256", "prefix_sha256",
            "previous_end_sha256", "begin_sha256", "end_sha256", "targets_sha256", "decision_sha256", "origin_sha256")


def _compare(job, result, journal, orders):
    slot = job["slot"]
    key = tuple(slot[name] for name in SLOT_KEY)
    table = result["rows"]
    received = {row["security_id"]: row for row in table}
    expected = {row["security_id"]: row for row in journal if row["slot"] == slot["slot"]}
    fixed = {row["security_id"]: row for row in orders
             if (row["model"], row["signal"], row["execution"]) == (slot["model"], slot["signal"], slot["execution"])}
    require(len(received) == len(table) and received.keys() == expected.keys(), key, "неполный состав диагностики")
    reserve_before, reserve_after = Fraction(), Fraction()
    for sid, row in expected.items():
        amount, sent, price = int(row["raw"]), int(row["sent"]), Fraction(row["mark_usd"])
        limit = floor(105*price) if amount > 0 else ceil(95*price) if amount < 0 else 0
        actual = received[sid]
        require((actual["raw"], actual["cash_limited"], actual["limit_cents"]) == (amount, sent, limit),
                (*key, sid), "разошлись количества или предел цены")
        if amount > 0:
            reserve_before += Fraction(amount*limit*10003, 1_000_000)
        if sent > 0:
            reserve_after += Fraction(sent*limit*10003, 1_000_000)
    require(fixed.keys() == {r["security_id"] for r in table if r["cash_limited"]}
            and all((int(row["signed_order"]), Fraction(row["order_limit_usd"])*100) ==
                    (received[sid]["cash_limited"], received[sid]["limit_cents"]) for sid, row in fixed.items()),
            key, "расходятся ненулевые строки R25")
    settled = Fraction(job["account"].state["settled_usd"])
    cash = result["cash"]
    values = (settled, reserve_before, reserve_after, settled-reserve_after)
    fields = ("settled_usd", "before_reserve_usd", "after_reserve_usd", "free_after_reserve_usd")
    require(tuple(Fraction(cash[name]) for name in fields) == values and reserve_after <= settled,
            key, "резервы отличаются от независимого расчета")
    return len(received), len(fixed), values


def archive(fixtures, requests):
    results = [receive(fixtures.inputs.root, **request) for request in requests]
    # Контроли количества и денежного резерва открываются после расчета
    journal = fixtures.rows(f"{HQ}/r29/results/sol_1/output/submission_journal.csv")
    orders = fixtures.rows(f"{PILOT}/full/orders.csv", fixtures.api.ORDERS)
    require(len(journal) == 106 and len(orders) == 64, ("control",), "неполный короткий контроль")
    receipts = []
    for job, result in zip(requests, results, strict=True):
        slot = job["slot"]
        name = slot["slot"]
        require(result.keys() == {"scope", "authorization", "rows", "cash"} and
                (result["scope"], result["authorization"]) == ("TEST_ONLY", "NOT_GRANTED"),
                (name,), "диагностика содержит постороннюю выдачу")
        count, nonzero, amounts = _compare(job, result, journal, orders)
        source = fixtures.handoff[name]
        require((count, nonzero) == (int(source["quantities"]), int(source["fixed_orders_matched"])),
                (name,), "новые количества не совпали с контролем штаба")
        parts = job["delivery"]
        origin = json.loads(parts["origin"])
        begin, end = origin["begin"], origin["end"]
        fields = {k: slot[k] for k in ("slot", "path", "model", "signal")}
        settled, reserve_before, reserve_after, free = map(fixtures.samples.ledger.text, amounts)
        receipts.append(dict(
            **fields, scope=result["scope"], authorization=result["authorization"], status="PASS", arithmetic="PASS",
            source_sol1_status=source["sol1_status"], source_reason=source["reason"],
            provenance_status="UNKNOWN", submission_status="STOP", certificates=len(end["cases"]),
            quantities=count, nonzero=nonzero, quantity_match="MATCH", reserve_match="MATCH",
            settled_usd=settled, reserve_before_usd=reserve_before, reserve_after_usd=reserve_after,
            free_after_reserve_usd=free, **begin["remaining"], **{f"real_{k}":job["real_limit"][k] for k in job["real_limit"]},
            inventory_sha256=job["inventory_sha256"], bound_sha256=begin["inputs"]["bound_sha256"],
            previous_document_sha256=job["previous_document_sha256"] or "",
            before_sha256=fixtures.prefixes[name]["before_sha256"], prefix_sha256=job["prefix_sha256"],
            previous_end_sha256=begin["previous_sha256"] or "", begin_sha256=digest(encode(begin)),
            end_sha256=digest(encode(end)), targets_sha256=digest(parts["targets"]),
            decision_sha256=digest(parts["decision"]), origin_sha256=digest(parts["origin"]),
        ))
    require(len(receipts) == 6 and sum(row["quantities"] for row in receipts) == 106
            and sum(row["nonzero"] for row in receipts) == 64, ("control",), "неполная сверка шести передач")
    return receipts

"""Искусственные проверки подачи на независимых счетах"""

from dataclasses import replace
from decimal import Decimal
from fractions import Fraction

from .sources import DECISION, ORDERS, PACKETS, TARGETS, Refusal, digest, require, rows, table
from .submission import JOURNAL, submit


FIELDS = ("case", "path", "model", "signal", "expected", "status", "issue", "cash_usd",
          "order_count", "journal_rows", "raw", "sent", "limit_usd", "key", "reason")


def isolated(sources, *, cash="100.03", goal=0, inactive=False, path="nominal"):
    slot, = (row for row in sources.slots() if row["signal"] == "2020-02-28"
             and row["model"] == "H" and row["path"] == path)
    book = {name: slot[name] for name in ("model", "signal")}
    ids = [f"EXAMPLE-{i:02}" for i in range(1, 17)]
    held, marks, targets = [], [], []
    for sid in ids + (["EXAMPLE-EXIT"] if inactive else []):
        quantity = 2 if sid == "EXAMPLE-EXIT" else 0
        held.append(dict(book, security_id=sid, held_shares=str(quantity), mark_usd="95.24"))
        marks.append(dict(signal=slot["signal"], security_id=sid, active="0" if quantity else "1",
                          mark_usd="95.24", signal_at_utc=f"{slot['signal']}T23:00:00+00:00",
                          next_session=slot["execution"]))
        targets.append(dict(book, security_id=sid, rule_status="CELL",
                            target_shares=str(goal if sid == ids[0] else 0)))
    nav = Decimal(cash) + Decimal("0.03") + Decimal("0.03") + (Decimal("190.48") if inactive else 0)
    state = dict(book, nav_usd=str(nav), settled_usd=cash, unsettled_usd="0.03", rights_usd="0.03")
    return slot, sources.module(DECISION).DecisionInput(state, tuple(held), tuple(marks)), targets


def observe(sources, name, slot, decision, targets, *, status="PASS", pin=None, count=0,
            raw="", sent="", limit="", issue="EXAMPLE-01", reason=""):
    payload = table(targets, TARGETS)
    stamp = digest(payload) if pin is None else pin
    record = dict(case=name, path=slot["path"], model=slot["model"], signal=slot["signal"],
                  expected=status, issue=issue, cash_usd=decision.state["settled_usd"],
                  order_count="", journal_rows="", raw="", sent="", limit_usd="", key="", reason="")
    try:
        result = submit(sources.root, slot, decision, payload, stamp)
    except Refusal as error:
        require(error.status == status and reason in str(error), ("cases", name), str(error))
        record.update(status=error.status, key="/".join(map(str, error.key)), reason=str(error))
        return record, None
    require(status == "PASS", ("cases", name), "ожидался отказ")
    order, packet = rows(result["orders"], ORDERS), rows(result["packets"], PACKETS)
    journal = rows(result["journal"], JOURNAL)
    match, = (row for row in journal if row["security_id"] == issue)
    require(result["path"] == slot["path"] and result["slot"] == slot["slot"] and
            len(order) == count and len(packet) == 1 and packet[0]["order_count"] == str(count) and
            len(journal) == len(targets) and (match["raw"], match["sent"], match["limit_usd"]) == (raw, sent, limit),
            ("cases", name), "не совпал контрольный объем или лимит")
    record.update(status="PASS", order_count=len(order), journal_rows=len(journal),
                  raw=raw, sent=sent, limit_usd=limit)
    return record, result


def examples(sources):
    slot, decision, targets = isolated(sources)
    yield observe(sources, "empty_packet", slot, decision, targets, raw="0", sent="0")[0]

    slot, decision, targets = isolated(sources, goal=1)
    limit = Fraction(100)
    require(limit * Fraction(10003, 10000) == Fraction(decision.state["settled_usd"]),
            ("cases", "cash_at_threshold"), "неверный точный резерв")
    record, at_threshold = observe(sources, "cash_at_threshold", slot, decision, targets, count=1,
                                   raw="1", sent="1", limit="100.00")
    yield record
    zero_slot, zero_decision, zero_targets = isolated(sources, goal=1, path="zero")
    record, zero = observe(sources, "same_bytes_other_path", zero_slot, zero_decision, zero_targets, count=1,
                           raw="1", sent="1", limit="100.00")
    require(all(at_threshold[key] == zero[key] for key in ("orders", "packets")) and
            at_threshold["journal"] != zero["journal"], ("cases", "path"), "потерян отдельный проход")
    yield record

    short_slot, short_decision, short_targets = isolated(sources, cash="100.02", goal=1)
    yield observe(sources, "one_cent_short", short_slot, short_decision, short_targets, raw="1", sent="0")[0]

    unknown = [dict(targets[0], rule_status="UNKNOWN", target_shares=""), *targets[1:]]
    yield observe(sources, "unproved_target", slot, decision, unknown, status="UNKNOWN", reason="не доказано")[0]
    holdings = (dict(decision.holdings[0], held_shares=""), *decision.holdings[1:])
    yield observe(sources, "unknown_position", slot, replace(decision, holdings=holdings), targets,
                  status="UNKNOWN", reason="неизвестно held_shares")[0]

    exit_slot, exit_decision, exit_targets = isolated(sources, cash="0.00", inactive=True)
    yield observe(sources, "inactive_exit", exit_slot, exit_decision, exit_targets, count=1,
                  raw="-2", sent="-2", limit="90.48", issue="EXAMPLE-EXIT")[0]
    nonzero_exit = [*exit_targets[:-1], dict(exit_targets[-1], target_shares="1")]
    yield observe(sources, "inactive_exit_nonzero_target", exit_slot, exit_decision, nonzero_exit,
                  status="STOP", reason="не обнуляет", issue="EXAMPLE-EXIT")[0]

    foreign = [dict(targets[0], model="B"), *targets[1:]]
    yield observe(sources, "foreign_book", slot, decision, foreign, status="STOP", reason="книга или дата")[0]
    other_date = [dict(targets[0], signal="2020-01-31"), *targets[1:]]
    yield observe(sources, "foreign_date", slot, decision, other_date, status="STOP", reason="книга или дата")[0]
    yield observe(sources, "duplicate_target", slot, decision, [*targets, targets[0]],
                  status="STOP", reason="повтор выпуска")[0]
    repeated = replace(decision, holdings=(*decision.holdings, decision.holdings[0]))
    yield observe(sources, "duplicate_position", slot, repeated, targets, status="STOP", reason="повтор выпуска")[0]
    yield observe(sources, "slot_swap", dict(slot, path="zero"), decision, targets,
                  status="STOP", reason="закрепленного расписания")[0]
    yield observe(sources, "stale_target_sha256", slot, decision, targets, pin="0"*64,
                  status="STOP", reason="SHA-256 отличается")[0]

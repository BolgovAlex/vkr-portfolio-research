"""Поставщик короткого примера и независимая сверка после завершения шага"""
import json

from . import pins
from research.hq_reviews.r31.results.astra.contract import (
    Calendar, coordinator, digest, encode, identity, require, unique,
)

pins.read(pins.ROOT, pins.PRIOR / "fixtures.py")
from research.hq_reviews.r31.results.astra import fixtures


def inputs(root, number):
    require(type(number) is int and 1 <= number <= 6, number, "short example")
    slots = Calendar(root).slots
    slot = slots[number-1]
    seals = pins.rows(root, pins.R32 / "prefixes.csv")
    row = seals[number-1]
    require(row["slot"] == slot["slot"] and row["scope"] == "TEST_ONLY"
            and row["authorization"] == "NOT_GRANTED", number, "prefix row")
    previous, end = None, None
    if slot["previous_slot"]:
        i = int(slot["previous_slot"])-1
        links = pins.rows(root, pins.HQ / "r30/results/sol_2/output/handoffs.csv")
        link = unique(links, slot["model"], slot["signal"])
        require(link["path"] == slot["path"] and link["previous_slot"] == slots[i]["slot"], number, "link")
        previous = dict(slot=slots[i], snapshot_sha256=link["snapshot_sha256"],
                        inventory_sha256=link["inventory_sha256"])
        end = seals[i]["end_sha256"]
    packet = fixtures.samples.packet(root, slot, "OWN")
    proofs = fixtures.recorded(root, slot)
    options = dict(attempt_sha256=pins.SPEC["attempt_sha256"], previous_sha256=end,
                   prefix_sha256=row["before_sha256"] or None, environment=coordinator.environment(root),
                   previous=previous, previous_document_sha256=row["previous_document_sha256"] or None,
                   real_limit=dict(decisions=0, kelly=0, markowitz=0),
                   runner=lambda request: fixtures.reply(request, proofs))
    return slot, packet, options


def counts(slot, packet, raw):
    key = identity(slot)
    table = coordinator.kelly.records(raw)
    held = {r["security_id"]: int(r["held_shares"])
            for r in coordinator.kelly.records(packet.packet.files["holdings.csv"])}
    ids = set(json.loads(packet.packet.lock)["ids"])
    exits = held.keys() - ids
    require(len(table) == len(held) and {r["security_id"] for r in table} == held.keys()
            and ids <= held.keys(), key, "quantity keys")
    holds = 0
    for row in table:
        sid, status, n = row["security_id"], row["rule_status"], int(row["target_shares"])
        require((row["model"], row["signal"]) == (slot["model"], slot["signal"])
                and status in ("HOLD", "CELL") and n >= 0, key, "target row")
        if status == "HOLD":
            require(n == held[sid] > 0, key, "strict HOLD")
            holds += 1
        if sid in exits:
            require(status == "CELL" and n == 0 and held[sid] > 0, key, "mandatory exit")
    return dict(quantities=len(table), strict_holds=holds, mandatory_exits=len(exits))


def compare(root, folder, slot, packet, options, delivery):
    key = identity(slot)
    i = int(slot["slot"])-1
    seal = pins.rows(root, pins.R32 / "prefixes.csv")[i]
    ref = pins.rows(root, pins.R32 / "inputs/handoff.csv")[i]
    require(identity(ref) == key and ref["sol1_status"] == "STOP" and ref["reason"] == "NONZERO_SIMULATED_BUDGET",
            key, "historical status")
    require(type(delivery) is dict and set(delivery) == {"targets", "decision", "origin", "prefix"}
            and all(type(raw) is bytes for raw in delivery.values()), key, "four parts")
    hashes = {name+"_sha256": digest(raw) for name, raw in delivery.items()}
    prefix = delivery["prefix"]
    state = json.loads(prefix)
    require(prefix == (folder / "state.json").read_bytes() == encode(state)
            and hashes["prefix_sha256"] == seal["after_sha256"]
            and len(state["journal"]["events"]) == 2*(i+1), key, "current prefix")
    begin, end = state["journal"]["events"][-2:]
    result = state["results"][-1]
    require(state["scope"] == result["scope"] == "TEST_ONLY" and state["journal"]["scope"] == "SYNTHETIC"
            and state["authorization"] == result["authorization"] == "NOT_GRANTED"
            and result["step_status"] == result["certificate_status"] == result["response_binding"] == "PASS"
            and result["certificates"] == int(ref["certificates"]) == 4 and result["searches"] == 0
            and result["provenance_status"] == "UNKNOWN" and result["submission"] == "STOP"
            and result["decision_issued"] is False, key, "scope")
    require(begin["slot"] == slot and begin["previous_sha256"] == options["previous_sha256"]
            and begin["remaining"] == {k:int(ref[k]) for k in ("decisions", "kelly", "markowitz")}
            and digest(encode(begin)) == end["begin_sha256"] == ref["begin_sha256"]
            and digest(encode(end)) == result["end_sha256"] == seal["end_sha256"] == ref["end_sha256"],
            key, "journal")
    previous = options["previous"]
    prior = dict(previous, end_sha256=options["previous_sha256"]) if previous else None
    inv = dict(ledger_sha256=digest(packet.inventory), bound_sha256=packet.inventory_sha256,
               packet_lock_sha256=digest(packet.packet.lock))
    require(inv == result["inventory"] and hashes["targets_sha256"] == end["targets_sha256"] == ref["targets_sha256"]
            and delivery["decision"] == encode(dict(slot=slot, mode="OWN", **inv, targets_sha256=ref["targets_sha256"]))
            and delivery["origin"] == encode(dict(scope="TEST_ONLY", authorization="NOT_GRANTED", previous=prior,
                attempt_sha256=options["attempt_sha256"], decision_sha256=hashes["decision_sha256"], begin=begin, end=end))
            and hashes["origin_sha256"] == ref["origin_sha256"], key, "delivery binding")
    checked = counts(slot, packet, delivery["targets"])
    require(checked["quantities"] == int(ref["quantities"]) == result["size"], key, "quantity control")
    return dict(slot=slot["slot"], path=slot["path"], model=slot["model"], signal=slot["signal"],
                scope=result["scope"], authorization=result["authorization"], step_status=result["step_status"],
                certificates=result["certificates"], **checked, control="MATCH",
                **{"remaining_"+k: v for k,v in begin["remaining"].items()},
                **{"real_"+k: v for k,v in options["real_limit"].items()}, searches=result["searches"],
                provenance_status=result["provenance_status"], submission=result["submission"],
                decision_issued=result["decision_issued"], r31_sol1_status=ref["sol1_status"], r31_reason=ref["reason"],
                **inv, before_sha256=seal["before_sha256"], previous_sha256=begin["previous_sha256"] or "",
                previous_document_sha256=seal["previous_document_sha256"], begin_sha256=end["begin_sha256"],
                end_sha256=result["end_sha256"], evidence_sha256=result["evidence_sha256"], **hashes)

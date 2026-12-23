"""Искусственные проверки подачи и отказов на стыках"""

import json

from .packet import HOLDINGS_FIELDS, build
from .sources import HQ, Refusal, digest, encode, require


CASE_FIELDS = ("case", "scope", "slot", "path", "model", "signal", "expected", "status",
               "order_count", "positions", "last_accepted_date", "key", "reason")


def _restamp(job, **fields):
    raw = encode(dict(json.loads(job["decision"]), **fields))
    return dict(job, decision=raw, decision_sha256=digest(raw))


def _record(name, job, expected, actual, *, orders="", positions="", last_date="", key="", reason=""):
    return dict(case=name, scope="SYNTHETIC_ISOLATED",
                **{field: job["slot"][field] for field in ("slot", "path", "model", "signal")},
                expected=expected, status=actual, order_count=orders, positions=positions,
                last_accepted_date=last_date, key=key, reason=reason)


def _refusal(fixtures, name, job, status, reason):
    try:
        build(fixtures.inputs.root, **job)
    except Refusal as error:
        require(error.status == status and reason in str(error), ("cases", name), str(error))
        return _record(name, job, status, error.status, last_date=error.last_accepted_date,
                       key="/".join(map(str, error.key)), reason=str(error))
    raise Refusal("STOP", ("cases", name), "ожидался отказ подачи")


def examples(fixtures):
    inputs, api = fixtures.inputs, fixtures.api
    start, jan = (fixtures.replay_input(n) for n in ("1", "4"))
    empty = fixtures.empty_input()
    result = build(inputs.root, **empty)
    # Отдельный прогнозируемый контроль R22 на пустой строке описи
    slot_key = [empty["slot"][field] for field in ("model", "signal", "execution")]
    want_orders = api.table((), api.ORDERS)
    package = dict(zip(("model", "signal", "execution"), slot_key),
                   order_count="0", orders_sha256=digest(encode([slot_key, []])))
    want_packets = api.table((package,), api.PACKETS)
    holdings = api.rows(result["holdings"], HOLDINGS_FIELDS)
    require(result["orders"] == want_orders and result["packets"] == want_packets and len(holdings) == 16 and
            all(r["held_shares"] == "0" for r in holdings), ("cases", "empty_packet"), "неполный пустой пакет")
    inputs.module(f"{HQ}/r27/results/terra_a/bridge.py").prepare(
        inputs.root, result["orders"], digest(want_orders), result["packets"], digest(want_packets), legacy=False,
    )
    yield _record("empty_packet", empty, "PASS", "PASS", orders="0", positions=str(len(holdings)), last_date=empty["slot"]["signal"])

    slot, = (r for r in fixtures.slots.values() if (r["path"], r["model"], r["signal"]) ==
             ("zero", jan["slot"]["model"], jan["slot"]["signal"]))
    previous = fixtures.previous(slot, jan["inventory_sha256"])
    require(previous["snapshot_sha256"] == jan["previous"]["snapshot_sha256"],
            ("cases", "cross_path"), "в контроле ожидались одинаковые байты снимков")
    cross = dict(jan, slot=slot, previous=previous)
    yield _refusal(fixtures, "nominal_document_in_zero", cross, "STOP", "документ решения принадлежит другому")
    yield _refusal(fixtures, "nominal_previous_in_zero", dict(cross, previous=jan["previous"]),
                   "STOP", "предыдущий снимок из другого")
    yield _refusal(fixtures, "relabeled_replay_in_zero", _restamp(cross, slot=slot), "STOP", "только в nominal")
    yield _refusal(fixtures, "missing_previous", dict(jan, previous=None), "UNKNOWN", "нет отдельно закрепленного")
    yield _refusal(fixtures, "foreign_book_previous", dict(jan, previous=dict(jan["previous"], slot=fixtures.slots["2"])),
                   "STOP", "предыдущий снимок из другого")

    account, inventory, cash = fixtures.january_cash()
    yield _refusal(fixtures, "changed_account_under_old_inventory", dict(jan, account=account),
                   "STOP", "отличается от ожидаемого")
    changed = dict(jan, account=account, inventory=inventory, inventory_sha256=cash["inventory_sha256"],
                   previous=dict(jan["previous"], inventory_sha256=cash["inventory_sha256"]))
    yield _refusal(fixtures, "changed_account_under_old_decision", changed, "STOP", "ledger_sha256")
    hashes = json.loads(jan["decision"])
    yield _refusal(fixtures, "bound_sha_as_ledger_sha", _restamp(jan, ledger_sha256=hashes["bound_sha256"]),
                   "STOP", "ledger_sha256")
    yield _refusal(fixtures, "ledger_sha_as_bound_sha", _restamp(jan, bound_sha256=hashes["ledger_sha256"]),
                   "STOP", "bound_sha256")
    yield _refusal(fixtures, "transferred_goal_document", dict(jan, decision=start["decision"],
                   decision_sha256=start["decision_sha256"]), "STOP", "документ решения принадлежит другому")
    yield _refusal(fixtures, "transferred_targets_bytes", dict(jan, targets=start["targets"]), "STOP", "SHA-256 отличается для целей")
    own = _restamp(changed, mode="OWN", ledger_sha256=cash["inventory_sha256"], bound_sha256=cash["inventory_sha256"],
                   packet_lock_sha256=cash["packet_lock_sha256"])
    yield _refusal(fixtures, "own_target_gate", own, "STOP", "для OWN действует запрет")

"""Подготовка фиксированных пакетов трех книг до обращения к цене"""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from math import ceil, floor
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BASE = "27eb213ca1f456be88cbf62c4e269aa48497818f"
HQ = "research/hq_reviews"
R45 = f"{HQ}/r45/inputs"
REQUEST = f"{R45}/request.json"
KIT = f"{R45}/kit.csv"
HANDOFF = f"{R45}/handoff.sha256"
TICKETS = f"{HQ}/r43/inputs/tickets.csv"
TERMS = f"{HQ}/r43/results/sol_4/output/prices.csv"
CONDITIONS = f"{HQ}/r44/inputs/conditions.csv"
PREFLIGHT = f"{HQ}/r44/inputs/preflight.csv"
COUNTS = {"H": (20, 13, 4), "B": (19, 14, 3), "M": (20, 14, 4)}
ACCOUNTS = {model: f"{HQ}/r34/inputs/{model}.account.json" for model in COUNTS}
SOURCES = (TICKETS, TERMS, CONDITIONS, PREFLIGHT, *ACCOUNTS.values())
SIGNAL = "2020-02-28"
MICRO = 1_000_000
FEE_NUMERATOR = 10_003
GATE = {
    "market": "US", "scope": "PREPARATION_ONLY", "policy": "STRICT",
    "signal": SIGNAL, "boundary": "2020-03-02", "models": list(COUNTS),
    "event_coverage": "UNKNOWN", "authorization": "NOT_GRANTED",
    "transition": "STOP", "submission": "STOP", "price_reads": 0,
    "allowed_new_observations": 0, "allowed_optimizations": 0,
    "allowed_trades": 0, "annual_slots_granted": 0,
}


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    if manifest["revision"] != BASE or set(hashes) != {*SOURCES, REQUEST, KIT, HANDOFF}:
        raise ValueError("STOP другая ревизия или состав описи Sol 1")
    raw = {}
    for name in hashes:
        path = root / name
        if not path.is_file():
            raise FileNotFoundError(f"UNKNOWN отсутствует закрепленный вход {name}")
        if path.resolve() != path:
            raise ValueError(f"STOP закрепленный вход заменен ссылкой {name}")
        data = path.read_bytes()
        if sha256(data).hexdigest() != hashes[name]:
            raise ValueError(f"STOP отличается SHA-256 {name}")
        raw[name] = data
    return manifest, raw


def validate_request(manifest, raw):
    from research.hq_reviews.r45.results.sol_1.packet import csv_rows, expect, index

    hashes = manifest["sha256"]
    kit = {key[0]: row["sha256"] for key, row in index(csv_rows(raw[KIT], ("path", "sha256")), "path").items()}
    request = json.loads(raw[REQUEST])
    expect(len(kit) == 11 and request["inputs"] == kit, "отличается опись 11 входов R45")
    expect(all(request[field] == value for field, value in GATE.items()), "отличается допуск запроса R45")
    for name in SOURCES:
        expect(kit.get(name) == hashes[name], "отличается хеш в описи R45", (name,))
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        expect(name not in handoff, "повтор в хешах передачи", (name,))
        handoff[name] = digest
    for name in (KIT, REQUEST):
        expect(handoff.get(name) == hashes[name], "отличается хеш передачи R45", (name,))


def prepare_row(ticket, gate, terms):
    from research.hq_reviews.r45.results.sol_1.packet import K, KEY, decimal_usd, expect

    key = tuple(ticket[field] for field in KEY)
    expect(all(ticket[field] == gate[field] for field in K) and ticket["submission"] == gate["submission"] == "STOP",
           "отличается версия или статус строки решения", key)
    held, target, change = (int(ticket[field]) for field in ("held", "target", "change"))
    mark = Fraction(ticket["mark_usd"])
    raw_change = target - held
    acceptable = 0 <= change <= raw_change if raw_change > 0 else change == raw_change
    expect(bool(ticket["security_id"]) and min(held, target) >= 0 and mark > 0 and acceptable,
           "некорректный остаток, продажа или изменение", key)
    expect(ticket["active"] in ("True", "False"), "неизвестен статус выпуска", key)
    active = ticket["active"] == "True"
    expect(active or (target == 0 and change == -held), "неполный вынужденный выход", key)

    limit, micro = "NOT_APPLICABLE", 0
    if change:
        if terms is None:
            raise ValueError(f"UNKNOWN нет условия для {' '.join(key)}")
        cents = floor(105 * mark) if change > 0 else ceil(95 * mark)
        side = "BUY" if change > 0 else "SELL"
        expect(all(terms[field] == ticket[field] for field in (*K, "security_id")) and
               terms["trade_side"] == side and int(terms["quantity"]) == abs(change) and
               Fraction(terms["mark_usd"]) == mark and cents > 0 and Fraction(terms["limit_usd"]) * 100 == cents and
               terms["actual_depth"] == terms["actual_execution"] == "UNKNOWN", "отличается условие R43", key)
        limit = str(cents)
        micro = change * cents * FEE_NUMERATOR if change > 0 else 0
    else:
        expect(terms is None, "обнаружено условие для нулевого изменения", key)

    whole, residual = divmod(micro, MICRO)
    return dict(
        **{field: ticket[field] for field in K}, security_id=ticket["security_id"],
        held=str(held), target=str(target), change=str(change), limit_cents=limit,
        reserve_usd=decimal_usd(f"{whole}.{residual:06d}"),
        required_exit="YES" if not active and held > 0 else "NO", submission="STOP",
    )


def prepare_book(model, records, gate, conditions, snapshot):
    from research.hq_reviews.r45.results.sol_1.packet import KEY, expect

    key = model, SIGNAL
    account = json.loads(snapshot)
    expect(gate["account_sha256"] == sha256(snapshot).hexdigest() and
           (account["model"], account["as_of"]) == key and account["complete"] is True,
           "отличается версия замороженного счета", key)
    expect(gate["transition"] == gate["submission"] == "STOP" and gate["price_reads"] == "0",
           "отличается исходная остановка", key)
    holdings = dict(account["positions"])
    held = {row["security_id"]: int(row["held"]) for row in records if int(row["held"]) > 0}
    expect(len(account["positions"]) == len(holdings) and holdings == held and not account["queue"],
           "отличаются исходные позиции или очередь продаж", key)
    packets = [prepare_row(row, gate, conditions.get(tuple(row[field] for field in KEY))) for row in records]
    required_exits = sum(row["required_exit"] == "YES" for row in packets)
    nonzero = sum(row["change"] != "0" for row in packets)
    expect((len(packets), nonzero, required_exits) == COUNTS[model] and
           (int(gate["rows"]), int(gate["nonzero"])) == COUNTS[model][:2], "отличается состав пакета", key)
    reserve = sum(Fraction(packet["reserve_usd"]) for packet in packets)
    unused = Fraction(gate["unused_usd"])
    expect(reserve == Fraction(gate["reserve_usd"]) and unused >= 0 and
           Fraction(account["cash"]) == reserve + unused, "резерв или остаток кассы отличается", key)
    return packets


def check_shared_conditions(records, packets, dependencies):
    from research.hq_reviews.r45.results.sol_1.packet import expect, index

    orders, needed = {}, {}
    for packet, use in zip(packets, dependencies, strict=True):
        sid = packet["security_id"]
        if use["source_status"] == "NOT_REQUESTED":
            needed.setdefault(sid, set()).add(packet["model"])
        if use["limit_check"] == "YES":
            orders.setdefault(sid, []).append(packet)
    shared = index(records, "security_id")
    expect(len(needed) == 19 and shared.keys() == {(sid,) for sid in needed},
           "отличается состав общих ценовых условий R44")
    for sid, books in needed.items():
        row = shared[sid,]
        group = orders.get(sid, [])
        expect(row["submission"] == "STOP" and row["price_reads"] == "0" and
               row["order_books"] == ("|".join(sorted(packet["model"] for packet in group)) or "NONE") and
               row["valuation_or_order_books"] == "|".join(sorted(books)), "отличается назначение цены R44", (sid,))
        for packet in group:
            side = "BUY" if int(packet["change"]) > 0 else "SELL"
            expect(row["trade_side"] == side and int(row["limit_cents"]) == int(packet["limit_cents"]),
                   "отличается общий лимит R44", (packet["model"], sid))


def assemble(manifest, raw):
    from research.hq_reviews.r45.results.sol_1.packet import (
        KEY,
        book_hashes,
        canonical_rows,
        csv_rows,
        expect,
        index,
        price_dependency,
    )

    validate_request(manifest, raw)
    tickets = index(csv_rows(raw[TICKETS]), *KEY)
    conditions = index(csv_rows(raw[TERMS]), *KEY)
    gates = index(csv_rows(raw[PREFLIGHT]), "model", "signal")
    expect(len(tickets) == 59 and {key[:2] for key in tickets} == gates.keys() ==
           {(model, SIGNAL) for model in COUNTS}, "отличается состав ключей пакета")
    expect(len(conditions) == 41 and conditions.keys() == {key for key, row in tickets.items() if int(row["change"])},
           "отличается состав 41 условия")

    packets = []
    for model in COUNTS:
        key = model, SIGNAL
        records = [row for issue, row in tickets.items() if issue[:2] == key]
        packets.extend(prepare_book(model, records, gates[key], conditions, raw[ACCOUNTS[model]]))
    packets = canonical_rows(packets)
    dependencies = [price_dependency(row) for row in packets]
    check_shared_conditions(csv_rows(raw[CONDITIONS]), packets, dependencies)
    hashes = [dict(model=model, signal=signal, sha256=digest) for (model, signal), digest in book_hashes(packets).items()]
    receipt = dict(
        **GATE, revision=BASE, listed_prior_inputs=11, rows=len(packets),
        nonzero=len(conditions), price_keys=len({row["security_id"] for row in dependencies
                                               if row["source_status"] == "NOT_REQUESTED"}),
        rows_needing_price=sum(row["source_status"] == "NOT_REQUESTED" for row in dependencies),
        pure_valuation_rows=sum(row["valuation_without_order"] == "YES" for row in dependencies),
        required_exits=sum(row["required_exit"] == "YES" for row in packets),
        actual_market_execution="UNKNOWN", actual_depth="UNKNOWN", actual_spendable_cash="UNKNOWN",
        actual_cash_credit="UNKNOWN", FE_queue="STOP", FE_payment="UNKNOWN", trading="STOP",
        S09_M2="STOP", annual_risk_M="UNKNOWN",
    )
    return packets, dependencies, hashes, receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    if root != HERE.parents[4]:
        parser.error("Укажи корень репозитория с этим run.py")
    manifest, raw = verified(root)
    sys.path.insert(0, str(root))
    packets, dependencies, hashes, receipt = assemble(manifest, raw)
    from research.hq_reviews.r45.results.sol_1.packet import PACKET_FIELDS, PRICE_FIELDS, csv_bytes

    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "packets.csv").write_bytes(csv_bytes(packets, PACKET_FIELDS))
    (args.destination / "price_dependencies.csv").write_bytes(csv_bytes(dependencies, PRICE_FIELDS))
    (args.destination / "packet_hashes.csv").write_bytes(csv_bytes(hashes, ("model", "signal", "sha256")))
    (args.destination / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n",
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()

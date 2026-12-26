"""Лимитные резервы и границы кассы на 28.02.2020"""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BASE = "8e452612ecafbe9a55ca03ca04ecac525c1d99d6"
HQ = "research/hq_reviews"
R43 = f"{HQ}/r43/inputs"
TICKETS = f"{R43}/tickets.csv"
KIT = f"{R43}/kit.csv"
HANDOFF = f"{R43}/handoff.sha256"
DECISION = f"{HQ}/r39/inputs/decision.csv"
DIAGNOSTICS = f"{HQ}/r39/attempt/result.json"
BOUNDARY = f"{HQ}/r40/results/sol_2/output/boundary.csv"
SOURCES = (
    DECISION, DIAGNOSTICS, BOUNDARY, f"{HQ}/r20/results/sol_1/run.py",
    f"{HQ}/r26/results/sol_2/month_ledger.py", f"{HQ}/r29/results/sol_1/sources.py",
)
KEY = ("model", "signal", "security_id")
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
FUNDS_FIELDS = (*K, "rows", "nonzero", "cash_before_usd", "reserve_usd", "unused_usd")
SIGNAL = "2020-02-28"
COUNTS = {"H": (20, 13, 4), "B": (19, 14, 3), "M": (20, 14, 4)}


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    if manifest["revision"] != BASE or set(hashes) != {*SOURCES, TICKETS, KIT, HANDOFF}:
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


def indexed(records, *fields):
    from research.hq_reviews.r29.results.sol_1.sources import require

    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        require(key not in result, key, "повтор ключа")
        result[key] = row
    return result


def verify_handoff(manifest, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows

    hashes = manifest["sha256"]
    kit = indexed(rows(raw[KIT], ("path", "sha256")), "path")
    for name in SOURCES:
        require(kit.get((name,), {}).get("sha256") == hashes[name], (name,), "отличается опись R43")
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        require(name not in handoff, (name,), "повтор в хешах передачи")
        handoff[name] = digest
    for name in (KIT, TICKETS):
        require(handoff.get(name) == hashes[name], (name,), "отличается хеш передачи R43")


def read_book(tickets, changes, boundary, diagnosis, report):
    from research.hq_reviews.r20.results.sol_1.run import raw_order
    from research.hq_reviews.r29.results.sol_1.sources import require
    from research.hq_reviews.r43.results.sol_1.cash_band import unit_reserve

    model = boundary["model"]
    state = model, SIGNAL
    versions = {field: tickets[0][field] for field in K}
    require(all(boundary[field] == versions[field] for field in K) and
            report["targets_sha256"] == versions["targets_sha256"] and report["status"] == "PASS",
            state, "отличается версия счета, очереди или цели")
    require(boundary["session"] == "2020-03-02" and boundary["submission"] == boundary["transition"] == "STOP" and
            boundary["actual_credit"] == boundary["actual_available"] == "UNKNOWN" and
            diagnosis["status"] == "PASS" and diagnosis["submission"] == "STOP" and
            (diagnosis["model"], diagnosis["signal"]) == state,
            state, "другая дата или статус исходного расчета")
    rows = indexed(diagnosis["rows"], "security_id")
    require(rows.keys() == {(ticket["security_id"],) for ticket in tickets},
            state, "не совпадает состав диагностики R39", "UNKNOWN")

    orders, accepted = {}, {}
    exits = 0
    for ticket in tickets:
        sid = ticket["security_id"]
        key = *state, sid
        require(all(ticket[field] == versions[field] for field in K) and
                ticket["submission"] == "STOP" and ticket["active"] in ("True", "False"),
                key, "другая версия или статус строки")
        order = raw_order(key, (ticket["held"], ticket["mark_usd"]), (ticket["rule_status"], ticket["target"]))
        held, target, change = (int(ticket[field]) for field in ("held", "target", "change"))
        detail = rows[sid,]
        require(change == int(changes[key]["cash_limited_signed"]) == detail["cash_limited_signed"] and
                order.shares == detail["raw_signed"] and ticket["rule_status"] == detail["rule_status"],
                key, "количество или правило отличается от R39")
        require(change >= -held and (order.shares > 0 or change == order.shares),
                key, "продажа превышает остаток или изменилась при отсечке")
        if ticket["active"] == "False":
            require(target == 0 and change == -held and detail["action"] == "EXIT",
                    key, "выход из выпуска неполный")
            exits += 1
        if order.shares > 0:
            require(detail["action"] == "BUY" and unit_reserve(order) == Fraction(detail["unit_with_fee_usd"]),
                    key, "цена покупки с комиссией отличается от R39")
        orders[sid], accepted[sid] = order, change
    count = len(tickets), sum(qty != 0 for qty in accepted.values()), exits
    require(count == COUNTS[model] and count[:2] == (int(boundary["rows"]), int(boundary["nonzero"])),
            state, "отличается состав строк, изменений или выходов")
    return versions, orders, accepted


def summarize(versions, orders, accepted, boundary, diagnosis):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text
    from research.hq_reviews.r29.results.sol_1.sources import require
    from research.hq_reviews.r43.results.sol_1.cash_band import cash_band, reserve, scale_at

    state = versions["model"], SIGNAL
    band = cash_band(orders, accepted)
    cash = Fraction(boundary["cash_before_usd"])
    used = reserve(orders, accepted)
    unused = cash - used
    require(band.contains(cash) and unused >= 0, state, "касса вне интервала или резерв превышает кассу")
    require(cash == Fraction(diagnosis["settled_usd"]) and
            band.full_reserve == Fraction(diagnosis["required_full_cash_usd"]) and
            scale_at(cash, band.full_reserve) == Fraction(diagnosis["scale"]),
            state, "отличается масштаб или полный резерв до отсечки R39")
    for field, value in (("reserve_usd", used), ("unused_usd", unused)):
        require(value == Fraction(boundary[field]) == Fraction(diagnosis[field]),
                (*state, field), "резерв или остаток расходится с R39 и R40")
    funds = dict(
        **versions, rows=len(orders), nonzero=sum(qty != 0 for qty in accepted.values()),
        cash_before_usd=text(cash), reserve_usd=text(used), unused_usd=text(unused),
    )
    return funds, band, cash


def describe(versions, orders, accepted, band, cash):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text
    from research.hq_reviews.r29.results.sol_1.sources import require
    from research.hq_reviews.r43.results.sol_1.cash_band import (
        MICRO,
        just_below_lower,
        micro_steps,
        quantities_at,
        unit_reserve,
    )

    def at(value):
        return quantities_at(orders, band.full_reserve, value) if value is not None else None

    state = {field: versions[field] for field in K[:2]}
    key = tuple(state.values())
    steps = micro_steps(cash, band)
    down_cash = cash - Fraction(steps.first_decrease, MICRO) if steps.first_decrease is not None else None
    up_cash = cash + Fraction(steps.first_increase, MICRO) if steps.first_increase is not None else None
    left, right, down, up = just_below_lower(orders, band), at(band.upper), at(down_cash), at(up_cash)
    require(at(cash) == at(band.lower) == accepted, key, "отличаются количества в исходной кассе или на нижней границе")
    require(all(packet != accepted for packet in (left, right, down, up) if packet is not None),
            key, "за границей остался прежний пакет")
    require(at(cash - Fraction(steps.safe_decrease, MICRO)) == accepted, key, "сдвиг вниз выходит из интервала")
    if steps.safe_increase is not None:
        require(at(cash + Fraction(steps.safe_increase, MICRO)) == accepted, key, "сдвиг вверх выходит из интервала")

    upper = band.upper
    bounds = dict(
        **state, full_reserve_usd=text(band.full_reserve), cash_before_usd=text(cash),
        lower_usd_num=band.lower.numerator, lower_usd_den=band.lower.denominator, lower_included="YES",
        upper_usd_num=upper.numerator if upper is not None else None,
        upper_usd_den=upper.denominator if upper is not None else None, upper_included="NO",
        max_decrease_micro_usd=steps.safe_decrease, first_decrease_micro_usd=steps.first_decrease,
        first_lower_cash_usd=text(down_cash),
        max_increase_micro_usd=steps.safe_increase, first_increase_micro_usd=steps.first_increase,
        first_higher_cash_usd=text(up_cash),
    )
    witnesses = []
    for sid, (lo, hi) in sorted(band.by_purchase.items()):
        order = orders[sid]
        witnesses.append(dict(
            **state, security_id=sid, requested_shares=order.shares, change=accepted[sid],
            limit_cents=order.limit_cents, unit_with_fee_usd=text(unit_reserve(order)),
            lower_usd_num=lo.numerator, lower_usd_den=lo.denominator,
            upper_usd_num=hi.numerator if hi is not None else None,
            upper_usd_den=hi.denominator if hi is not None else None,
            shares_just_below_lower=left[sid] if left is not None else None,
            shares_at_upper=right[sid] if right is not None else None,
            shares_at_first_decrease=down[sid] if down is not None else None,
            shares_at_first_increase=up[sid] if up is not None else None,
        ))
    return bounds, witnesses


def assemble(manifest, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows

    verify_handoff(manifest, raw)
    tickets = indexed(rows(raw[TICKETS]), *KEY)
    changes = indexed(rows(raw[DECISION]), *KEY)
    boundaries = indexed(rows(raw[BOUNDARY]), "model", "signal")
    diagnostics = json.loads(raw[DIAGNOSTICS])
    require(tickets.keys() == changes.keys() and len(tickets) == 59 and
            {key[:2] for key in tickets} == boundaries.keys() == {(model, SIGNAL) for model in COUNTS},
            (), "не совпадают ключи решения и границ счета", "UNKNOWN")
    require(diagnostics["status"] == "PASS" and diagnostics["submission"] == "STOP" and
            diagnostics["diagnostics"].keys() == diagnostics["reports"].keys() == COUNTS.keys(),
            (), "другой статус или состав квитанции R39")
    funds, bounds, witnesses = [], [], []
    for model in COUNTS:
        book = [row for key, row in tickets.items() if key[0] == model]
        boundary = boundaries[model, SIGNAL]
        diagnosis = diagnostics["diagnostics"][model]
        versions, orders, accepted = read_book(book, changes, boundary, diagnosis, diagnostics["reports"][model])
        money, band, cash = summarize(versions, orders, accepted, boundary, diagnosis)
        interval, proof = describe(versions, orders, accepted, band, cash)
        funds.append(money)
        bounds.append(interval)
        witnesses.extend(proof)
    receipt = dict(
        revision=BASE, signal=SIGNAL, scope="CONDITIONAL", authorization="NOT_GRANTED",
        submission="STOP", trading="STOP", transition_2020_03_02="STOP", FE_queue="STOP",
        FE_payment="UNKNOWN", actual_market_execution="UNKNOWN", actual_depth="UNKNOWN",
        actual_cash_credit="UNKNOWN", actual_spendable_cash="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
        rows=len(tickets), nonzero=sum(row["nonzero"] for row in funds), full_exits=sum(c[2] for c in COUNTS.values()),
        purchase_rows=len(witnesses), finite_and_included_lower=True, finite_upper_included=False,
    )
    return funds, bounds, witnesses, receipt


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
    funds, bounds, witnesses, receipt = assemble(manifest, raw)
    from research.hq_reviews.r29.results.sol_1.sources import table

    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "funds.csv").write_bytes(table(funds, FUNDS_FIELDS))
    (args.destination / "bounds.csv").write_bytes(table(bounds, tuple(bounds[0])))
    (args.destination / "witness.csv").write_bytes(table(witnesses, tuple(witnesses[0])))
    (args.destination / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n",
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()

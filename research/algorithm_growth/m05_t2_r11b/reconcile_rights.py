"""R11b. Сопоставление реестра прав с сохраненными связанными книгами B."""

import argparse
import csv
import json
import os
import subprocess
import sys
from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from hashlib import file_digest, sha256
from pathlib import Path

from primary_table import assert_digest, put_json, require

ZERO = Decimal(0)
DATES = ("2018-04-30", "2019-05-01")
BRIDGE = ("2019-04-01", "2019-04-02")
EX_NVT = "2019-04-17"
NVT = "CUSIP.G6700G107"
PNR = "CUSIP.G7S00T104"
PNR_GRANT = "2018-05-01"
B_SHA = "7ea007549ab9ea177151456348be4e5e3032a91bc58e9f846c56b5cbc426669c"
TERRA_SHA = "5f4644f8f095466e85f60ec2e198822d66b93980047fd57e2050f07eb32830ce"
PRIMARY_SHA = "d5a59efc3ac2a18d13d7c677927e971262b2226fc09c725419024b4228c21dd4"
TERRA_INPUTS_SHA = "838b6e933d17d437410f22dafb4a2cffcea3968f80d979c6d6f8b6c0f847908a"
NVT_SHA = "a855e9740850f4374cca816ddddadcd4da0212ef4bb095907d286430b517c6bc"
DEPENDENT_SHA = "610142b4651f3c83a02c2011d7bc8699a948b354cd94c2f00bd716c9843ff918"
T1_PATH = Path("research/algorithm_growth/m05_t1_r10")
T1_SHA = "9f5a0951c23c00cc56c655fea00a7db703aa1c21c010cf13e3a7e6fdbc96ef58"
AUDITOR = "ab23a347989de7a8e5b9978517f17c4716baa6cf5fd86ffffd14716ab70c8123"
REVIEW_SHA = "f28b581ba54458dc70bc960e73deef304a3c38ac7e77fa1cc2e43adfd25e1775"


def digest(path):
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def csv_pinned(path, pin):
    return list(csv.DictReader(assert_digest(path, pin).decode().splitlines()))


def grouped(rows, key="day"):
    table = defaultdict(list)
    for row in rows:
        table[row[key]].append(row)
    return table


def set_units(held, name, qty):
    require(qty >= ZERO, "Отрицательная позиция")
    if qty:
        held[name] = qty
    else:
        held.pop(name, None)


def eligible_cash(cash, qty, price, fee):
    return qty <= ZERO or cash >= qty * price + fee


def first_model_credit(dates, due, start=0):
    return next((day for day in dates[start:] if day >= due), None)


def first_spendable(dates, credit):
    return (
        next((day for day in dates if day > credit), "AFTER_TERMINAL")
        if credit
        else None
    )


def fixed_change(original_cash, original_rights, new_cash, new_rights):
    delta_cash, delta_r = new_cash - original_cash, new_rights - original_rights
    delta_nav = delta_cash + delta_r
    return {
        "delta_nav_usd": str(delta_nav),
        "delta_available_cash_usd": str(delta_cash),
        "delta_R_usd": str(delta_r),
        "delta_stress_loss_usd": str(-delta_nav + delta_r),
    }


def restore(trace, wire):
    dates = wire["dates"]
    daily = {row["date"]: row for row in trace["daily_common"]}
    require(
        dates == list(daily) == sorted(set(dates)) and (dates[0], dates[-1]) == DATES,
        "Календарь выписки",
    )
    require(len(dates) == 253 and trace["stop"] is None, "Неполная выписка")
    events = grouped(wire["events"])
    grants = grouped(wire["spin_offs"])
    fractional = {
        (row["day"], row["parent"]): row["child"] for row in wire["split_fractions"]
    }
    require(
        set(events) | set(grants) | {day for day, _ in fractional} <= set(dates),
        "Событие вне календаря",
    )
    fills = defaultdict(list)
    for day, issue, qty, price, fee in trace["fills_common"]:
        require(day in daily, "Исполнение вне календаря")
        fills[day].append((issue, Decimal(qty), Decimal(price), Decimal(fee)))
    require(
        not wire["locked_dividends"],
        "Заблокированная выплата требует отдельного слоя учета",
    )
    held, opening, before_fills, claims, pending, bridge = {}, {}, {}, {}, {}, {}
    sales = defaultdict(Decimal)
    cash = Decimal(100000)
    for index, day in enumerate(dates):
        cash += sales.pop(day, ZERO)
        opening[day] = dict(held)
        for event in sorted(events[day], key=lambda item: item["id"]):
            issue = event["id"]
            if issue not in held:
                continue
            require(
                not (event["basis_failure"] or event["cash_failure"]),
                "Неопознанное право удерживаемой бумаги",
            )
            ratio = Decimal(event["split_ratio"])
            amount = Decimal(event["cash_usd"] or 0)
            require(
                ratio > 0 and not (ratio != 1 and amount),
                "Смена единиц одновременно с денежным правом",
            )
            qty = held[issue] * ratio
            if (day, issue) in fractional:
                qty, rest = divmod(qty, Decimal(1))
                child = fractional[day, issue]
                set_units(held, child, held.get(child, ZERO) + rest)
            set_units(held, issue, qty)
            if amount:
                tag = (day, issue)
                due = event["payable_on"]
                require(
                    due and due >= day and tag not in claims,
                    "Дублирование или срок требования",
                )
                claim = {
                    "claim_id": f"{day}/{issue}",
                    "ex_date": day,
                    "security_id": issue,
                    "units_at_entitlement": str(qty),
                    "rate_usd_per_share": str(amount),
                    "accrued_usd": str(qty * amount),
                    "payable_on": due,
                    "modeled_credit": first_model_credit(dates, due, index),
                }
                claims[tag] = pending[tag] = claim
        for grant in sorted(grants[day], key=lambda item: item["parent"]):
            parent, child = grant["parent"], grant["child"]
            units = (
                held.get(parent, ZERO)
                * Decimal(grant["numerator"])
                / Decimal(grant["denominator"])
            )
            set_units(held, child, held.get(child, ZERO) + units)
        before_fills[day] = dict(held)
        for issue, qty, price, fee in fills[day]:
            require(fee == abs(qty * price) * Decimal("0.0003"), "Комиссия сделки")
            require(
                eligible_cash(cash, qty, price, fee),
                "Покупка до появления расчетных денег",
            )
            set_units(held, issue, held.get(issue, ZERO) + qty)
            if qty > ZERO:
                cash -= qty * price + fee
            else:
                release = wire["releases"][day]
                require(release > day, "Досрочная доступность продажи")
                sales[release] += -qty * price - fee
        for tag, claim in list(pending.items()):
            if claim["modeled_credit"] == day:
                cash += Decimal(claim["accrued_usd"])
                del pending[tag]
        r = sum((Decimal(claim["accrued_usd"]) for claim in pending.values()), ZERO)
        u = sum(sales.values(), ZERO)
        expected = daily[day]
        check = {
            "settled_cash_usd": cash,
            "unsettled_sales_usd": u,
            "dividend_receivables_usd": r,
            "position_count": len(held),
            "receivable_count": len(pending),
        }
        for field, value in check.items():
            require(value == Decimal(expected[field]), f"{day}: расходится {field}")
        require(
            cash + u + r + Decimal(expected["marked_positions_usd"])
            == Decimal(expected["nav_usd"]),
            f"{day}: NAV",
        )
        if day in BRIDGE:
            bridge[day] = {
                **{field: str(value) for field, value in check.items()},
                "positions": {name: str(qty) for name, qty in sorted(held.items())},
                "open_claims": [claim.copy() for claim in pending.values()],
                "unsettled_sales": {
                    key: str(value) for key, value in sorted(sales.items())
                },
            }
    for claim in claims.values():
        claim["first_available_open"] = first_spendable(dates, claim["modeled_credit"])
    require(
        sum((Decimal(item["accrued_usd"]) for item in pending.values()), ZERO)
        == Decimal(daily[DATES[1]]["dividend_receivables_usd"]),
        "Полный остаток R",
    )
    return opening, before_fills, claims, bridge


def zero_change():
    return fixed_change(ZERO, ZERO, ZERO, ZERO)


def event_row(key, expected, event, proof=None, primary_scope=""):
    day, issue = event["ex_date"], event["security_id"]
    row = {
        "key": key,
        "expected_trace_sha256": expected,
        "security_id": issue,
        "ticker": event["ticker"],
        "ex_date": day,
        "nominal_rate_usd_per_share": event["amount_usd_per_nominal_share"],
        "registered_pay_date": event["scheduled_pay_date"],
        "source_layer": event["source_layer"],
        "primary_scope": primary_scope,
        "units_open_pre_actions": "",
        "units_pre_fills": "",
        "claim_id": "",
        "book_payable_on": "",
        "modeled_credit": "",
        "first_available_open": "",
        "delta_nav_usd": "",
        "delta_available_cash_usd": "",
        "delta_R_usd": "",
        "delta_stress_loss_usd": "",
        "first_earlier_input_change": "",
        "status": "UNKNOWN",
        "reason": "Нет связанной трассы и выписки T2: позиция на ex-день и проводки неизвестны",
    }
    if proof is None:
        return row
    opening, before_fills, claims, _ = proof
    if day not in opening:
        row["reason"] = "Нет закрытия ex-дня в связанной выписке"
        return row
    open_qty = opening[day].get(issue, ZERO)
    fill_qty = before_fills[day].get(issue, ZERO)
    row.update(units_open_pre_actions=str(open_qty), units_pre_fills=str(fill_qty))
    claim = claims.get((day, issue))
    if claim is not None:
        row.update(
            claim_id=claim["claim_id"],
            book_payable_on=claim["payable_on"],
            modeled_credit=claim["modeled_credit"] or "UNPAID_AT_TERMINAL",
            first_available_open=claim["first_available_open"]
            or "UNAVAILABLE_AT_TERMINAL",
        )
    if open_qty == fill_qty == ZERO and claim is None:
        row.update(
            **zero_change(),
            status="NO_ENTITLEMENT",
            reason="Нулевая позиция на ex-день по полным переходам количества",
        )
    else:
        row["reason"] = (
            "Положительное количество или проводка: нужна привязанная поправка условия, суммы или срока"
        )
    return row


def snapshot_summary(bridge):
    left, right = (bridge[day] for day in BRIDGE)
    return {
        "days": list(BRIDGE),
        "positions_unchanged": left["positions"] == right["positions"],
        "open_claims_unchanged": left["open_claims"] == right["open_claims"],
        "unsettled_sales_unchanged": left["unsettled_sales"]
        == right["unsettled_sales"],
        "amounts": {
            day: {
                field: value
                for field, value in bridge[day].items()
                if isinstance(value, str)
            }
            for day in BRIDGE
        },
    }


def write_rows(path, rows):
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for arg in ("b-keys", "t1", "t1-books", "terra", "out"):
        cli.add_argument("--" + arg, type=Path, required=True)
    args = cli.parse_args()
    os.umask(0o077)
    resolved = args.out.resolve()
    require(
        not any((path / ".git").exists() for path in (resolved, *resolved.parents)),
        "Реестр проводок хранится вне Git",
    )
    b_keys = csv_pinned(args.b_keys, B_SHA)
    require(
        len(b_keys) == len({row["key"] for row in b_keys}) == 30, "Ключи календаря B"
    )
    assert_digest(args.terra / "inputs.json", TERRA_INPUTS_SHA)
    ordinary = csv_pinned(args.terra / "ordinary_events.csv", TERRA_SHA)
    source = {
        (row["security_id"], row["ex_date_model"]): row
        for row in csv_pinned(args.terra / "primary_conditions.csv", PRIMARY_SHA)
    }
    require(
        len(ordinary) == len(source) == 36
        and {(row["security_id"], row["ex_date"]) for row in ordinary} == set(source),
        "Связь реестра и первичных проверок",
    )
    nvt = next(
        row
        for row in csv_pinned(args.terra / "nvt_conditions.csv", NVT_SHA)
        if row["ex_date"] == EX_NVT
    )
    dependency = csv_pinned(args.terra / "dependent_rights.csv", DEPENDENT_SHA)
    grants = [
        row
        for row in dependency
        if row["parent_security_id"] == PNR and row["child_security_id"] == NVT
    ]
    require(
        len(grants) == 5 and grants[0]["ex_date"] == PNR_GRANT, "Модель выделения NVT"
    )
    event_nvt = {
        "ex_date": EX_NVT,
        "security_id": NVT,
        "ticker": "NVT",
        "scheduled_pay_date": nvt["scheduled_pay_date"],
        "amount_usd_per_nominal_share": nvt["amount_usd_per_share"],
        "source_layer": "external",
    }
    t1 = args.t1 / T1_PATH
    pinned = json.loads(assert_digest(t1 / "evidence/results.json", T1_SHA))
    reader = t1 / "review/review_ledger.py"
    assert_digest(reader, AUDITOR)
    verify = subprocess.check_output(
        [sys.executable, "-B", str(reader), str(args.t1_books)]
    )
    require(
        sha256(verify).hexdigest() == REVIEW_SHA,
        "Разошлась независимая денежная сверка T1",
    )
    by_key = {
        "2018-04-30/0/" + item["book"].replace("-", "/"): item
        for item in pinned["results"]
    }
    pairs, nvt_rows, all_claims, summary, full_bridge = [], [], [], [], {}
    with localcontext() as decimal:
        decimal.prec = 40
        for item in b_keys:
            key, expected = item["key"], item["trace_sha256"]
            proof = None
            pin = by_key.get(key)
            require(bool(pin) == (item["source"] == "T1"), "Неполная привязка T1")
            if pin:
                slug = pin["book"]
                require(pin["trace_sha256"] == expected, "Подмена ключа или SHA")
                trace = json.loads(
                    assert_digest(args.t1_books / f"{slug}.trace.json", expected)
                )
                wire = json.loads(
                    assert_digest(
                        args.t1_books / f"{slug}.witness.json", pin["witness_sha256"]
                    )
                )
                require(wire["trace_sha256"] == expected, "Выписка от другой трассы")
                proof = restore(trace, wire)
                full_bridge[key] = proof[3]
                all_claims.extend(
                    {"key": key, "trace_sha256": expected, **claim}
                    for claim in proof[2].values()
                )
            checks = [
                event_row(
                    key,
                    expected,
                    event,
                    proof,
                    source[(event["security_id"], event["ex_date"])]["primary_scope"],
                )
                for event in ordinary
            ]
            pairs.extend(checks)
            nvt_row = event_row(
                key, expected, event_nvt, proof, nvt["issuer_payment_statement"]
            )
            nvt_row["PNR_units_pre_grant"] = (
                "" if proof is None else str(proof[0][PNR_GRANT].get(PNR, ZERO))
            )
            nvt_rows.append(nvt_row)
            summary.append(
                {
                    "key": key,
                    "source": item["source"],
                    "trace_sha256": expected,
                    "registry_status_counts": dict(
                        Counter(row["status"] for row in checks)
                    ),
                    "ordinary_nvt_status": nvt_row["status"],
                    "PNR_units_pre_grant": nvt_row["PNR_units_pre_grant"],
                    "transition_01_to_02_april": None
                    if proof is None
                    else snapshot_summary(proof[3]),
                    "all_book_claims": None if proof is None else len(proof[2]),
                    "terminal_R_usd": None
                    if proof is None
                    else pin["dividend_receivables_usd"],
                }
            )
    require(len(pairs) == 1080 and len(nvt_rows) == 30, "Неполный реестр проверки")
    args.out.mkdir(mode=0o700)
    write_rows(args.out / "event-checks.csv", pairs)
    write_rows(args.out / "nvt-checks.csv", nvt_rows)
    write_rows(args.out / "full-claims.csv", all_claims)
    put_json(args.out / "bridge-private.json", full_bridge)
    put_json(
        args.out / "appendix_summary.json",
        {
            "days": list(DATES),
            "books": summary,
            "terra_sha256": TERRA_SHA,
            "b_keys_sha256": B_SHA,
            "registry_checks": dict(Counter(row["status"] for row in pairs)),
            "nvt_checks": dict(Counter(row["status"] for row in nvt_rows)),
            "new_ledger_calls": 0,
            "offline_t1_books_verified": len(by_key),
            "private_sha256": {
                name: digest(args.out / name)
                for name in (
                    "event-checks.csv",
                    "nvt-checks.csv",
                    "full-claims.csv",
                    "bridge-private.json",
                )
            },
        },
    )
    print(
        "R11b",
        dict(Counter(row["status"] for row in pairs)),
        dict(Counter(row["status"] for row in nvt_rows)),
    )


if __name__ == "__main__":
    main()

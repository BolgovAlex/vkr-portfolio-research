"""Приложение R11b по связанным выпискам календаря B."""

import argparse
import gzip
import json
import os
import re
import subprocess
import sys
from collections import Counter
from dataclasses import dataclass
from decimal import Decimal, localcontext
from hashlib import sha256
from importlib import import_module
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "m05_t2_r11b"))
prior = import_module("reconcile_rights")
sys.path.pop(0)

QUEUE_SHA = "8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2"
TRANSFER_SHA = "a0d5a7377d1cf136aa4a31bff7735b3a4487e475b0c1e0443c99a32ff8fe8e73"
B_PROTOCOL_SHA = "38b541503489114ca6acae082e88082d6b9e856803dce0a9b45e277df6ba2e52"
RECEIPT_SHA = re.compile(r"[0-9a-f]{64}")
COMMIT_SHA = re.compile(r"[0-9a-f]{40}")
ATTEMPT_NAME = re.compile(r"attempt-[0-9]{3,}")
ZERO = Decimal(0)
DELTAS = (
    "delta_nav_usd",
    "delta_available_cash_usd",
    "delta_R_usd",
    "delta_stress_loss_usd",
)


@dataclass(frozen=True)
class Payment:
    ex: str
    amount: Decimal
    credit: str | None

    def cash(self, day, *, before_trades=False):
        if self.credit is None:
            return ZERO
        visible = self.credit < day if before_trades else self.credit <= day
        return self.amount if visible else ZERO

    def nav(self, day):
        return self.amount if day >= self.ex else ZERO

    def rights(self, day):
        return self.nav(day) - self.cash(day)


def payment_delta(old, new, schedule):
    terminal = prior.DATES[1]
    delta = prior.fixed_change(
        old.cash(terminal),
        old.rights(terminal),
        new.cash(terminal),
        new.rights(terminal),
    )
    delta.update(
        first_earlier_input_change="",
        first_input_type="",
        first_changed_input_fields="",
        policy_effect="SAME_INPUTS",
    )
    for signal, execution in schedule.items():
        changed = []
        if old.nav(signal) != new.nav(signal):
            changed.append("NAV")
        if old.cash(signal) != new.cash(signal):
            changed.append("C")
        if changed:
            delta.update(
                first_earlier_input_change=signal,
                first_input_type="signal_close",
                first_changed_input_fields=",".join(changed),
                policy_effect="UNKNOWN",
            )
            break
        if old.cash(execution, before_trades=True) != new.cash(
            execution, before_trades=True
        ):
            delta.update(
                first_earlier_input_change=execution,
                first_input_type="execution_open",
                first_changed_input_fields="C",
                policy_effect="UNKNOWN",
            )
            break
    return delta


def schedules(t1):
    path = t1 / "research/algorithm_growth/annual_joint_caps/transfer/paths.json.gz"
    modes = json.loads(gzip.decompress(prior.assert_digest(path, TRANSFER_SHA)))[
        prior.DATES[0]
    ]
    schedule = dict(sorted(modes[0]["scheduled_exec"].items()))
    prior.require(
        [item["mode"] for item in modes] == [0, 1, 2]
        and len(schedule) == 13
        and all(
            item["scheduled_exec"] == schedule
            and item["protocol_sha256"] == B_PROTOCOL_SHA
            for item in modes
        )
        and schedule["2019-04-30"] == prior.DATES[1],
        "Связь расписания с протоколом календаря B",
    )
    return schedule


def restore(trace, wire, schedule):
    days = wire["dates"]
    prior.require(
        set(trace["decisions"]) == set(schedule)
        and all(
            signal in days and trade in days and signal < trade
            for signal, trade in schedule.items()
        )
        and wire.get("scheduled_exec", schedule) == schedule,
        "Расписание связанных решений расходится с архивом",
    )
    grants = {
        (row["day"], row["parent"], row["child"])
        for row in wire["spin_offs"]
        if row["numerator"] == row["denominator"] == 1
    }
    ordinary = {
        (row["day"], row["id"])
        for row in wire["events"]
        if Decimal(row["cash_usd"] or 0)
    }
    for term in wire["locked_dividends"]:
        # Штатный слой уже представляет это право отдельной позицией с оценкой
        prior.require(
            (term["day"], term["child"], term["alias"]) in grants
            and (term["day"], term["child"]) not in ordinary,
            "Двойное начисление или пропуск заблокированного права",
        )
    return prior.restore(trace, {**wire, "locked_dividends": []})


def verify_witness(wire, expected, key=None):
    prior.require(
        wire["trace_sha256"] == expected and (key is None or wire.get("key") == key),
        "Подмена ключа или привязки выписки",
    )


def selected_key(key):
    origin, mode, method, mask = key.split("/")
    return {
        "calendar_origin": origin,
        "mode": int(mode),
        "profile": "conservative",
        "method": method,
        "ceiling_percent": 20,
        "mask": mask,
    }


def verify_run(root, adapter):
    run = json.loads((root / "inputs.json").read_bytes())
    prior.require(
        COMMIT_SHA.fullmatch(adapter)
        and run["adapter_commit"] == adapter
        and run["queue_sha256"] == QUEUE_SHA,
        "Ревизия запуска T2 расходится с закрепленным адаптером или очередью",
    )


def load_t2_book(root, ordinal, key, expected, schedule, adapter):
    member = root / f"{ordinal:02d}-{key.replace('/', '-')}"
    accepted = []
    for folder in sorted(member.glob("attempt-*")):
        if not ATTEMPT_NAME.fullmatch(folder.name):
            continue
        path = folder / "result.json"
        if not path.is_file():
            continue
        receipt = json.loads(path.read_bytes())
        if receipt["status"] in {"PASS", "FAIL"}:
            accepted.append((folder, receipt))
    prior.require(accepted, "В очереди T2 пока нет принятой выписки")
    prior.require(len(accepted) == 1, "Несколько принятых попыток одного ключа")
    folder, receipt = accepted[0]
    pin = receipt["witness_sha256"]
    prior.require(
        receipt["key"] == key
        and int(receipt["ordinal"]) == ordinal
        and receipt["expected_trace_sha256"] == receipt["trace_sha256"] == expected
        and receipt["protocol_sha256"] == B_PROTOCOL_SHA
        and RECEIPT_SHA.fullmatch(pin)
        and receipt["adapter_commit"] == adapter
        and receipt["engine_calls"] == 1
        and receipt["step"] == "complete",
        "Подмена привязки принятой попытки T2",
    )
    selected = json.dumps(selected_key(key), sort_keys=True)
    prior.require(
        json.dumps(receipt["selected"], sort_keys=True) == selected,
        "Выбранная комбинация T2 расходится с полным ключом",
    )
    trace = json.loads(prior.assert_digest(folder / "trace.json", expected))
    wire = json.loads(prior.assert_digest(folder / "witness.json", pin))
    verify_witness(wire, expected, key)
    prior.require(
        all(
            wire[field] == receipt[field]
            for field in ("ordinal", "protocol_sha256", "adapter_commit")
        )
        and json.dumps(wire["selected"], sort_keys=True) == selected
        and wire["expected_trace_sha256"] == expected
        and wire["rights_type"] == "LockedDividendTape",
        "Ревизия, календарь и тип прав выписки T2",
    )
    return restore(trace, wire, schedule), wire["dates"], trace["daily_common"][-1]


def source_scenario(primary, observed, registered, quantity, schedule):
    limitation = primary.get("special_limit", "")
    if "0.1385_vs_2019_annual_report_0.15" in limitation:
        alternative = Payment(
            registered.ex, quantity * Decimal("0.1385"), registered.credit
        )
        return (
            "UNKNOWN",
            "Ставка 0,1385 из текущей ленты при прежнем сроке",
            payment_delta(observed, alternative, schedule),
        )
    if primary.get("primary_scope") == "amount_declared_for_2019_Q1_only":
        alternative = Payment(registered.ex, registered.amount, None)
        return (
            "UNKNOWN",
            "Условный перенос выплаты за 01.05",
            payment_delta(observed, alternative, schedule),
        )
    if primary.get("primary_scope") == "scheduled_in_SEC_no_account_credit":
        return "EXTERNAL_SCHEDULE", "", {}
    return "REGISTRY_TERMS", "", {}


def check_event(key, expected, event, source, book, schedule, missing_reason):
    proof, dates, _ = book if book is not None else (None, (), None)
    primary_scope = source["primary_scope"]
    row = prior.event_row(key, expected, event, proof, primary_scope)
    row.update(
        source_limit=source.get("special_limit", ""),
        source_status="NOT_APPLICABLE",
        book_units_at_entitlement="",
        book_rate_usd_per_share="",
        book_accrued_usd="",
        book_engine_claim_id="",
        registered_accrued_usd="",
        registered_modeled_credit="",
        registered_first_available_open="",
        first_input_type="",
        first_changed_input_fields="",
        policy_effect="",
        conditional_source_scenario="",
        **{
            f"conditional_{field}": ""
            for field in (
                *DELTAS,
                "first_earlier_input_change",
                "first_input_type",
                "first_changed_input_fields",
                "policy_effect",
            )
        },
    )
    if proof is None:
        row.update(reason=missing_reason, source_status="NOT_CHECKED")
        return row
    if row["status"] == "NO_ENTITLEMENT":
        row["policy_effect"] = "SAME_INPUTS"
        return row
    day, issue = row["ex_date"], row["security_id"]
    if not row["units_open_pre_actions"]:
        return row
    opening, before_fills, claims, _ = proof
    open_qty, fill_qty = (
        opening[day].get(issue, ZERO),
        before_fills[day].get(issue, ZERO),
    )
    claim = claims.get((day, issue))
    quantity = Decimal(claim["units_at_entitlement"]) if claim else open_qty
    if quantity <= ZERO or (claim is None and open_qty != fill_qty):
        row["reason"] = "Нужны номинальные единицы права при преобразовании на ex-дне"
        return row
    due = row["registered_pay_date"]
    rate = Decimal(row["nominal_rate_usd_per_share"])
    if claim is None and any(
        claim_issue == issue and item["payable_on"] == due
        for (_, claim_issue), item in claims.items()
    ):
        row["reason"] = "Требование с тем же сроком имеет другую ex-дату"
        return row
    credit = prior.first_model_credit(dates, due, dates.index(day))
    registered = Payment(day, quantity * rate, credit)
    observed = Payment(day, ZERO, None)
    if claim is not None:
        model_rate = Decimal(claim["rate_usd_per_share"])
        model_amount = Decimal(claim["accrued_usd"])
        prior.require(
            model_amount == quantity * model_rate
            and claim["modeled_credit"]
            == prior.first_model_credit(dates, claim["payable_on"], dates.index(day))
            and claim["first_available_open"]
            == prior.first_spendable(dates, claim["modeled_credit"]),
            "Номинальная сумма или проводка требования расходится с выпиской",
        )
        observed = Payment(day, model_amount, claim["modeled_credit"])
        row.update(
            book_units_at_entitlement=str(quantity),
            book_rate_usd_per_share=str(model_rate),
            book_accrued_usd=str(model_amount),
            book_engine_claim_id=f"{issue}:{day}",
        )
    row.update(
        registered_accrued_usd=str(registered.amount),
        registered_modeled_credit=credit or "UNPAID_AT_TERMINAL",
        registered_first_available_open=(
            prior.first_spendable(dates, credit) or "UNAVAILABLE_AT_TERMINAL"
        ),
    )
    status, note, scenario = source_scenario(
        source, observed, registered, quantity, schedule
    )
    terms_match = (
        claim is not None and claim["payable_on"] == due and observed == registered
    )
    row.update(
        **payment_delta(observed, registered, schedule),
        status="MATCH_MODEL" if terms_match else "MODEL_DIFFERENCE",
        reason="Требование и модельная проводка сверены"
        if terms_match
        else (
            "В модели нет связанного требования"
            if claim is None
            else "Расходятся ставка или срок выплаты"
        ),
        source_status=status,
        conditional_source_scenario=note,
        **{f"conditional_{name}": value for name, value in scenario.items()},
    )
    return row


def load_registry(terra):
    prior.assert_digest(terra / "inputs.json", prior.TERRA_INPUTS_SHA)
    ordinary = prior.csv_pinned(terra / "ordinary_events.csv", prior.TERRA_SHA)
    source = {
        (row["security_id"], row["ex_date_model"]): row
        for row in prior.csv_pinned(terra / "primary_conditions.csv", prior.PRIMARY_SHA)
    }
    prior.require(
        len(ordinary) == len(source) == 36
        and {(row["security_id"], row["ex_date"]) for row in ordinary} == set(source),
        "Связь реестра Terra B и первичных проверок",
    )
    nvt = next(
        row
        for row in prior.csv_pinned(terra / "nvt_conditions.csv", prior.NVT_SHA)
        if row["ex_date"] == prior.EX_NVT
    )
    dependency = prior.csv_pinned(terra / "dependent_rights.csv", prior.DEPENDENT_SHA)
    pnr_events = [
        row
        for row in dependency
        if row["parent_security_id"] == prior.PNR
        and row["child_security_id"] == prior.NVT
    ]
    prior.require(
        len(pnr_events) == 5 and pnr_events[0]["ex_date"] == prior.PNR_GRANT,
        "Дата и выпуск выделения NVT",
    )
    event_nvt = {
        "ex_date": prior.EX_NVT,
        "security_id": prior.NVT,
        "ticker": "NVT",
        "scheduled_pay_date": nvt["scheduled_pay_date"],
        "amount_usd_per_nominal_share": nvt["amount_usd_per_share"],
        "source_layer": "external",
    }
    source_nvt = {
        "primary_scope": nvt["issuer_payment_statement"],
        "special_limit": nvt["limitation"],
    }
    registry = [(e, source[e["security_id"], e["ex_date"]]) for e in ordinary]
    return registry, event_nvt, source_nvt


def verify_t1(t1, books):
    area = t1 / prior.T1_PATH
    receipt = json.loads(
        prior.assert_digest(area / "evidence/results.json", prior.T1_SHA)
    )
    reader = area / "review/review_ledger.py"
    prior.assert_digest(reader, prior.AUDITOR)
    output = subprocess.check_output([sys.executable, "-B", str(reader), str(books)])
    prior.require(sha256(output).hexdigest() == prior.REVIEW_SHA, "Денежная сверка T1")
    return {
        prior.DATES[0] + "/0/" + item["book"].replace("-", "/"): item
        for item in receipt["results"]
    }


def load_t1_book(books, pin, expected, schedule):
    slug = pin["book"]
    prior.require(pin["trace_sha256"] == expected, "Подмена ключа или SHA T1")
    trace = json.loads(prior.assert_digest(books / f"{slug}.trace.json", expected))
    wire = json.loads(
        prior.assert_digest(books / f"{slug}.witness.json", pin["witness_sha256"])
    )
    verify_witness(wire, expected)
    return restore(trace, wire, schedule), wire["dates"], trace["daily_common"][-1]


def book_summary(book, rows):
    if book is None:
        return {}
    proof, _, last = book
    _, _, claims, bridge = proof
    initial_diff = sorted(
        row["first_earlier_input_change"]
        for row in rows
        if row["first_earlier_input_change"]
    )
    conditional_diff = sorted(
        row["conditional_first_earlier_input_change"]
        for row in rows
        if row["conditional_first_earlier_input_change"]
    )
    unknown_rows = sum(row["status"] == "UNKNOWN" for row in rows)
    return {
        "transition_01_to_02_april": prior.snapshot_summary(bridge),
        "all_book_claims": len(claims),
        "claims_paid_by_terminal": sum(
            bool(item["modeled_credit"]) for item in claims.values()
        ),
        "terminal_R_usd": last["dividend_receivables_usd"],
        "registry_delta_at_fixed_fills": None
        if unknown_rows
        else {
            field: str(sum((Decimal(row[field]) for row in rows), ZERO))
            for field in DELTAS
        },
        "first_earlier_input_change": initial_diff[0] if initial_diff else None,
        "first_conditional_input_change": conditional_diff[0]
        if conditional_diff
        else None,
        "policy_effect": "UNKNOWN" if unknown_rows or initial_diff else "SAME_INPUTS",
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("b-keys", "queue", "t1", "t1-books", "terra", "out"):
        parser.add_argument("--" + arg, type=Path, required=True)
    parser.add_argument("--t2-root", type=Path)
    parser.add_argument("--adapter-commit")
    args = parser.parse_args()
    if bool(args.t2_root) != bool(args.adapter_commit):
        parser.error("--t2-root и --adapter-commit передаются вместе")
    if args.t2_root is not None:
        verify_run(args.t2_root, args.adapter_commit)
    os.umask(0o077)
    out = args.out.resolve()
    prior.require(
        not any((path / ".git").exists() for path in (out, *out.parents)),
        "Частные выписки хранятся вне Git",
    )
    b_keys = prior.csv_pinned(args.b_keys, prior.B_SHA)
    queue = prior.csv_pinned(args.queue, QUEUE_SHA)
    queued = {row["key"]: (index, row) for index, row in enumerate(queue, 1)}
    prior.require(
        len(b_keys) == len({row["key"] for row in b_keys}) == 30
        and len(queue) == len(queued) == 87,
        "Число ключей календаря и очереди",
    )
    ordinary, nvt, nvt_source = load_registry(args.terra)
    schedule = schedules(args.t1)
    t1 = verify_t1(args.t1, args.t1_books)
    registry, nvt_rows, claims, summary, full_bridge = [], [], [], [], {}
    with localcontext() as decimal:
        decimal.prec = 40
        for row in b_keys:
            key, pin, source = row["key"], row["trace_sha256"], row["source"]
            book, missing = None, "Выписки T2 не были переданы"
            if source == "T1":
                book = load_t1_book(args.t1_books, t1[key], pin, schedule)
            else:
                ordinal, member = queued[key]
                prior.require(
                    key not in t1
                    and source == "T2-" + member["batch"]
                    and pin == member["trace_sha256"],
                    "Привязка ключа B к исходной очереди",
                )
                if args.t2_root is not None:
                    try:
                        book = load_t2_book(
                            args.t2_root,
                            ordinal,
                            key,
                            pin,
                            schedule,
                            args.adapter_commit,
                        )
                    except (
                        ArithmeticError,
                        KeyError,
                        OSError,
                        TypeError,
                        ValueError,
                    ) as error:
                        missing = (
                            f"Строка {ordinal} T2, {type(error).__name__}: {error}"
                        )
            checks = [
                check_event(key, pin, event, evidence, book, schedule, missing)
                for event, evidence in ordinary
            ]
            nvt_row = check_event(key, pin, nvt, nvt_source, book, schedule, missing)
            nvt_row["PNR_units_pre_grant"] = (
                ""
                if book is None
                else str(book[0][0][prior.PNR_GRANT].get(prior.PNR, ZERO))
            )
            nvt_rows.append(nvt_row)
            registry.extend(checks)
            if book is not None:
                full_bridge[key] = book[0][3]
                claims.extend(
                    {"key": key, "trace_sha256": pin, **claim}
                    for claim in book[0][2].values()
                )
            summary.append(
                {
                    "key": key,
                    "trace_sha256": pin,
                    "source": source,
                    "linked_book": book is not None,
                    "registry_status_counts": dict(
                        Counter(item["status"] for item in checks)
                    ),
                    "source_unknown_rows": sum(
                        item["source_status"] == "UNKNOWN" for item in checks
                    ),
                    "ordinary_nvt_status": nvt_row["status"],
                    "PNR_units_pre_grant": nvt_row["PNR_units_pre_grant"],
                    **book_summary(book, checks + [nvt_row]),
                }
            )
    prior.require(len(registry) == 1080 and len(nvt_rows) == 30, "Неполный реестр")
    out.mkdir(mode=0o700)
    prior.write_rows(out / "event-checks.csv", registry)
    prior.write_rows(out / "nvt-checks.csv", nvt_rows)
    prior.write_rows(out / "full-claims.csv", claims)
    prior.put_json(out / "bridge-private.json", full_bridge)
    tally = {
        "days": list(prior.DATES),
        "books": summary,
        "linked_t2_books": sum(
            item["linked_book"] and item["source"] != "T1" for item in summary
        ),
        "offline_t1_books_verified": len(t1),
        "terra_sha256": prior.TERRA_SHA,
        "b_keys_sha256": prior.B_SHA,
        "queue_sha256": QUEUE_SHA,
        "registry_checks": dict(Counter(row["status"] for row in registry)),
        "nvt_checks": dict(Counter(row["status"] for row in nvt_rows)),
        "source_unknown_rows": sum(
            row["source_status"] == "UNKNOWN" for row in registry + nvt_rows
        ),
        "new_ledger_calls": 0,
        "private_sha256": {
            name: prior.digest(out / name)
            for name in (
                "event-checks.csv",
                "nvt-checks.csv",
                "full-claims.csv",
                "bridge-private.json",
            )
        },
    }
    prior.put_json(out / "appendix_summary.json", tally)
    print(tally["registry_checks"], tally["nvt_checks"], tally["linked_t2_books"])


if __name__ == "__main__":
    main()

"""Собрать остатки и отказы R35 для трех искусственных прав"""

import argparse
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[5]))

from research.hq_reviews.r35.results.sol_2 import settlement as account


def control_provider(right, raw, expected_sha256):
    """Автономный поставщик для подтвержденного документа примера"""
    receipt = dict(scope="SYNTHETIC", authorization="NOT_GRANTED")
    if raw is None:
        return receipt | dict(status="UNKNOWN", reason="missing_notice")
    if account.digest(raw) != expected_sha256:
        return receipt | dict(status="STOP", reason="notice_hash_mismatch")
    document = json.loads(raw)
    if document.get("kind") != "TEST_PAYMENT" or any(document.get(key) != value for key, value in right.items()):
        return receipt | dict(status="STOP", reason="notice_right_mismatch")
    payment = {key: document[key] for key in ("model", "security_id", "origin", "planned", "amount_usd", "reference")}
    payment["date"] = document["paid_date"]
    return receipt | dict(status="PASS", reason="", payment=payment)


def _other_payment(field, value):
    def provide(right, raw, expected_sha256):
        receipt = control_provider(right, raw, expected_sha256)
        receipt["payment"][field] = value
        return receipt
    return provide


def _balances(result, case):
    ledger = account.ledger
    before, after = result["before"], result["after"]
    payment = result["payment"]
    opening = ledger.measure(ledger.restore(before, None), {})
    closing = ledger.measure(ledger.restore(after, None), {})
    cash_change = closing.settled - opening.settled
    right_change = opening.rights - closing.rights
    paid_key = payment["security_id"], payment["origin"]
    if (cash_change != right_change or cash_change != ledger.money(payment["amount_usd"])
            or opening.nav != closing.nav or len(before["rights"]) != 1
            or after["rights"] or tuple(after["paid_rights"]) != (paid_key,)):
        raise ValueError(f"unbalanced_payment: {payment['security_id']}")
    return dict(
        scope=result["scope"], authorization=result["authorization"], status=result["status"],
        model=payment["model"], security_id=payment["security_id"], origin=payment["origin"],
        planned=payment["planned"], paid_date=payment["date"], reference=payment["reference"],
        notice_sha256=case["notice_sha256"], before_date=before["as_of"], after_date=after["as_of"],
        paid_amount_usd=payment["amount_usd"], cash_before_usd=ledger.text(opening.settled),
        cash_after_usd=ledger.text(closing.settled), cash_increase_usd=ledger.text(cash_change),
        rights_before_usd=ledger.text(opening.rights), rights_after_usd=ledger.text(closing.rights),
        rights_decrease_usd=ledger.text(right_change),
        nav_before_usd=ledger.text(opening.nav), nav_after_usd=ledger.text(closing.nav),
        open_before=len(before["rights"]), open_after=len(after["rights"]), paid_keys=len(after["paid_rights"]),
        before_sha256=before["sha256"], after_sha256=after["sha256"],
    )


def repeated_payment(demo, posted):
    before = account.ledger.restore(posted["before"], None)
    return account._post(demo, before, (posted["payment"], posted["payment"]))


def _refusals(demo, case, posted):
    verify = account.check
    other = demo["cases"][1]["right"]["security_id"]
    amount = account.ledger.money(case["right"]["amount_usd"])
    wrong_amount = account.ledger.text(amount + account.ledger.money("0.000001"))
    attempts = (
        ("missing_notice", "UNKNOWN", "missing_notice", verify(case | {"notice": None}, control_provider)),
        ("wrong_key", "STOP", "payment_key_mismatch",
         verify(case, _other_payment("security_id", other))),
        ("wrong_amount", "STOP", "payment_amount_mismatch",
         verify(case, _other_payment("amount_usd", wrong_amount))),
        ("repeated_payment", "STOP", "invalid_or_repeated_payment", repeated_payment(demo, posted)),
        ("wrong_date", "STOP", "payment_date_mismatch", verify(case, _other_payment("date", demo["session"]))),
    )
    for test, status, reason, result in attempts:
        before, after = result["before"], result["after"]
        if (result["status"], result["reason"]) != (status, reason) or before != after or before != posted["before"]:
            raise ValueError(f"unexpected_refusal: {test}")
        yield dict(test=test, model=case["right"]["model"], security_id=case["right"]["security_id"],
                   origin=case["right"]["origin"], planned=case["right"]["planned"], status=status, reason=reason,
                   scope=result["scope"], authorization=result["authorization"], last_close=after["as_of"],
                   cash_before_usd=before["cash"], cash_after_usd=after["cash"],
                   open_before=len(before["rights"]), open_after=len(after["rights"]),
                   posted_keys=len(after["paid_rights"]), state_unchanged=1,
                   before_sha256=before["sha256"], after_sha256=after["sha256"])


def _csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as file:
        writer = csv.DictWriter(file, fieldnames=tuple(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def run(output):
    revision = account.verify_inputs()
    demo = account.load_demo()
    cases = demo["cases"]
    posted = [account.check(case, control_provider) for case in cases]
    if any(result["status"] != "PASS" for result in posted):
        raise ValueError("unproved_synthetic_payment")
    balances = [_balances(result, case) for result, case in zip(posted, cases, strict=True)]
    refusals = list(_refusals(demo, cases[0], posted[0]))
    summary = dict(
        revision=revision, scope=demo["scope"], authorization=demo["authorization"],
        synthetic_payments=len(balances), synthetic_zero_payments=sum(row["paid_amount_usd"] == "0" for row in balances),
        nav_preserved=len(balances), refusals=len(refusals), real_fe="STOP",
        real_fe_reason="unproved_due_payment", real_payment="UNKNOWN", real_cash_available="UNKNOWN",
        real_last_close="2020-02-28", real_accounts_advanced=0, searches=0, trades=0,
        third_decision="UNKNOWN", submission="STOP", annual_risk="NOT_RUN",
    )
    output.mkdir(parents=True)
    _csv(output / "balances.csv", balances)
    _csv(output / "refusals.csv", refusals)
    (output / "result.json").write_text(json.dumps(summary, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    (output / "output.sha256").write_text(
        "".join(f"{account.digest(path.read_bytes())}  {path.name}\n" for path in sorted(output.iterdir())),
        encoding="utf-8",
    )
    return summary


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    if args.root.resolve() != account.ROOT:
        parser.error("root должен указывать на этот клон")
    summary = run(args.output)
    print(f"PASS: {summary['synthetic_payments']} искусственных платежа, {summary['refusals']} отказов, FE STOP")

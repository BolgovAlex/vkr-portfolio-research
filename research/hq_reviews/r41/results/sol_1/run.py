"""Выдача границ числа сокращаемых акций B на 28.02.2020"""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BASE = "a8926fcf38994a66a32df99507f459d7e969d85c"
HQ = "research/hq_reviews"
R41 = f"{HQ}/r41"
CODE40 = f"{HQ}/r40/results/sol_1"
BEFORE = f"{HQ}/r38/results/sol_1/output"
DECISION = f"{HQ}/r39/inputs/decision.csv"
LIMITS = f"{HQ}/r40/inputs/limits.csv"
TURNOVER = f"{HQ}/r40/inputs/combined.csv"
FRONTIERS = f"{CODE40}/output/frontiers.csv"
KIT = f"{R41}/inputs/kit.csv"
HANDOFF = f"{R41}/inputs/handoff.sha256"
VERSIONS = f"{R41}/inputs.json"
SOURCES = (
    f"{HQ}/r20/results/sol_1/run.py", f"{HQ}/r26/results/sol_1/decision.py",
    f"{HQ}/r26/results/sol_2/month_ledger.py", f"{HQ}/r29/results/sol_1/sources.py",
    f"{HQ}/r38/results/sol_1/exit_margins.py", f"{BEFORE}/issues.csv", f"{BEFORE}/scenarios.csv",
    f"{HQ}/r39/results/sol_1/execution.py", f"{HQ}/r39/results/sol_1/run.py",
    f"{HQ}/r39/results/sol_1/manifest.json", DECISION,
    LIMITS, TURNOVER, f"{CODE40}/frontier.py", f"{CODE40}/run.py", FRONTIERS,
)
MODEL = "B"
SIGNAL = "2020-02-28"
WATCHED = "CUSIP.760759100"
KEY = MODEL, SIGNAL, "LIMIT", "SOLD"


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    if manifest["revision"] != BASE or set(hashes) != {*SOURCES, KIT, HANDOFF, VERSIONS}:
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


def verify_handoff(manifest, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows
    from research.hq_reviews.r39.results.sol_1.run import index

    hashes = manifest["sha256"]
    kit = index(rows(raw[KIT]), "path")
    for name in SOURCES:
        require(kit.get((name,), {}).get("sha256") == hashes[name], (name,), "отличается опись R41")
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        require(name not in handoff, (name,), "повтор в хешах передачи")
        handoff[name] = digest
    require(handoff.get(KIT) == hashes[KIT], (KIT,), "отличается хеш передачи R41")
    versions = json.loads(raw[VERSIONS])
    require(versions["roles"]["sol_1"] == manifest["r40_sol_1"],
            (VERSIONS,), "отличается ревизия Sol 1 R40")


def one(records, **key):
    from research.hq_reviews.r29.results.sol_1.sources import require

    matching = [row for row in records if all(row[field] == value for field, value in key.items())]
    require(matching, tuple(key.values()), "нет требуемой строки", "UNKNOWN")
    require(len(matching) == 1, tuple(key.values()), "повтор требуемой строки")
    return matching[0]


def baseline(root, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows
    from research.hq_reviews.r39.results.sol_1.run import accounts
    from research.hq_reviews.r40.results.sol_1.frontier import PartialFills
    from research.hq_reviews.r40.results.sol_1.run import read_package

    book = accounts(root)[MODEL]
    changes = read_package({MODEL: book}, (row for row in rows(raw[DECISION]) if row["model"] == MODEL))[MODEL]
    require(len(changes) == 19 and sum(q != 0 for q in changes.values()) == 14 and
            changes.get(WATCHED) == 1, KEY, "состав решения B отличается")
    full = PartialFills(book, changes, "LIMIT", "SOLD").at(Fraction(1))
    control = one(rows(raw[LIMITS]), model=MODEL, signal=SIGNAL, price="LIMIT")
    combined = one(rows(raw[TURNOVER]), model=MODEL)
    turnover = sum(abs(q) * book.holdings[sid].mark for sid, q in changes.items())
    require(turnover == Fraction(combined["turnover_usd"]), KEY, "отличается оборот по отметкам")
    for field, value in (
        ("full_nav_usd", full.nav.slack),
        ("full80_usd", full.total.slack),
        ("full10_usd", full.issue.slack),
        ("reserve_usd", full.reserve),
        ("unused_usd", book.settled - full.reserve),
    ):
        require(value == Fraction(control[field]), (*KEY, field), "отличается исходная граница R40")
    require(full.security_id == control["full10_security_id"] == WATCHED, KEY, "отличается узкий выпуск R40")
    reference = one(rows(raw[FRONTIERS]), model=MODEL, price="LIMIT", regime="SOLD")
    require(reference["status"] == "PASS" and int(reference["removed_shares"]) == 645,
            KEY, "отличается контроль единого множителя")
    return book, changes, full, control, combined, reference


def describe(book, changes, full, result, case, retained):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text
    from research.hq_reviews.r39.results.sol_1.execution import ISSUE_CAP
    from research.hq_reviews.r40.results.sol_1.frontier import PartialFills

    scope = dict(model=MODEL, signal=SIGNAL, price="LIMIT", regime="SOLD", case=case)
    check, proof = result.tested, result.proof
    previous = proof.one_fewer()
    previous_nav = (sum((qty * result.loss_per_share[sid] for sid, qty in previous.items()), Fraction())
                    if previous is not None else None)
    previous_slack = result.initial_watch_slack + ISSUE_CAP * previous_nav if previous_nav is not None else None
    costs = PartialFills(book, changes, "LIMIT", "SOLD").reserve_per_share
    row = dict(
        **scope, status=result.status, security_id=WATCHED, retained_watch_shares=retained,
        forced_removed=result.forced_removed, lower_removed=result.lower, upper_removed=result.upper,
        required_nav_usd=text(proof.required), recovered_nav_by_prefix_usd=text(proof.recovered),
        k_other=sum(proof.removed.values()) if proof.enough else None,
        k_minus_one_other=sum(previous.values()) if previous is not None else None,
        k_minus_one_recovered_nav_usd=text(previous_nav),
        k_minus_one_watch_slack10_usd=text(previous_slack),
        only_watch_slack10_usd=text(result.initial_watch_slack),
        tested_watch_slack10_usd=text(result.watch_slack),
        min_nav_usd=text(check.nav.slack), worst80_usd=text(check.total.slack),
        worst10_usd=text(check.issue.slack), worst10_security_id=check.security_id,
        reserve_usd=text(check.reserve), released_usd=text(full.reserve - check.reserve),
        unused_usd=text(book.settled - check.reserve),
    )
    witness = []
    for sid, quantity in sorted(changes.items()):
        remaining = check.package[sid]
        removed = quantity - remaining
        per_share = result.loss_per_share.get(sid)
        previous_cut = previous.get(sid, 0) if previous is not None else None
        previous_loss = previous_cut * (per_share or Fraction()) if previous_cut is not None else None
        witness.append(dict(
            **scope, security_id=sid, original_signed=quantity, tested_signed=remaining,
            removed_shares=removed, released_usd=text(removed * costs.get(sid, Fraction())),
            loss_per_other_share_usd=text(per_share), prefix_removed_other=proof.removed.get(sid, 0),
            k_minus_one_removed_other=previous_cut, k_minus_one_recovered_nav_usd=text(previous_loss),
            filled_at_min80_signed=check.total.filled_signed[sid],
            filled_at_min10_signed=check.issue.filled_signed[sid],
        ))
    return row, witness


def assemble(root, manifest, raw):
    from research.hq_reviews.r41.results.sol_1.cuts import cut_case

    verify_handoff(manifest, raw)
    book, changes, full, control, combined, reference = baseline(root, raw)
    rows, witnesses = [], []
    for case, retained in (("KEEP_ONE", 1), ("REMOVE_ONE", 0)):
        result = cut_case(book, changes, WATCHED, retained)
        row, witness = describe(book, changes, full, result, case, retained)
        rows.append(row)
        witnesses.extend(witness)

    lower = min((row["lower_removed"] for row in rows if row["upper_removed"] is not None), default=None)
    upper = min((row["upper_removed"] for row in rows if row["upper_removed"] is not None), default=None)
    status = "STOP" if upper is None else "PASS" if lower == upper else "UNKNOWN"
    receipt = dict(
        revision=BASE, model=MODEL, signal=SIGNAL, price="LIMIT", regime="SOLD",
        scope="CONDITIONAL", authorization=control["authorization"], submission=control["submission"],
        status=status, lower_removed=lower, upper_removed=upper,
        r40_uniform_removed=int(reference["removed_shares"]),
        r40_uniform_released_usd=reference["released_usd"],
        r40_full10_usd=control["full10_usd"], turnover_usd=combined["turnover_usd"],
        actual_market_execution=combined["actual_execution"], actual_depth="UNKNOWN",
        actual_spendable_cash="UNKNOWN", actual_cash_credit="UNKNOWN", FE_payment="UNKNOWN",
        FE_queue="STOP", transition_2020_03_02="STOP", annual_risk_M="UNKNOWN", S09_M2="STOP",
    )
    return rows, witnesses, receipt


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
    rows, witnesses, receipt = assemble(root, manifest, raw)
    from research.hq_reviews.r29.results.sol_1.sources import table

    args.destination.mkdir(parents=True, exist_ok=False)
    for filename, records in (("cuts.csv", rows), ("witness.csv", witnesses)):
        (args.destination / filename).write_bytes(table(records, tuple(records[0])))
    (args.destination / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n",
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()

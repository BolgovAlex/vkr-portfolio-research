"""Сверка решения 28.02 и выпуск границ сокращения покупок"""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BASE = "8e028011d551926e65d170890d4504dc8846674e"
HQ = "research/hq_reviews"
R40 = f"{HQ}/r40/inputs"
R39 = f"{HQ}/r39/inputs"
CODE39 = f"{HQ}/r39/results/sol_1"
BEFORE = f"{HQ}/r38/results/sol_1/output"
LIMITS = f"{R40}/limits.csv"
DECISION = f"{R39}/decision.csv"
FILES = (
    f"{HQ}/r40/inputs.json", f"{R40}/kit.csv", f"{R40}/handoff.sha256", LIMITS,
    f"{R39}/kit.csv", DECISION, f"{BEFORE}/issues.csv", f"{BEFORE}/scenarios.csv",
    f"{CODE39}/manifest.json", f"{CODE39}/run.py", f"{CODE39}/execution.py",
    f"{HQ}/r38/results/sol_1/exit_margins.py",
    f"{HQ}/r29/results/sol_1/sources.py",
    f"{HQ}/r26/results/sol_2/month_ledger.py", f"{HQ}/r26/results/sol_1/decision.py",
    f"{HQ}/r20/results/sol_1/run.py",
)
FRONTIER_FIELDS = (
    "model", "price", "regime", "status", "right", "included", "removed_shares", "released_usd",
)
KEY = ("model", "signal", "security_id")
COUNTS = {"H": (20, 13), "B": (19, 14), "M": (20, 14)}
SIGNAL = "2020-02-28"


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    if manifest["revision"] != BASE or set(hashes) != set(FILES):
        raise ValueError("STOP другая ревизия или состав описи Sol 1")
    raw = {}
    for name in FILES:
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
    kit = index(rows(raw[f"{R40}/kit.csv"]), "path")
    previous = index(rows(raw[f"{R39}/kit.csv"]), "path")
    handoff = {}
    for line in raw[f"{R40}/handoff.sha256"].decode().splitlines():
        digest, name = line.split("  ", 1)
        require(name not in handoff, (name,), "повтор в хешах передачи")
        handoff[name] = digest
    for name in (LIMITS, f"{R40}/kit.csv"):
        require(handoff.get(name) == hashes[name], (name,), "отличается хеш передачи R40")
    for name in (DECISION, f"{BEFORE}/issues.csv", f"{BEFORE}/scenarios.csv",
                 *(file for file in FILES if file.endswith(".py")), f"{CODE39}/manifest.json"):
        require(kit.get((name,), {}).get("sha256") == hashes[name], (name,), "отличается опись R40")
    for name in (f"{BEFORE}/issues.csv", f"{BEFORE}/scenarios.csv"):
        require(previous.get((name,), {}).get("sha256") == hashes[name], (name,), "отличается опись R39")
    versions = json.loads(raw[f"{HQ}/r40/inputs.json"])
    require(versions["roles"]["sol_1"] == manifest["r39_sol_1"] and
            versions["decision"] == manifest["decision_revision"],
            (), "отличается ревизия источника R39")


def read_package(books, records):
    from research.hq_reviews.r26.results.sol_1.decision import exact
    from research.hq_reviews.r29.results.sol_1.sources import require
    from research.hq_reviews.r39.results.sol_1.run import index

    expected = {(book.model, book.signal, sid) for book in books.values() for sid in book.holdings}
    keyed = index(records, *KEY)
    extra = keyed.keys() - expected
    missing = expected - keyed.keys()
    require(not extra, min(extra, default=()), "чужой ключ решения")
    require(not missing, min(missing, default=()), "неполный пакет решения", "UNKNOWN")
    changes = {model: {} for model in books}
    for key, row in keyed.items():
        signed = exact(row["cash_limited_signed"], key, "cash_limited_signed")
        require(signed.denominator == 1, key, "дробное количество")
        changes[key[0]][key[2]] = int(signed)
    return changes


def compare_at_one(check, original, account):
    from research.hq_reviews.r29.results.sol_1.sources import require

    key = account.model, account.signal, original["price"]
    for field, value in (
        ("worst80_usd", check.total.slack),
        ("worst10_usd", check.issue.slack),
        ("min_nav_usd", check.nav.slack),
        ("reserve_usd", check.reserve),
        ("unused_usd", account.settled - check.reserve),
    ):
        require(value == Fraction(original[field]), (*key, field),
                "расхождение с границей при полной доле покупок")
    require(check.security_id == original["worst10_security_id"], key,
            "расхождение узкого выпуска при полной доле покупок")


def describe(check, money, *, failure=False):
    if check is None:
        return None
    result: dict[str, object] = dict(
        alpha=str(check.alpha), package_signed=check.package, reserve_usd=money(check.reserve),
        min_nav_usd=money(check.nav.slack), worst80_usd=money(check.total.slack),
        worst10_usd=money(check.issue.slack), worst10_security_id=check.security_id,
    )
    if failure:
        witnesses = {}
        if check.nav.slack <= 0:
            witnesses["NAV"] = dict(nav_usd=money(check.nav.slack), filled_signed=check.nav.filled_signed)
        if check.total.slack < 0:
            witnesses["80"] = dict(slack_usd=money(check.total.slack), filled_signed=check.total.filled_signed)
        if check.issue.slack < 0:
            witnesses["10"] = dict(security_id=check.security_id, slack_usd=money(check.issue.slack),
                                   filled_signed=check.issue.filled_signed)
        result["violations"] = witnesses
    return result


def assemble(root, manifest, raw):
    from research.hq_reviews.r26.results.sol_2.month_ledger import text
    from research.hq_reviews.r29.results.sol_1.sources import require, rows
    from research.hq_reviews.r39.results.sol_1.execution import analyze_book
    from research.hq_reviews.r39.results.sol_1.run import accounts, index
    from research.hq_reviews.r40.results.sol_1.frontier import REGIMES, PartialFills

    verify_handoff(manifest, raw)
    books = accounts(root)
    changes = read_package(books, rows(raw[DECISION], (*KEY, "cash_limited_signed")))
    reference = index(rows(raw[LIMITS]), "model", "signal", "price")
    expected = {(model, SIGNAL, price) for model in COUNTS for price in ("MARK", "LIMIT")}
    require(reference.keys() == expected, (), "состав шести границ штаба отличается")

    frontiers, bounds, reconciliation = [], [], []
    for model, (count, nonzero) in COUNTS.items():
        book, package = books[model], changes[model]
        require((len(package), sum(change != 0 for change in package.values())) == (count, nonzero),
                (model,), "число строк решения отличается")
        for original, _, _ in analyze_book(book, package):
            price = original["price"]
            key = model, SIGNAL, price
            require({name: str(value) for name, value in original.items()} == reference[key],
                    key, "граница R39 отличается от таблицы штаба")
            for regime in REGIMES:
                fills = PartialFills(book, package, price, regime)
                full = fills.at(Fraction(1))
                if regime == "INDEPENDENT":
                    compare_at_one(full, original, book)
                    reconciliation.append(dict(
                        model=model, signal=SIGNAL, price=price, status="PASS",
                        full80_usd=original["full80_usd"], full10_usd=original["full10_usd"],
                        worst80_usd=text(full.total.slack), worst10_usd=text(full.issue.slack),
                        worst10_security_id=full.security_id, reserve_usd=text(full.reserve),
                    ))
                interval = fills.frontier()
                last = interval.last
                removed, released = None, None
                if last is not None:
                    removed = sum(qty - last.package[sid] for sid, qty in package.items() if qty > 0)
                    released = full.reserve - last.reserve
                frontiers.append(dict(
                    model=model, price=price, regime=regime, status="PASS" if last is not None else "STOP",
                    right=str(interval.right), included=interval.included,
                    removed_shares=removed, released_usd=text(released),
                ))
                bounds.append(dict(
                    model=model, signal=SIGNAL, price=price, regime=regime,
                    original_reserve_usd=text(full.reserve),
                    last_allowed=describe(last, text),
                    first_failure=describe(interval.first_failure, text, failure=True),
                ))
    return frontiers, bounds, reconciliation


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
    frontiers, bounds, reconciliation = assemble(root, manifest, raw)
    from research.hq_reviews.r29.results.sol_1.sources import table

    report = dict(
        revision=BASE, signal=SIGNAL, scope="CONDITIONAL", authorization="NOT_GRANTED",
        submission="STOP", transition_2020_03_02="STOP", FE_queue="STOP",
        FE_payment="UNKNOWN", actual_market_execution="UNKNOWN", actual_depth="UNKNOWN",
        actual_cash_credit="UNKNOWN", actual_spendable_cash="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
        cases=bounds,
    )
    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "frontiers.csv").write_bytes(table(frontiers, FRONTIER_FIELDS))
    (args.destination / "r39_check.csv").write_bytes(table(reconciliation, tuple(reconciliation[0])))
    (args.destination / "bounds.json").write_text(json.dumps(report, indent=2, sort_keys=True) + "\n",
                                                 encoding="utf-8")


if __name__ == "__main__":
    main()

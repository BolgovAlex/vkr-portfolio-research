"""Проверка всех частичных исполнений на закрепленном срезе 28.02"""
import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[4]))

from research.hq_reviews.r26.results.sol_1.decision import exact
from research.hq_reviews.r26.results.sol_2.month_ledger import text
from research.hq_reviews.r29.results.sol_1.sources import require, rows as csv_rows
from research.hq_reviews.r39.results.sol_1.execution import Account, Holding, analyze_book


HQ = Path("research/hq_reviews")
INPUT = HQ / "r39/inputs"
R38 = HQ / "r38/results/sol_1/output"
TRIAL = INPUT / "trial.csv"
REVISION = "33f06841a1f58e664e2125ec1ac8683687558125"
SIGNAL = "2020-02-28"
MODELS = ("H", "B", "M")
KEY = "model", "signal", "security_id"


def digest(raw):
    return sha256(raw).hexdigest()


def manifest():
    frozen = json.loads((HERE / "manifest.json").read_bytes())
    require(frozen["revision"] == REVISION, (), "другая стартовая ревизия")
    hashes = frozen["sha256"]
    require(all(str(path) in hashes for path in (INPUT / "kit.csv", INPUT / "handoff.sha256", TRIAL,
                                                R38 / "issues.csv", R38 / "scenarios.csv")),
            (), "неполная опись Sol 1")
    return hashes


def pinned(root, path, hashes):
    relative = Path(path)
    name = relative.as_posix()
    require(not relative.is_absolute() and ".." not in relative.parts, (name,), "путь вне описи")
    file = root / relative
    require(not file.is_symlink(), (name,), "закрепленный вход заменен ссылкой")
    require(file.is_file(), (name,), "закрепленный вход отсутствует", "UNKNOWN")
    raw = file.read_bytes()
    require(digest(raw) == hashes[name], (name,), "SHA-256 отличается от закрепленного")
    return raw


def verify_manifest(root):
    hashes = manifest()
    for name in hashes:
        pinned(root, name, hashes)
    official = index(csv_rows(pinned(root, INPUT / "kit.csv", hashes)), "path")
    handoff = {
        file: value for value, file in (
            line.split("  ", 1) for line in pinned(root, INPUT / "handoff.sha256", hashes).decode().splitlines()
        )
    }
    for name, expected in hashes.items():
        if (name,) in official:
            require(official[name,]["sha256"] == expected, (name,), "расхождение с описью штаба")
        if name in handoff:
            require(handoff[name] == expected, (name,), "расхождение с хешами передачи")
    return hashes


def index(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        require(key not in result, key, "повтор ключа")
        result[key] = row
    return result


def accounts(root):
    hashes = manifest()
    cash = index((row for row in csv_rows(pinned(root, R38 / "scenarios.csv", hashes))
                  if row["case"] == "BEFORE"), "model", "signal")
    issues = index((row for row in csv_rows(pinned(root, R38 / "issues.csv", hashes))
                    if row["case"] == "BEFORE"), *KEY)
    require(cash.keys() == {(model, SIGNAL) for model in MODELS} and
            {key[:2] for key in issues} == cash.keys(), (), "другой срез счетов")
    books = {}
    for key, record in cash.items():
        holdings = {}
        for (model, signal, sid), row in issues.items():
            if (model, signal) != key:
                continue
            issue = model, signal, sid
            shares = exact(row["shares"], issue, "shares")
            mark = exact(row["mark_usd"], issue, "mark_usd")
            active = row["active"]
            require(shares >= 0 and shares.denominator == 1 and mark > 0 and active in ("True", "False"),
                    issue, "некорректный остаток или отметка")
            require(shares * mark == exact(row["value_usd"], issue, "value_usd"), issue, "расходится оценка выпуска")
            holdings[sid] = Holding(int(shares), mark, active == "True")
        settled, pending, rights = (exact(record[name], key, name)
                                    for name in ("settled_usd", "unsettled_usd", "rights_usd"))
        book = Account(key[0], key[1], settled, pending, rights, holdings)
        require(min(settled, pending, rights) >= 0 and book.nav > 0
                and book.equity == exact(record["equity_usd"], key, "equity_usd")
                and book.nav == exact(record["nav_usd"], key, "nav_usd"), key, "не сходятся компоненты счета")
        books[book.model] = book
    return books


def _evaluate(root, package):
    books = accounts(root)
    expected = {(book.model, book.signal, sid) for book in books.values() for sid in book.holdings}
    indexed = index(package, *KEY)
    unexpected = indexed.keys() - expected
    require(not unexpected, min(unexpected, default=()), "чужой ключ пакета")
    missing = expected - indexed.keys()
    require(not missing, min(missing, default=()), "неполное покрытие пакета", "UNKNOWN")
    changes = {model: {} for model in books}
    for key, row in indexed.items():
        signed = exact(row.get("cash_limited_signed"), key, "cash_limited_signed")
        require(signed.denominator == 1, key, "дробное изменение количества")
        changes[key[0]][key[2]] = int(signed)
    return [item for model in MODELS for item in analyze_book(books[model], changes[model])]


def evaluate(root, rows):
    """Вернуть записи summary.csv для любого полного пакета того же среза"""
    return [summary for summary, _, _ in _evaluate(root, rows)]


def counterexample():
    book = Account("TEST", SIGNAL, Fraction(900), Fraction(), Fraction(), {
        "TEST.A": Holding(5, Fraction(20), True), "TEST.B": Holding(0, Fraction(30), True),
        "TEST.ZERO": Holding(0, Fraction(10), True),
    })
    package = {"TEST.A": -2, "TEST.B": 2, "TEST.ZERO": 0}
    cases = []
    for row, _, witness in analyze_book(book, package):
        require(min(Fraction(row["full80_usd"]), Fraction(row["full10_usd"])) >= 0
                and Fraction(row["worst10_usd"]) < 0 and row["cash_status"] == "PASS",
                ("TEST",), "искусственный контрпример не выполнен")
        cases.append(dict(price=row["price"], full80_usd=row["full80_usd"], full10_usd=row["full10_usd"],
                          worst80_usd=row["worst80_usd"], worst10_usd=row["worst10_usd"],
                          minimum_10=witness["minimum_10"]))
    return dict(
        scope="SYNTHETIC", authorization="NOT_GRANTED", submission="STOP", settled_usd=text(book.settled),
        nav_usd=text(book.nav), unsettled_usd=text(book.unsettled), rights_usd=text(book.rights),
        holdings={sid: dict(shares=held.shares, mark_usd=text(held.mark)) for sid, held in book.holdings.items()},
        cash_limited_signed=package, cases=cases,
    )


def write_json(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def publish(destination, analyses, test_case):
    summaries = [row for row, _, _ in analyses]
    issues = [row for _, details, _ in analyses for row in details]
    for name, records in (("summary.csv", summaries), ("issues.csv", issues)):
        with (destination / name).open("w", encoding="utf-8", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=tuple(records[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(records)
    write_json(destination / "witnesses.json", [proof for _, _, proof in analyses])
    write_json(destination / "counterexample.json", test_case)
    write_json(destination / "report.json", dict(
        status="PASS", revision=REVISION, signal=SIGNAL, scope="TRIAL_ONLY", authorization="NOT_GRANTED",
        submission="STOP", new_searches=0, new_trades=0, annual="NOT_RUN", account_through=SIGNAL,
        trial_keys=len(issues) // 2, pairs=len(summaries), issue_rows=len(issues),
        source_limits=dict(
            FE_queue="STOP", FE_payment="UNKNOWN", actual_market_execution="UNKNOWN", actual_depth="UNKNOWN",
            actual_cash_credit="UNKNOWN", actual_spendable_cash="UNKNOWN", annual_risk_M="UNKNOWN", S09_M2="STOP",
        ),
    ))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    root, destination = args.root.resolve(), args.destination.resolve()
    destination.mkdir(parents=True, exist_ok=False)
    step = "input_hashes"
    try:
        hashes = verify_manifest(root)
        step = "partial_fills"
        trial = csv_rows(pinned(root, TRIAL, hashes))
        require(len(trial) == 59, (), "другое покрытие контрольного пакета")
        analyses = _evaluate(root, trial)
        test_case = counterexample()
    except (ValueError, KeyError, TypeError, OSError, csv.Error, ArithmeticError, StopIteration) as error:
        status = getattr(error, "status", "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP")
        write_json(destination / "report.json", dict(
            status=status, revision=REVISION, step=step, detail=str(error).replace(f"{root}/", ""),
            authorization="NOT_GRANTED", submission="STOP", new_searches=0, new_trades=0, annual="NOT_RUN",
        ))
        return 1
    publish(destination, analyses, test_case)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

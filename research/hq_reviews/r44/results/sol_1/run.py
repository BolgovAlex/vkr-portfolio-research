"""Выдача позиций и ограничений на пяти тестовых наборах цен"""

import argparse
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
BASE = "ed43766a2ea40d474c57bb0844c502b4d90c0eee"
HQ = "research/hq_reviews"
R34 = f"{HQ}/r34/inputs"
R44 = f"{HQ}/r44/inputs"
TICKETS = f"{HQ}/r43/inputs/tickets.csv"
NEXT = f"{R34}/next.csv"
PREFLIGHT = f"{R44}/preflight.csv"
SYNTHETIC = f"{R44}/synthetic.csv"
KIT = f"{R44}/kit.csv"
HANDOFF = f"{R44}/handoff.sha256"
COUNTS = {"H": (20, 13, 4), "B": (19, 14, 3), "M": (20, 14, 4)}
ACCOUNTS = {model: f"{R34}/{model}.account.json" for model in COUNTS}
SOURCES = (
    TICKETS, NEXT, *ACCOUNTS.values(), f"{HQ}/r20/results/sol_1/run.py",
    f"{HQ}/r26/results/sol_2/month_ledger.py", f"{HQ}/r29/results/sol_1/sources.py",
)
KEY = ("model", "signal", "security_id")
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
SIGNAL = "2020-02-28"
POSITION_FIELDS = ("case", "model", "security_id", "held", "filled_signed", "after", "value_usd", "scope")
LIMIT_FIELDS = ("case", "model", "nav_usd", "equity_usd", "slack80_usd", "slack10_usd", "tightest", "scope")


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    if manifest["revision"] != BASE or set(hashes) != {*SOURCES, PREFLIGHT, SYNTHETIC, KIT, HANDOFF}:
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


def index(records, *fields):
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
    kit = index(rows(raw[KIT], ("path", "sha256")), "path")
    for name in SOURCES:
        require(kit.get((name,), {}).get("sha256") == hashes[name], (name,), "отличается опись R44")
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        require(name not in handoff, (name,), "повтор в хешах передачи")
        handoff[name] = digest
    for name in (KIT, PREFLIGHT, SYNTHETIC):
        require(handoff.get(name) == hashes[name], (name,), "отличается хеш передачи R44")


def read_book(model, records, gate, boundary, account_bytes):
    from research.hq_reviews.r29.results.sol_1.sources import require
    from research.hq_reviews.r44.results.sol_1.projection import Ticket

    state = model, SIGNAL
    account = json.loads(account_bytes)
    require(boundary["account_sha256"] == gate["account_sha256"] == sha256(account_bytes).hexdigest() and
            boundary["queue_sha256"] == gate["queue_sha256"] and
            account["sha256"] == boundary["snapshot_sha256"], state, "другая версия книги или очереди")
    require((account["model"], account["as_of"]) == state and account["complete"] is True and
            not account["queue"], state, "другой исходный счет или ненулевая очередь продаж")
    require(boundary["binding"] == "PASS" and boundary["authorization"] == "NOT_GRANTED" and
            boundary["searches"] == "0" and gate["transition"] == gate["submission"] == "STOP" and
            gate["price_reads"] == "0", state, "отличается статус исходной остановки")

    book = {}
    for row in records:
        sid = row["security_id"]
        key = *state, sid
        require(all(row[field] == gate[field] for field in K) and
                row["submission"] == "STOP" and row["active"] in ("True", "False"),
                key, "другая версия или статус строки решения")
        held, target, change = (int(row[field]) for field in ("held", "target", "change"))
        raw_change = target - held
        valid_change = 0 <= change <= raw_change if raw_change > 0 else change == raw_change
        mark = Fraction(row["mark_usd"])
        require(min(held, target) >= 0 and valid_change and mark > 0,
                key, "некорректный остаток, изменение или отметка")
        active = row["active"] == "True"
        require(active or (held > 0 and target == 0 and change == -held),
                key, "неполный исходный вынужденный выход")
        book[sid] = Ticket(held, change, mark, active)

    holdings = dict(account["positions"])
    require(len(holdings) == len(account["positions"]) and
            holdings == {sid: ticket.held for sid, ticket in book.items() if ticket.held},
            state, "исходные позиции отличаются от счета")
    counts = len(book), sum(t.change != 0 for t in book.values()), sum(not t.active for t in book.values())
    require(counts == COUNTS[model] and counts[:2] == (int(gate["rows"]), int(gate["nonzero"])),
            state, "отличается состав решения")
    cash, reserve, unused = Fraction(account["cash"]), Fraction(gate["reserve_usd"]), Fraction(gate["unused_usd"])
    require(min(reserve, unused) >= 0 and cash == reserve + unused, state, "исходная касса не сходится с резервом")
    nav = Fraction(boundary["nav_usd"])
    rights = sum(Fraction(right["amount"]) for right in account["rights"])
    equity = sum(ticket.held * ticket.mark for ticket in book.values())
    require(nav == cash + rights + equity and len(account["rights"]) == int(gate["open_rights"]),
            state, "исходный NAV не сходится с компонентами счета")
    return nav, book


def read_prices(records, books):
    from research.hq_reviews.r29.results.sol_1.sources import require
    from research.hq_reviews.r44.results.sol_1.projection import CASE_SIDES, SCOPE

    issues = {sid for _, book in books.values() for sid, ticket in book.items() if ticket.held or ticket.change}
    keyed = index(records, "case", "security_id")
    expected = {(case, sid) for case in CASE_SIDES for sid in issues}
    require(len(issues) == 19 and keyed.keys() == expected, (), "состав ключей искусственных цен отличается", "UNKNOWN")
    result = {case: {} for case in CASE_SIDES}
    for (case, sid), row in keyed.items():
        cents = int(row["close_cents"])
        require(row["scope"] == SCOPE and cents > 0, (case, sid), "ожидается положительная искусственная цена")
        result[case][sid] = cents
    for model, (_, book) in books.items():
        for sid, ticket in book.items():
            if ticket.held or ticket.change:
                require(Fraction(result["MARK"][sid], 100) == ticket.mark,
                        (model, sid), "искусственная цена MARK отличается от отметки сигнала")
    return result


def assemble(manifest, raw):
    from research.hq_reviews.r29.results.sol_1.sources import require, rows
    from research.hq_reviews.r44.results.sol_1.projection import CASE_SIDES, SCOPE, project_case

    verify_handoff(manifest, raw)
    tickets = index(rows(raw[TICKETS]), *KEY)
    gates = index(rows(raw[PREFLIGHT]), "model", "signal")
    marks = index(rows(raw[NEXT]), "model", "signal")
    require(len(tickets) == 59 and {key[:2] for key in tickets} == gates.keys() == marks.keys() ==
            {(model, SIGNAL) for model in COUNTS}, (), "отличается состав книг", "UNKNOWN")
    books = {}
    for model in COUNTS:
        state = model, SIGNAL
        records = [row for key, row in tickets.items() if key[:2] == state]
        books[model] = read_book(model, records, gates[state], marks[state], raw[ACCOUNTS[model]])
    prices = read_prices(rows(raw[SYNTHETIC], ("case", "security_id", "close_cents", "scope")), books)

    positions, limits, failed_exits = [], [], []
    for case in CASE_SIDES:
        for model, (nav, book) in books.items():
            final, margins, failed = project_case(model, case, nav, book, prices[case])
            positions.extend(final)
            limits.append(margins)
            failed_exits.extend(failed)
    receipt = dict(
        revision=BASE, signal=SIGNAL, scope=SCOPE, authorization="NOT_GRANTED",
        strict_transition="STOP", strict_price_reads=0, submission="STOP", trading="STOP",
        actual_market_execution="UNKNOWN", actual_spendable_cash="UNKNOWN", actual_cash_credit="UNKNOWN",
        actual_depth="UNKNOWN", FE_queue="STOP", FE_payment="UNKNOWN", S09_M2="STOP", annual_risk_M="UNKNOWN",
        price_rows=sum(len(case) for case in prices.values()), positions=len(positions), limits=len(limits),
        filled_rows_by_case={case: sum(row["case"] == case and row["filled_signed"] != 0 for row in positions)
                             for case in CASE_SIDES},
        failed_exits_by_case={case: sum(row["case"] == case for row in failed_exits) for case in CASE_SIDES},
        slack80_failures=[[row["case"], row["model"]] for row in limits if Fraction(row["slack80_usd"]) < 0],
        slack10_failures=[[row["case"], row["model"]] for row in limits if Fraction(row["slack10_usd"]) < 0],
    )
    return positions, limits, failed_exits, receipt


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
    positions, limits, failed_exits, receipt = assemble(manifest, raw)
    from research.hq_reviews.r29.results.sol_1.sources import table

    args.destination.mkdir(parents=True, exist_ok=False)
    (args.destination / "positions.csv").write_bytes(table(positions, POSITION_FIELDS))
    (args.destination / "limits.csv").write_bytes(table(limits, LIMIT_FIELDS))
    (args.destination / "failed_exits.csv").write_bytes(table(failed_exits, POSITION_FIELDS))
    (args.destination / "receipt.json").write_text(json.dumps(receipt, sort_keys=True, indent=2) + "\n",
                                                   encoding="utf-8")


if __name__ == "__main__":
    main()

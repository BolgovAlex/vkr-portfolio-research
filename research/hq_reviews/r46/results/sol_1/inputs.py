"""Проверка закрепленных книг, снимков и префиксов R46"""

import csv
from fractions import Fraction
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path

from research.hq_reviews.r46.results.sol_1.frontier import Book, Fill, Order, MICRO, CENT_TO_MICRO, FEE_PER_CENT


HERE = Path(__file__).resolve().parent
BASE = "34c65585395941bebbfa742dc4132a11d1f7fa0e"
HQ = "research/hq_reviews"
R46 = f"{HQ}/r46/inputs"
TICKETS = f"{HQ}/r43/inputs/tickets.csv"
PACKETS = f"{HQ}/r45/results/sol_1/output/packets.csv"
CONDITIONS = f"{HQ}/r44/inputs/conditions.csv"
READINESS = f"{R46}/readiness.csv"
DEPTH = f"{R46}/depth.csv"
SLICES = f"{R46}/slices.csv"
KIT = f"{R46}/kit.csv"
HANDOFF = f"{R46}/handoff.sha256"
PRIOR = (TICKETS, PACKETS, CONDITIONS)
CURRENT = (READINESS, DEPTH, SLICES)
COUNTS = {"H": (20, 13, 4), "B": (19, 14, 3), "M": (20, 14, 4)}
CASES = ("WALK", "DENSE", "THIN", "LAG", "EDGE", "BUY_ONLY", "SELL_ONLY")
SIGNAL = "2020-02-28"
SCOPE = "SYNTHETIC_ONLY"
LEVELS = (1, 2, 3, 4)
K = ("model", "signal", "account_sha256", "queue_sha256", "targets_sha256")
KEY = ("model", "signal", "security_id")
PACKET_FIELDS = (*K, "security_id", "held", "target", "change", "limit_cents",
                 "reserve_usd", "required_exit", "submission")


def expect(ok, message, key=()):
    if not ok:
        raise ValueError(f"{message} {' '.join(map(str, key))}".rstrip())


def csv_rows(raw, fields=None):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    names = tuple(reader.fieldnames or ())
    expect(names and len(set(names)) == len(names) and all(names), "неверный заголовок CSV")
    expect(fields is None or names == tuple(fields), "другая схема CSV")
    records = list(reader)
    expect(all(None not in row and None not in row.values() for row in records), "неполная или лишняя колонка")
    return records


def csv_bytes(records, fields):
    stream = StringIO(newline="")
    writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(records)
    return stream.getvalue().encode("utf-8")


def index(records, *fields):
    result = {}
    for row in records:
        key = tuple(row[name] for name in fields)
        expect(key not in result, "повтор ключа", key)
        result[key] = row
    return result


def verified(root):
    manifest = json.loads((HERE / "manifest.json").read_bytes())
    hashes = manifest["sha256"]
    expect(manifest["revision"] == BASE and set(hashes) == {*PRIOR, *CURRENT, KIT, HANDOFF},
           "STOP другая ревизия или состав описи Sol 1")
    raw = {}
    for name in hashes:
        path = root / name
        if not path.is_file():
            raise FileNotFoundError(f"UNKNOWN отсутствует закрепленный вход {name}")
        expect(path.resolve() == path, "STOP закрепленный вход заменен ссылкой", (name,))
        data = path.read_bytes()
        expect(sha256(data).hexdigest() == hashes[name], "STOP отличается SHA-256", (name,))
        raw[name] = data

    kit = index(csv_rows(raw[KIT], ("path", "sha256")), "path")
    expect(len(kit) == 5, "отличается опись пяти файлов")
    for name in PRIOR:
        expect(kit.get((name,), {}).get("sha256") == hashes[name], "отличается опись R46", (name,))
    handoff = {}
    for line in raw[HANDOFF].decode().splitlines():
        digest, name = line.split("  ", 1)
        expect(name not in handoff, "повтор в хешах передачи", (name,))
        handoff[name] = digest
    for name in (*CURRENT, KIT):
        expect(handoff.get(name) == hashes[name], "отличается хеш передачи R46", (name,))
    return raw


def read_books(raw):
    tickets = index(csv_rows(raw[TICKETS]), *KEY)
    packets = index(csv_rows(raw[PACKETS], PACKET_FIELDS), *KEY)
    ready = index(csv_rows(raw[READINESS]), "model", "signal")
    conditions = index(csv_rows(raw[CONDITIONS]), "security_id")
    expect(len(tickets) == 59 and tickets.keys() == packets.keys() and
           {key[:2] for key in tickets} == ready.keys() == {(model, SIGNAL) for model in COUNTS},
           "UNKNOWN отличается состав книг")

    books = {}
    order_books = {}
    needed_books = {}
    for model in COUNTS:
        state = model, SIGNAL
        gate = ready[state]
        expect(tuple(gate[field] for field in ("policy", "event_coverage", "authorization",
                                              "transition", "submission", "price_reads")) ==
               ("STRICT", "UNKNOWN", "NOT_GRANTED", "STOP", "STOP", "0"),
               "отличается исходная остановка", state)
        records = [row for key, row in sorted(packets.items()) if key[:2] == state]
        expect(sha256(csv_bytes(records, PACKET_FIELDS)).hexdigest() == gate["packet_sha256"],
               "хеш пакета R45 отличается", state)
        orders = {}
        reserve_cents = 0
        for row in records:
            sid = row["security_id"]
            key = *state, sid
            ticket = tickets[key]
            expect(all(row[field] == ticket[field] == gate[field] for field in K) and
                   all(row[field] == ticket[field] for field in ("held", "target", "change")) and
                   row["submission"] == ticket["submission"] == "STOP", "отличается версия или количество", key)
            held, change = int(row["held"]), int(row["change"])
            mark = Fraction(ticket["mark_usd"])
            expect(min(held, held + change) >= 0 and mark > 0 and ticket["active"] in ("True", "False"),
                   "неверный остаток или отметка", key)
            exit_required = ticket["active"] == "False" and held > 0
            expect(row["required_exit"] == ("YES" if exit_required else "NO") and
                   (not exit_required or change == -held), "отличается обязательный выход", key)
            if held or change:
                needed_books.setdefault(sid, set()).add(model)
                expect((sid,) in conditions and Fraction(conditions[sid,]["mark_cents"]) == mark * 100,
                       "отличается отметка условий", key)
            limit = int(row["limit_cents"]) if change else 0
            if change:
                shared = conditions[sid,]
                expect(limit > 0 and limit == int(shared["limit_cents"]) and
                       shared["trade_side"] == ("BUY" if change > 0 else "SELL"),
                       "отличается лимит или сторона", key)
                order_books.setdefault(sid, set()).add(model)
            else:
                expect(row["limit_cents"] == "NOT_APPLICABLE", "лимит у нулевого изменения", key)
            cents = max(0, change) * limit
            expect(Fraction(row["reserve_usd"]) == Fraction(cents * (CENT_TO_MICRO + FEE_PER_CENT), MICRO),
                   "отличается резерв R45 по строке", key)
            reserve_cents += cents
            orders[sid] = Order(held, change, mark, limit, exit_required)

        counts = len(orders), sum(order.change != 0 for order in orders.values()), sum(o.required_exit for o in orders.values())
        expect(counts == COUNTS[model] == tuple(int(gate[field]) for field in ("rows", "changes", "exits")),
               "отличается состав решения", state)
        cash, rights = Fraction(gate["cash_usd"]), Fraction(gate["rights_usd"])
        reserve = Fraction(reserve_cents * (CENT_TO_MICRO + FEE_PER_CENT), MICRO)
        expect(rights >= 0 and cash >= reserve == Fraction(gate["reserve_usd"]), "отличается касса или резерв", state)
        books[model] = Book(cash, rights, orders)
    expect(len(needed_books) == 19 and conditions.keys() == {(sid,) for sid in needed_books},
           "отличается состав выпусков")
    for sid, needed in needed_books.items():
        row = conditions[sid,]
        expect(row["order_books"] == "|".join(sorted(order_books.get(sid, set()))) and
               row["valuation_or_order_books"] == "|".join(sorted(needed)) and
               row["submission"] == "STOP" and row["price_reads"] == "0",
               "отличается состав книг по выпуску", (sid,))
    return books, set(needed_books)


def read_slices(raw, books, issues):
    depth = index(csv_rows(raw[DEPTH]), "case", "security_id", "level")
    expect(depth.keys() == {(case, sid, str(level)) for case in CASES for sid in issues for level in LEVELS},
           "UNKNOWN пропуск строки глубины")
    rows = index(csv_rows(raw[SLICES]), "case", "model", "security_id", "level")
    trades = {(model, sid): order for model, book in books.items() for sid, order in book.orders.items() if order.change}
    expect(rows.keys() == {(case, model, sid, str(level))
                           for case in CASES for model, sid in trades for level in LEVELS},
           "UNKNOWN пропуск строки исполнения")
    result = {(case, model): {} for case in CASES for model in books}
    for (model, sid), order in trades.items():
        side = "ask" if order.change > 0 else "bid"
        for case in CASES:
            levels = []
            prefix_open = True
            for level in LEVELS:
                key = case, model, sid, str(level)
                row = rows[key]
                quote = depth[case, sid, str(level)]
                qty = int(row["signed_qty"])
                price, capacity = int(quote[f"{side}_cents"]), int(quote[f"{side}_qty"])
                eligible = price <= order.limit_cents if side == "ask" else price >= order.limit_cents
                expect(row["scope"] == quote["scope"] == SCOPE and int(row["price_cents"]) == price and
                       price > 0 and abs(qty) <= capacity and
                       (not qty or (qty * order.change > 0 and eligible and prefix_open)),
                       "срез выходит за пределы стороны, цены или уровня", key)
                levels.append(Fill(abs(qty), price))
                prefix_open = prefix_open and abs(qty) == capacity and eligible
            expect(sum(fill.qty for fill in levels) <= abs(order.change),
                   "срез превышает исходную заявку", (case, model, sid))
            result[case, model][sid] = tuple(levels)
    return result

"""Три закрепленных входа и проверка опорных порогов R37"""

import csv
import hashlib
import io
import types
from fractions import Fraction
from pathlib import Path


LIMITS = "research/hq_reviews/r35/inputs/limits.csv"
BOOKS = "research/hq_reviews/r35/inputs/books.csv"
DEPTH = "research/hq_reviews/r38/inputs/depth.csv"
R35 = "research/hq_reviews/r35/results/terra_a/frontier.py"
R37 = "research/hq_reviews/r37/results/terra_a/notional.py"
PINS = {
    LIMITS: "8d5507e1d7486bbbfc517ff403f9f5aaa90a81ee486ec4d0e1af3a90f4b20e84",
    BOOKS: "4828c79979cae9e84f54c5a4ea67dedd23f0592627fd6ecd9cb565d50ebf95a9",
    DEPTH: "830de051487603055fdbb7810ea8fdad39f1c3b84e08daeccbd148c0aad49ad2",
    R35: "a125c05df2b7fbbc46f20c7d684822228e1e2a5f06046b4365fb22ef7a14eab4",
    R37: "ea999b6f5c7ba8ce9bc88ba1f2932705870ad3759adfa16d27a906ea6e51978c",
}
LIMIT_FIELDS = ("model", "signal", "security_id", "symbol", "shares", "mark_usd", "sell_limit_cents", "authorization")
BOOK_FIELDS = ("model", "slot", "nav_usd", "cash_usd", "equity_usd", "inactive", "inactive_usd", "share_of_equity",
               "conditional_net_at_limits_usd", "active", "representations", "authorization")
DEPTH_FIELDS = ("model", "scenario", "criterion", "minimum_usd", "largest_failure_usd", "guarantee_usd", "gap_usd",
                "below_guarantee_passes", "equal_D_different_outcome", "actual_depth")
DELTAS = {"AT": 0, "BELOW": -1, "ABOVE": 1}


class Stop(ValueError):
    """Остановка с известным ключом и причиной"""

    def __init__(self, reason, *, key=None, action="verify_input"):
        super().__init__(str(reason))
        self.reason, self.key, self.action = str(reason), dict(key or {}), action


def require(condition, reason, *, key=None, action="verify_input"):
    if not condition:
        raise Stop(reason, key=key, action=action)


class Locked:
    """Читать только три файла данных и два закрепленных файла кода"""

    def __init__(self, root):
        self.root, self.used = Path(root).resolve(), {}

    def read(self, rel):
        require(rel in PINS, "path is not an allowed input", key={"path": str(rel)})
        path = self.root / rel
        require(path.is_relative_to(self.root), "input path escapes root", key={"path": rel})
        try:
            resolved = path.resolve()
        except (OSError, RuntimeError) as error:
            raise Stop("input path resolution failed", key={"path": rel}) from error
        require(resolved == path, "input path follows symlink", key={"path": rel})
        try:
            raw = path.read_bytes()
        except OSError as error:
            raise Stop("input unavailable", key={"path": rel}) from error
        digest = hashlib.sha256(raw).hexdigest()
        require(digest == PINS[rel], "input SHA mismatch", key={"path": rel})
        self.used[rel] = digest
        return raw


def csv_rows(raw, expected):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        require(tuple(reader.fieldnames or ()) == tuple(expected), "invalid CSV header", action="verify_schema")
        rows = list(reader)
    except (UnicodeError, csv.Error) as error:
        raise Stop("malformed CSV", action="verify_schema") from error
    require(rows and all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
            "empty or malformed CSV", action="verify_schema")
    return rows


def integer(value, label, key, *, positive=False):
    require(isinstance(value, str) and value.isascii() and value.isdecimal() and str(int(value)) == value and
            (not positive or int(value) > 0), label + ": invalid integer", key=key, action="validate_join")
    return int(value)


def fraction(value, label, key):
    try:
        require(isinstance(value, str) and value and value == value.strip(), label + ": missing", key=key, action="validate_join")
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        if isinstance(error, Stop):
            raise
        raise Stop(label + ": invalid fraction", key=key, action="validate_join") from error


def cents(value, label, key):
    scaled = 100 * fraction(value, label, key)
    require(scaled.denominator == 1, label + ": not exact cents", key=key, action="validate_join")
    return scaled.numerator


def index(rows, fields, label):
    result = {}
    for row in rows:
        key = {field: row.get(field, "") for field in fields}
        require(all(isinstance(value, str) and value and value == value.strip() for value in key.values()),
                label + ": invalid key", key=key, action="validate_join")
        identity = tuple(key.values())
        require(identity not in result, label + ": duplicate key", key=key, action="validate_join")
        result[identity] = row
    return result


def join_books(limits, books):
    indexed = index(limits, ("model", "security_id"), "limits")
    book_rows = index(books, ("model",), "books")
    require(set(book_rows) == {(m,) for m in ("H", "B", "M")}, "book coverage differs", action="validate_join")
    result = {m: {"model": m, "positions": []} for m in ("H", "B", "M")}
    common = {}
    for (model, security_id), row in indexed.items():
        key = {"model": model, "signal": row["signal"], "security_id": security_id}
        require(model in result and row["signal"] == "2020-02-28" and row["authorization"] == "NOT_GRANTED" and
                row["symbol"] and row["symbol"] == row["symbol"].strip(), "position identity or status differs", key=key, action="validate_join")
        q = integer(row["shares"], "shares", key, positive=True)
        s = cents(row["mark_usd"], "mark", key)
        limit = integer(row["sell_limit_cents"], "sell limit", key, positive=True)
        require(s > 1, "signal mark is too small for three positive prices", key=key, action="validate_join")
        prior = common.setdefault(security_id, (row["symbol"], s, limit))
        require(prior == (row["symbol"], s, limit), "shared security has different mark or limit", key=key, action="validate_join")
        result[model]["positions"].append({"security_id": security_id, "symbol": row["symbol"], "Q": q, "S": s, "L": limit})
    require(len(indexed) == 11 and len(common) == 4, "unexpected exit coverage", action="validate_join")
    for model in ("H", "B", "M"):
        row = book_rows[(model,)]
        key = {"model": model, "signal": "2020-02-28"}
        positions = result[model]["positions"]
        mark_cents = sum(p["Q"] * p["S"] for p in positions)
        gross_limit_cents = sum(p["Q"] * p["L"] for p in positions)
        nav = fraction(row["nav_usd"], "nav", key)
        require(row["authorization"] == "NOT_GRANTED" and row["slot"] == {"H": "7", "B": "8", "M": "9"}[model] and
                nav > 0 and integer(row["inactive"], "inactive", key) == len(positions) and
                fraction(row["inactive_usd"], "inactive mark", key) == Fraction(mark_cents, 100) and
                fraction(row["conditional_net_at_limits_usd"], "net at limits", key) == Fraction(9997 * gross_limit_cents, 1000000),
                "book mark, net, NAV or status differs", key=key, action="validate_join")
        result[model].update(nav_cents=100 * nav, exit_mark_cents=mark_cents, slot=row["slot"])
    return result


def price_book(book, scenario):
    delta = DELTAS[scenario]
    return {"model": book["model"], "nav_cents": book["nav_cents"],
            "positions": [{**p, "P": p["S"] + delta} for p in book["positions"]]}


def check_references(books, rows, r35, r37):
    indexed = index(rows, ("model", "scenario", "criterion"), "R37 depth")
    expected = {(m, s, c) for m in ("H", "B", "M") for s in DELTAS for c in ("BOOK", "PERSONAL")}
    require(set(indexed) == expected, "R37 threshold coverage differs", action="validate_r37")
    references = {}
    for model in ("H", "B", "M"):
        for scenario in DELTAS:
            positions = price_book(books[model], scenario)["positions"]
            result = r37.analyze(positions, r35)
            for criterion in ("BOOK", "PERSONAL"):
                row = indexed[(model, scenario, criterion)]
                key = {"model": model, "signal": "2020-02-28", "scenario": scenario, "criterion": criterion}
                report = result[criterion]
                first, last, following, guarantee = (report[name] for name in ("min_pass", "max_violation", "next_D", "guarantee"))
                require(first["status"] == last["status"] == following["status"] == guarantee["status"] == "FOUND" and
                        row["actual_depth"] == "UNKNOWN" and
                        cents(row["minimum_usd"], "minimum", key) == first["D_cents"] and
                        cents(row["largest_failure_usd"], "largest failure", key) == last["D_cents"] and
                        cents(row["guarantee_usd"], "guarantee", key) == following["D_cents"] == guarantee["from_D_cents"] and
                        cents(row["gap_usd"], "gap", key) == following["D_cents"] - first["D_cents"],
                        "saved R37 thresholds differ", key=key, action="validate_r37")
                references[(model, scenario, criterion)] = {"min_cents": first["D_cents"],
                                                            "max_failure_cents": last["D_cents"],
                                                            "guarantee_cents": following["D_cents"]}
    return references


def read_inputs(root):
    locked = Locked(root)
    limits = csv_rows(locked.read(LIMITS), LIMIT_FIELDS)
    books = csv_rows(locked.read(BOOKS), BOOK_FIELDS)
    depth = csv_rows(locked.read(DEPTH), DEPTH_FIELDS)
    modules = []
    for name, path in (("r38_pinned_r35_frontier", R35), ("r38_pinned_r37_notional", R37)):
        module = types.ModuleType(name)
        module.__file__ = str(locked.root / path)
        exec(compile(locked.read(path), path, "exec"), module.__dict__)
        modules.append(module)
    result = join_books(limits, books)
    references = check_references(result, depth, *modules)
    return result, references, modules[0], modules[1], dict(locked.used)

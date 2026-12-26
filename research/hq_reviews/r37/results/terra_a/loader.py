"""Три закрепленных входа и проверка опорных результатов R35-R36"""

import csv
import hashlib
import io
import types
from fractions import Fraction
from pathlib import Path


LIMITS = "research/hq_reviews/r35/inputs/limits.csv"
PERSONAL = "research/hq_reviews/r36/inputs/depth.csv"
BOOKS = "research/hq_reviews/r37/inputs/depth.csv"
R35 = "research/hq_reviews/r35/results/terra_a/frontier.py"
R36 = "research/hq_reviews/r36/results/terra_a/aggregate.py"
PINS = {
    LIMITS: "8d5507e1d7486bbbfc517ff403f9f5aaa90a81ee486ec4d0e1af3a90f4b20e84",
    PERSONAL: "1d63eb67c57760d3f86d777a032428fc107194262d70be2a5b930efa51f84f2c",
    BOOKS: "83d35b7a4209b69c28415e6848a1021d9563465a1c951a803fef10c57b054c69",
    R35: "a125c05df2b7fbbc46f20c7d684822228e1e2a5f06046b4365fb22ef7a14eab4",
    R36: "1d584ad05510d35c36e85e12d2b58b8515e143cfe9a6de26cfaa0ee82b45d40c",
}
LIMIT_FIELDS = ("model", "signal", "security_id", "symbol", "shares", "mark_usd", "sell_limit_cents", "authorization")
PERSONAL_FIELDS = ("model", "security_id", "symbol", "shares", "mark_usd", "limit_usd", "need_cent_below",
                   "need_at_mark", "need_cent_above", "outside_first_at_mark", "loss_bp_at_min", "loss_bp_one_less",
                   "min_cents_for_all", "actual_slippage")
BOOK_FIELDS = ("model", "scenario", "shares", "separate_minimum", "package_minimum", "feasible_vectors", "boundary_vectors",
               "min_excess_count", "max_excess_count", "max_loss_symbol", "max_loss_first", "max_loss_total", "max_personal_bp",
               "same_vector_package_bp", "best_one_less_bp", "tail_vector", "actual_slippage")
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


def join_positions(limits, personal, r35):
    left = index(limits, ("model", "security_id"), "limits")
    right = index(personal, ("model", "security_id"), "personal")
    require(set(left) == set(right), "limits and personal coverage differs", action="validate_join")
    positions = []
    for identity in left:
        a, b = left[identity], right[identity]
        key = {"model": identity[0], "signal": a["signal"], "security_id": identity[1]}
        require(identity[0] in ("H", "B", "M") and a["signal"] == "2020-02-28" and
                a["authorization"] == "NOT_GRANTED" and a["symbol"] and a["symbol"] == b["symbol"] and
                b["actual_slippage"] == "UNKNOWN", "position status or identity differs", key=key, action="validate_join")
        q = integer(a["shares"], "shares", key, positive=True)
        limit = integer(a["sell_limit_cents"], "sell limit", key, positive=True)
        mark = fraction(a["mark_usd"], "mark", key)
        scaled = 100 * mark
        require(mark > 0 and scaled.denominator == 1 and integer(b["shares"], "personal shares", key, positive=True) == q and
                fraction(b["mark_usd"], "personal mark", key) == mark and
                fraction(b["limit_usd"], "personal limit", key) == Fraction(limit, 100),
                "position values or exact cents differ", key=key, action="validate_join")
        needs = {}
        for scenario, delta, field in (("BELOW", -1, "need_cent_below"), ("AT", 0, "need_at_mark"), ("ABOVE", 1, "need_cent_above")):
            first = Fraction(scaled.numerator + delta, 100)
            result = r35.at_price(q, mark, Fraction(limit, 100), first)
            require(result["status"] == "PASS" and b[field] == str(result["min_k"]),
                    "saved individual threshold differs", key=key, action="validate_r35")
            needs[scenario] = result["min_k"]
        at = r35.at_price(q, mark, Fraction(limit, 100), mark)
        previous = at["loss_at_previous_k"]
        require(b["outside_first_at_mark"] == str(q - at["min_k"]) and
                fraction(b["loss_bp_at_min"], "loss at minimum", key) == 10000 * at["loss_at_min_k"] and
                ((previous == "NOT_APPLICABLE" and b["loss_bp_one_less"] == "NOT_APPLICABLE") or
                 (previous != "NOT_APPLICABLE" and fraction(b["loss_bp_one_less"], "previous loss", key) == 10000 * previous)) and
                b["min_cents_for_all"] == str(r35.boundary(q, mark, Fraction(limit, 100), q)["min_cents"]),
                "saved individual witnesses differ", key=key, action="validate_r35")
        positions.append({"model": identity[0], "signal": a["signal"], "security_id": identity[1], "symbol": a["symbol"],
                          "Q": q, "S": scaled.numerator, "L": limit, "needs": needs, "authorization": "NOT_GRANTED"})
    require(len(positions) == 11 and {p["model"] for p in positions} == {"H", "B", "M"},
            "unexpected position coverage", action="validate_join")
    return positions


def usd_positions(positions, scenario):
    delta = DELTAS[scenario]
    return [{**p, "S": Fraction(p["S"], 100), "L": Fraction(p["L"], 100), "P": Fraction(p["S"] + delta, 100)} for p in positions]


def check_references(positions, books, r35, r36):
    """Проверить используемые итоги R36 и сохраненный вектор"""
    indexed = index(books, ("model", "scenario"), "books")
    require(set(indexed) == {(m, s) for m in ("H", "B", "M") for s in DELTAS},
            "R36 book-scenario coverage differs", action="validate_r36")
    result = {}
    for model, scenario in sorted(indexed):
        row = indexed[(model, scenario)]
        key = {"model": model, "signal": "2020-02-28", "scenario": scenario}
        current = usd_positions([p for p in positions if p["model"] == model], scenario)
        reference = r36.solve(current, r35)
        require(reference["status"] == "PASS" and row["actual_slippage"] == "UNKNOWN" and
                integer(row["shares"], "shares", key) == sum(p["Q"] for p in current) and
                integer(row["separate_minimum"], "individual sum", key) == reference["individual_sum"] and
                integer(row["package_minimum"], "package sum", key) == reference["min_total_k"] and
                integer(row["min_excess_count"], "min excess", key) == reference["min_violations"] and
                integer(row["max_excess_count"], "max excess", key) == reference["max_violations"] and
                fraction(row["best_one_less_bp"], "one-less loss", key) == reference["previous_witness"]["loss_bps"],
                "saved R36 book values differ", key=key, action="validate_r36")
        symbols = {p["symbol"]: p for p in current}
        require(len(symbols) == len(current), "duplicate symbol in book", key=key, action="validate_r36")
        tail = {}
        for part in row["tail_vector"].split("|"):
            pieces = part.split("=")
            require(len(pieces) == 2 and pieces[0] in symbols and pieces[0] not in tail,
                    "invalid R36 tail vector", key=key, action="validate_r36")
            tail[pieces[0]] = integer(pieces[1], "tail quantity", key)
        require(set(tail) == set(symbols) and all(tail[p["symbol"]] <= p["Q"] for p in current),
                "R36 tail coverage differs", key=key, action="validate_r36")
        allocation = {p["security_id"]: p["Q"] - tail[p["symbol"]] for p in current}
        mark = sum((p["Q"] * p["S"] for p in current), Fraction(0))
        net = Fraction(9997, 10000) * sum((allocation[p["security_id"]] * p["P"] +
                    (p["Q"] - allocation[p["security_id"]]) * p["L"] for p in current), Fraction(0))
        loss = 10000 * (mark - net) / mark
        selected = symbols.get(row["max_loss_symbol"])
        require(selected is not None, "unknown R36 witness symbol", key=key, action="validate_r36")
        selected_k = allocation[selected["security_id"]]
        personal_loss = 10000 * r35.loss(selected["Q"], selected["S"], selected["L"], selected_k, selected["P"])
        require(sum(allocation.values()) == reference["min_total_k"] and loss <= 10 and
                integer(row["max_loss_first"], "witness first", key) == selected_k and
                integer(row["max_loss_total"], "witness quantity", key) == selected["Q"] and
                fraction(row["max_personal_bp"], "witness personal loss", key) == personal_loss and
                fraction(row["same_vector_package_bp"], "witness book loss", key) == loss,
                "saved R36 witness differs", key=key, action="validate_r36")
        result[(model, scenario)] = {"solution": reference, "source": row, "allocation": allocation}
    return result


def read_inputs(root):
    locked = Locked(root)
    limits = csv_rows(locked.read(LIMITS), LIMIT_FIELDS)
    personal = csv_rows(locked.read(PERSONAL), PERSONAL_FIELDS)
    books = csv_rows(locked.read(BOOKS), BOOK_FIELDS)
    modules = []
    for name, path in (("r37_pinned_r35_frontier", R35), ("r37_pinned_r36_aggregate", R36)):
        module = types.ModuleType(name)
        module.__file__ = str(locked.root / path)
        exec(compile(locked.read(path), path, "exec"), module.__dict__)
        modules.append(module)
    positions = join_positions(limits, personal, modules[0])
    references = check_references(positions, books, *modules)
    return positions, references, modules[0], modules[1], dict(locked.used)

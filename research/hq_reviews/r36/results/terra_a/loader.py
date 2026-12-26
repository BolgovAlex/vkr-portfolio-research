"""Два закрепленных входа и проверка условий R35"""

import csv
import hashlib
import io
import types
from fractions import Fraction
from pathlib import Path


LIMITS = "research/hq_reviews/r35/inputs/limits.csv"
DEPTH = "research/hq_reviews/r36/inputs/depth.csv"
R35 = "research/hq_reviews/r35/results/terra_a/frontier.py"
PINS = {
    LIMITS: "8d5507e1d7486bbbfc517ff403f9f5aaa90a81ee486ec4d0e1af3a90f4b20e84",
    DEPTH: "1d63eb67c57760d3f86d777a032428fc107194262d70be2a5b930efa51f84f2c",
    R35: "a125c05df2b7fbbc46f20c7d684822228e1e2a5f06046b4365fb22ef7a14eab4",
}
LIMIT_FIELDS = ("model", "signal", "security_id", "symbol", "shares", "mark_usd", "sell_limit_cents", "authorization")
DEPTH_FIELDS = ("model", "security_id", "symbol", "shares", "mark_usd", "limit_usd", "need_cent_below",
                "need_at_mark", "need_cent_above", "outside_first_at_mark", "loss_bp_at_min", "loss_bp_one_less",
                "min_cents_for_all", "actual_slippage")


class Stop(ValueError):
    """Остановка с ключом, действием и причиной"""

    def __init__(self, reason, *, key=None, action="verify_input"):
        super().__init__(str(reason))
        self.reason, self.key, self.action = str(reason), dict(key or {}), action


def require(condition, reason, *, key=None, action="verify_input"):
    if not condition:
        raise Stop(reason, key=key, action=action)


class Locked:
    """Читать только два данных файла и закрепленный код R35"""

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


def positive_integer(value, label, key):
    require(isinstance(value, str) and value.isascii() and value.isdecimal() and
            str(int(value)) == value and int(value) > 0, label + ": invalid positive integer", key=key,
            action="validate_join")
    return int(value)


def fraction(value, label, key):
    try:
        require(isinstance(value, str) and value and value == value.strip(), label + ": missing", key=key,
                action="validate_join")
        return Fraction(value)
    except (ValueError, TypeError, ZeroDivisionError) as error:
        if isinstance(error, Stop):
            raise
        raise Stop(label + ": invalid fraction", key=key, action="validate_join") from error


def index(rows, name):
    indexed = {}
    for row in rows:
        key = {field: row.get(field, "") for field in ("model", "security_id")}
        require(all(isinstance(v, str) and v and v == v.strip() for v in key.values()) and key["model"] in ("H", "B", "M"),
                name + ": invalid key", key=key, action="validate_join")
        identity = (key["model"], key["security_id"])
        require(identity not in indexed, name + ": duplicate key", key=key, action="validate_join")
        indexed[identity] = row
    return indexed


def join(limits, depth, r35):
    """Сопоставить строки и сверить сохраненные личные пороги с R35"""
    left, right = index(limits, "limits"), index(depth, "depth")
    require(set(left) == set(right), "limits and conditions coverage differs", action="validate_join")
    output = []
    for identity in left:
        a, b = left[identity], right[identity]
        key = {"model": identity[0], "signal": a["signal"], "security_id": identity[1]}
        require(a["signal"] == "2020-02-28" and a["authorization"] == "NOT_GRANTED" and
                a["symbol"] and a["symbol"] == b["symbol"] and b["actual_slippage"] == "UNKNOWN",
                "signal, symbol or source status differs", key=key, action="validate_join")
        q = positive_integer(a["shares"], "shares", key)
        cents = positive_integer(a["sell_limit_cents"], "sell limit", key)
        s, limit = fraction(a["mark_usd"], "mark", key), Fraction(cents, 100)
        require(s > 0 and positive_integer(b["shares"], "depth shares", key) == q and
                fraction(b["mark_usd"], "depth mark", key) == s and
                fraction(b["limit_usd"], "depth limit", key) == limit,
                "position values differ", key=key, action="validate_join")
        needs = {}
        for case, price, field in (("BELOW", s - Fraction(1, 100), "need_cent_below"),
                                   ("AT", s, "need_at_mark"),
                                   ("ABOVE", s + Fraction(1, 100), "need_cent_above")):
            reference = r35.at_price(q, s, limit, price)
            require(reference["status"] == "PASS" and b[field] == str(reference["min_k"]),
                    "saved individual threshold differs", key=key, action="validate_r35")
            needs[case] = reference["min_k"]
        at = r35.at_price(q, s, limit, s)
        previous = at["loss_at_previous_k"]
        require(b["outside_first_at_mark"] == str(q - at["min_k"]) and
                fraction(b["loss_bp_at_min"], "loss at minimum", key) == 10000 * at["loss_at_min_k"] and
                ((previous == "NOT_APPLICABLE" and b["loss_bp_one_less"] == "NOT_APPLICABLE") or
                 (previous != "NOT_APPLICABLE" and fraction(b["loss_bp_one_less"], "previous loss", key) == 10000 * previous)) and
                b["min_cents_for_all"] == str(r35.boundary(q, s, limit, q)["min_cents"]),
                "saved R35 witnesses differ", key=key, action="validate_r35")
        output.append({"model": identity[0], "signal": a["signal"], "security_id": identity[1], "symbol": a["symbol"],
                       "Q": q, "S": s, "L": limit, "needs": needs, "authorization": "NOT_GRANTED"})
    return output


def read_inputs(root):
    locked = Locked(root)
    limits = csv_rows(locked.read(LIMITS), LIMIT_FIELDS)
    conditions = csv_rows(locked.read(DEPTH), DEPTH_FIELDS)
    module = types.ModuleType("r36_pinned_r35_frontier")
    module.__file__ = str(locked.root / R35)
    exec(compile(locked.read(R35), R35, "exec"), module.__dict__)
    positions = join(limits, conditions, module)
    require(len(positions) == 11 and {p["model"] for p in positions} == {"H", "B", "M"},
            "unexpected position coverage", action="validate_join")
    return positions, module, dict(locked.used)

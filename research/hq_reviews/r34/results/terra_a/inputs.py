"""Закрепленные входы R34 и изолированный отбор условных цен"""

import csv
import hashlib
import io
from pathlib import Path


R34 = "research/hq_reviews/r34/"
HANDOFF = R34 + "inputs/handoff.sha256"
KIT = R34 + "inputs/kit.csv"
EXITS = R34 + "inputs/exits.csv"
ROLE = R34 + "results/terra_a/"
FROZEN = ROLE + "FROZEN_LIMITS.csv"
CLOSES = "research/hq_reviews/r25/results/terra_a/closes.csv"
R33_DEPTH = "research/hq_reviews/r33/results/terra_a/depth.py"
R33_SUMMARY = "research/hq_reviews/r33/results/terra_a/output/summary.json"
HANDOFF_SHA = "8f64a38a7e7cb37408bd8d3fcc8863b6bd6a7afb5dca50bbf3892084f6fee9fa"
INPUTS_SHA = "8a5246d7dbc94fa713f293c4dc7a080fdd8335d903ddc6348e45bd466f897f6f"
FROZEN_SHA = "8d5507e1d7486bbbfc517ff403f9f5aaa90a81ee486ec4d0e1af3a90f4b20e84"
CLOSE_FIELDS = ("signal", "date", "security_id", "source_rows", "source_status", "source_close_usd",
                "share_factor_from_anchor", "cash_failure", "basis_failure", "unit", "unit_evidence",
                "admissible", "admissible_close_usd", "reason")
EXIT_FIELDS = ("model", "signal", "security_id", "symbol", "shares", "mark_usd", "authorization")


class Stop(ValueError):
    """Остановка с путем, действием и причиной"""

    def __init__(self, reason, *, path="", action="verify_input"):
        super().__init__(reason)
        self.reason, self.path, self.action = str(reason), path, action


def require(condition, reason, *, path="", action="verify_input"):
    if not condition:
        raise Stop(reason, path=path, action=action)


def sha(raw):
    return hashlib.sha256(raw).hexdigest()


def csv_rows(raw, expected):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        require(tuple(reader.fieldnames or ()) == tuple(expected), "invalid CSV header", action="verify_schema")
        rows = list(reader)
        require(all(None not in row and all(isinstance(value, str) for value in row.values()) for row in rows),
                "malformed CSV row", action="verify_schema")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop("malformed CSV", action="verify_schema") from error


class Locked:
    """Проверить хеш описи и каждого реально прочитанного входа"""

    def __init__(self, root):
        self.root = Path(root).resolve()
        self.expected = {HANDOFF: HANDOFF_SHA, R34 + "inputs.json": INPUTS_SHA, FROZEN: FROZEN_SHA}
        self.used = {}
        raw = self.read(HANDOFF)
        try:
            for line in raw.decode("utf-8").splitlines():
                digest, path = line.split("  ", 1)
                require(path not in self.expected, "duplicate handoff entry", path=path, action="verify_handoff")
                require(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest),
                        "invalid handoff SHA", path=path, action="verify_handoff")
                self.expected[path] = digest
        except (UnicodeError, ValueError) as error:
            if isinstance(error, Stop):
                raise
            raise Stop("invalid handoff", path=HANDOFF, action="verify_handoff") from error
        for row in csv_rows(self.read(KIT), ("path", "sha256")):
            path, digest = row["path"], row["sha256"]
            require(len(digest) == 64 and all(c in "0123456789abcdef" for c in digest),
                    "invalid kit SHA", path=path, action="verify_kit")
            if path in self.expected:
                require(self.expected[path] == digest, "conflicting input SHA", path=path, action="verify_kit")
            self.expected[path] = digest

    def read(self, rel):
        require(isinstance(rel, str) and rel in self.expected, "missing independent input SHA", path=str(rel))
        candidate = (self.root / rel).resolve()
        require(candidate.is_relative_to(self.root), "input path escapes root", path=rel)
        try:
            raw = candidate.read_bytes()
        except OSError as error:
            raise Stop("input unavailable", path=rel) from error
        digest = sha(raw)
        require(digest == self.expected[rel], "input SHA mismatch", path=rel)
        self.used[rel] = digest
        return raw


def select_prices(raw, security_ids):
    """Сопоставить только четыре целевых ключа, без цен других дат"""
    expected = set(security_ids)
    require(expected and all(isinstance(s, str) and s for s in expected), "invalid security keys", action="select_price")
    matches = {security_id: [] for security_id in expected}
    for row in csv_rows(raw, CLOSE_FIELDS):
        if row["signal"] == "2020-02-28" and row["date"] == "2020-03-02" and row["security_id"] in expected:
            matches[row["security_id"]].append(row)
    selected, issues = {}, []
    for security_id in sorted(expected):
        found = matches[security_id]
        if len(found) == 1:
            selected[security_id] = found[0]
        else:
            selected[security_id] = None
            issues.append({"security_id": security_id, "status": "UNKNOWN", "action": "select_price",
                           "reason": "missing target price" if not found else "duplicate target price"})
    return selected, issues

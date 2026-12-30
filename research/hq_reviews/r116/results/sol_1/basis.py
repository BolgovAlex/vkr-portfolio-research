"""Контроль известности единицы при переносе одного остатка."""


def split_evidence(events):
    from api import positive_price

    splits = [r for r in events if r["kind"] == "splits"]
    if not splits:
        return "NO_RECORDED_SPLIT", None
    if any(r["status"] != "quantity_split_with_document" or r["basis_failure"] == "1" for r in splits):
        return "UNKNOWN", None
    factors = {positive_price(r, "factor") for r in splits}
    if None in factors or len(factors) != 1:
        return "UNKNOWN", None
    return "DOCUMENTED", factors.pop()


class Basis:
    """Запоминает разрыв пути и переносит его только на общей сессии."""

    def __init__(self):
        self.last = {}
        self.in_path = {}
        self.carried = {}

    def advance(self, issue, session, rows, events, split_status):
        date = rows[0]["date"]
        keys = [(issue, r["signal"]) for r in rows]
        basis_event_signals = {e["signal"] for e in events if e["basis_failure"] == "1"}
        for key, row in zip(keys, rows, strict=True):
            previous = self.last.get(key)
            if previous is not None and session != previous + 1:
                self.in_path.setdefault(key, (date, "MISSING_SESSION"))
            if row["basis_failure"] == "1" or row["signal"] in basis_event_signals:
                self.in_path.setdefault(key, (date, "BASIS_FAILURE"))
            if row["quote"] == "BASIS":
                self.in_path.setdefault(key, (date, "UNRESOLVED_BASIS"))
            self.last[key] = session

        candidates = [
            item for key in keys for item in (self.in_path.get(key), self.carried.get(key))
            if item is not None
        ]
        if split_status == "UNKNOWN":
            candidates.append((date, "UNRESOLVED_ACTION"))
        inherited = min(candidates, default=None)
        if inherited is not None:
            for key in keys:
                self.carried[key] = inherited
        return self.in_path.get(keys[0]), inherited

"""Плановые сроки денежных прав по условным целым количествам V16 и C16"""

from bisect import bisect_left
from collections import Counter, defaultdict
from dataclasses import dataclass
from fractions import Fraction

from r128.results.sol_3.api import rights
from r129.results.sol_3.api import SessionCalendar, schedule


END = "2021-12-31"
UNKNOWN = "UNKNOWN"
DELAYS = (0, 1, 5)
FIELDS = ("missing", "positive", "elapsed", "pending", "unknown", "shared", "unresolved")
DETAILS = (
    "session_gap_paths", "unit_unknown_paths", "cash_unresolved_paths", "cash_gap_without_record_paths",
    "entry_excluded", "paths_without_record_to_e", "incompatible_entry_paths",
    "amount_known", "amount_unknown", "amount_and_date_known", "amount_and_plan_known",
    "amount_known_date_unknown", "outside_right_edge",
)


@dataclass(frozen=True)
class Claim:
    security_id: str
    day: str
    amount: Fraction | None
    first_index: int | None
    after_window: bool

    def status(self, decision, delay):
        if self.after_window:
            return "pending"
        if self.first_index is None:
            return "unknown"
        return "elapsed" if self.first_index + delay <= decision else "pending"


def _session_index(sessions, day):
    if not isinstance(day, str):
        raise ValueError("sessions: INVALID_DAY")
    i = bisect_left(sessions.days, day)
    if i == len(sessions.days) or sessions.days[i] != day:
        raise ValueError(f"{day}: NOT_A_CALENDAR_SESSION")
    return i


def _month(day):
    return 12 * int(day[:4]) + int(day[5:7])


def _window(signal, frame, following, sessions):
    if not isinstance(sessions, SessionCalendar):
        raise ValueError("sessions: EXPECTED_SESSION_CALENDAR")
    if not isinstance(signal, dict) or not isinstance(frame, dict):
        raise ValueError("calendar: EXPECTED_SIGNAL_AND_FRAME")
    old, end = signal.get("day"), frame.get("day")
    first, decision = (_session_index(sessions, d) for d in (old, end))
    expected = sessions.days[first:decision + 1]
    span = frame.get("span")
    if (frame.get("start") != old or _month(end) != _month(old) + 1
            or not isinstance(span, (list, tuple)) or tuple(span) != expected):
        raise ValueError(f"{end}: INVALID_ACCOUNT_WINDOW")
    if following is None:
        if end != END:
            raise ValueError(f"{end}: MISSING_FOLLOWING_FRAME")
        return expected[1:], decision
    next_span = following.get("span") if isinstance(following, dict) else None
    if (end == END or not isinstance(next_span, (list, tuple)) or following.get("start") != end
            or len(next_span) < 2 or decision + 1 == len(sessions.days)
            or tuple(next_span[:2]) != sessions.days[decision:decision + 2]):
        raise ValueError(f"{end}: INVALID_SHARED_SESSION")
    return sessions.days[first + 1:decision + 2], decision


def _selected_rows(old, end, days, frame, following, keys):
    before_shared = {day for day in days if day <= end}
    rows = defaultdict(list)
    actions = [row for row in frame["actions"] if row["day"] in before_shared]
    for row in frame["nominal"]:
        sid = row["security_id"]
        if sid in keys and row["anchor"] == old and row["date"] in before_shared:
            rows[sid].append(row)
    if following is not None:
        shared = days[-1]
        actions.extend(row for row in following["actions"] if row["day"] == shared)
        for row in following["nominal"]:
            sid = row["security_id"]
            if sid in keys and row["date"] == shared and row["anchor"] in (old, end):
                rows[sid].append(row)
    return rows, actions


def measure(signal, quantities, frame, following, sessions):
    """Возвращает счетчики и суммы по правам в памяти для отчета своей роли"""
    days, decision = _window(signal, frame, following, sessions)
    end = frame["day"]
    members = signal.get("members")
    if not isinstance(members, dict) or not isinstance(quantities, dict) or quantities.keys() != members.keys():
        raise ValueError(f"{end}: QUANTITIES_MUST_MATCH_SIGNAL_KEYS")
    if any(v is not None and (type(v) is not int or v < 0) for v in quantities.values()):
        raise ValueError(f"{end}: INVALID_QUANTITY")
    if any(not isinstance(m, dict) or "cusip" not in m
           or m["cusip"] is not None and (not isinstance(m["cusip"], str) or not m["cusip"])
           for m in members.values()):
        raise ValueError(f"{end}: INVALID_CUSIP_FIELD")
    old = signal["day"]
    count = Counter(missing=sum(v is None for v in quantities.values()),
                    positive=sum(v is not None and v > 0 for v in quantities.values()))
    cusips = Counter(member["cusip"] for member in members.values() if member["cusip"] is not None)
    keys, claims = {}, []
    for ticker, quantity in quantities.items():
        if quantity is None or quantity == 0:
            continue
        sid = members[ticker]["cusip"]
        if not isinstance(sid, str) or not sid or cusips[sid] != 1:
            count["unresolved"] += 1
            count["incompatible_entry_paths"] += 1
            continue
        keys[sid] = quantity
    if not keys:
        return {key: count[key] for key in (*FIELDS, *DETAILS)}, tuple(claims), decision

    rows, actions = _selected_rows(old, end, days, frame, following, keys)
    for sid, quantity in keys.items():
        own_rows = rows[sid]
        state = rights(old, end, sid, days[-1], own_rows, actions, expected_days=days)
        records = schedule(old, end, sid, days, own_rows, actions, sessions)
        path_days = {r["date"] for r in own_rows if r["anchor"] == old and r["kind"] == "path"}
        gap = any(d not in path_days for d in days)
        entry_ok = state["entry_day"] == days[0]
        unit_unknown = state["basis"] == UNKNOWN or not entry_ok
        cash_gaps = state["cash_terms_unresolved"] or ()
        cash_unknown = bool(cash_gaps) or any(
            record["amount_usd"] is None or record["payable_on"] is None for record in records
        )
        event_days = {event["day"] for event in state["events"] if event["kind"] == "dividend"}
        count["incompatible_entry_paths"] += not entry_ok
        count["session_gap_paths"] += gap
        count["unit_unknown_paths"] += unit_unknown
        count["cash_unresolved_paths"] += cash_unknown
        count["cash_gap_without_record_paths"] += any(d not in event_days for d in cash_gaps)
        count["unresolved"] += gap or unit_unknown or cash_unknown
        count["entry_excluded"] += sum(
            e["kind"] == "dividend" and e["ownership"] == "ENTRY_EXCLUDED" for e in state["events"]
        )

        accrued = [record for record in records if record["day"] <= end]
        count["paths_without_record_to_e"] += not accrued
        count["shared"] += len(records) - len(accrued)
        for record in accrued:
            # R128 выражает сумму до разрыва на исходную единицу, даже если позже путь стал UNKNOWN
            per_share = record["amount_usd"] if entry_ok else None
            amount = per_share * quantity if per_share is not None else None
            first = record["first_session"]
            after_window = ("PAYMENT_OUTSIDE_WINDOW" in record["reason"].split("|")
                            or record["payable_on"] is not None and record["payable_on"] > sessions.days[-1])
            index = _session_index(sessions, first) if first is not None else None
            claim = Claim(sid, record["day"], amount, index, after_window)
            status = claim.status(decision, 0)
            count[status] += 1
            count["amount_known"] += amount is not None
            count["amount_unknown"] += amount is None
            count["amount_and_date_known"] += amount is not None and record["payable_on"] is not None
            count["amount_and_plan_known"] += amount is not None and status != "unknown"
            count["amount_known_date_unknown"] += amount is not None and status == "unknown"
            count["outside_right_edge"] += after_window
            claims.append(claim)
    return {key: count[key] for key in (*FIELDS, *DETAILS)}, tuple(claims), decision


def calendar(signal, quantities, frame, following, sessions):
    """Счетчики записей R130 в исходных единицах, без применения размера позиции"""
    counts, _, _ = measure(signal, quantities, frame, following, sessions)
    return {key: counts[key] for key in FIELDS}

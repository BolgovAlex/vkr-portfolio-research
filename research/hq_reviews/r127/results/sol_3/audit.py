"""Потоковый проход по условному номинальному пути без вывода ключей"""

import json
from bisect import bisect_right
from collections import Counter, defaultdict, deque
from hashlib import sha256

from api import UNKNOWN, units


PREFIX = "2011-03-31"
COUNT_FIELDS = (
    "paths", "expected_sessions", "valid_quotes", "valued_sessions", "quote_refusals",
    "paths_with_quote_refusal", "basis_unknown_sessions", "same_day_basis_failure_sessions",
    "factor_unknown_sessions",
    "cash_open_sessions", "cash_unknown_sessions", "cash_and_valuation_sessions",
    "cash_and_quote_sessions", "same_day_flag_and_quote_sessions",
    "affected_paths", "new_refused_paths", "documented_splits",
    "unlabeled_entry_factor_changes", "later_factor_changes",
    "paths_missing_entry", "paths_missing_session", "cutoff_paths",
)


def schedule(closes, sessions):
    """Месячный путь включает первую сессию после следующего закрытия"""
    last = sessions[-1]
    result = {}
    for anchor, next_close in zip(closes, closes[1:]):
        left = bisect_right(sessions, anchor)
        right = bisect_right(sessions, next_close)
        full = right < len(sessions)
        result[anchor] = (sessions[left:right + 1], sessions[right] if full else last, not full)
    return result


def trajectories(feed, root, asof):
    closes, sessions = feed.dates(asof), feed.sessions(asof)
    plan = schedule(closes, sessions)
    last_two = deque(maxlen=2)
    finished = set()
    for frame in feed.frames(asof, root, include=("nominal",)):
        when = frame["day"]
        for row in frame["nominal"]:
            a, d = row["anchor"], row["date"]
            if a in finished or a not in plan or not frame["start"] < d <= when or d not in plan[a][0]:
                raise ValueError(f"{when}/{d}: NOMINAL_ROW_OUTSIDE_SCHEDULE")
        last_two.append(frame["nominal"])
        active = {row["anchor"] for block in last_two for row in block}
        due = {a for a in active - finished if plan[a][1] <= when}
        if not due:
            continue
        by_day = defaultdict(list)
        owned = defaultdict(set)
        for block in last_two:
            for row in block:
                a, security_id, d = row["anchor"], row["security_id"], row["date"]
                by_day[security_id, d].append(row)
                if a in due:
                    owned[a].add(security_id)
        for a in sorted(due):
            dates, _, truncated = plan[a]
            for security_id in sorted(owned[a]):
                rows = [row for d in dates for row in by_day[security_id, d]]
                yield a, security_id, dates, rows, truncated
        finished.update(due)


def measures(dates, observed):
    counters = Counter(paths=1, expected_sessions=len(dates))
    first = {}
    rejected, extra, valued_and_cash = set(), set(), set()
    for d in dates:
        row = observed[d]
        price_ok = row["price"] is not None
        valuation_ok = row["valuation"] is not None
        cash_open = row["cash_issue"] is True
        counters["valid_quotes"] += price_ok
        counters["valued_sessions"] += valuation_ok
        counters["quote_refusals"] += not price_ok
        counters["basis_unknown_sessions"] += row["basis"] == UNKNOWN
        counters["same_day_basis_failure_sessions"] += row["basis_flag"] is True
        counters["factor_unknown_sessions"] += row["factor"] is None
        counters["cash_open_sessions"] += cash_open
        counters["cash_unknown_sessions"] += row["cash_issue"] is None
        counters["cash_and_quote_sessions"] += cash_open and price_ok
        counters["cash_and_valuation_sessions"] += cash_open and valuation_ok
        counters["same_day_flag_and_quote_sessions"] += row["cash_flag"] is True and price_ok
        counters["documented_splits"] += row["unit_change"] == "DOCUMENTED_SPLIT_AT_ENTRY"
        counters["unlabeled_entry_factor_changes"] += row["unit_change"] == "ENTRY_FACTOR_CHANGE_WITHOUT_EVENT"
        counters["later_factor_changes"] += row["unit_change"] == "ARCHIVE_FACTOR_CHANGE"
        if not price_ok:
            rejected.add(d)
            first.setdefault("QUOTE", (d, row["price_reason"]))
        if row["basis"] == UNKNOWN:
            first.setdefault("UNIT_BASIS", (d, row["basis_reason"]))
        if row["factor_status"] == "MISSING_OR_INVALID_FACTOR":
            first.setdefault("SHARE_FACTOR", (d, row["factor_status"]))
        if cash_open:
            first.setdefault("CASH", (d, row["cash_reason"]))
            if price_ok:
                extra.add(d)
            if valuation_ok:
                valued_and_cash.add(d)
        elif row["cash_issue"] is None:
            first.setdefault("MISSING_CASH_EVIDENCE", (d, row["cash_reason"]))
    first["STRICT_TIME"] = (dates[0], "NO_RECEIPT_OR_VERSION_EVIDENCE")
    counters["paths_with_quote_refusal"] = int(bool(rejected))
    counters["affected_paths"] = int(bool(extra))
    counters["new_refused_paths"] = int(bool(extra) and not rejected)
    return counters, first, rejected, extra, valued_and_cash


def _fingerprint(digest, anchor, security_id, states):
    prefix = {d: row for d, row in states.items() if d <= PREFIX}
    if prefix:
        line = json.dumps([anchor, security_id, prefix], sort_keys=True, separators=(",", ":"), allow_nan=False)
        digest.update((line + "\n").encode())
    return len(prefix)


def audit(feed, root, asof):
    totals, months = Counter(), defaultdict(Counter)
    blockers = defaultdict(lambda: dict(paths=0, signals=set(), first=None, last=None))
    first_months = Counter()
    ordinary_dates, extra_dates, anchors, valued_dates = set(), set(), set(), set()
    prefix_digest = sha256()
    prefix_paths = prefix_sessions = 0

    for a, security_id, dates, rows, truncated in trajectories(feed, root, asof):
        states = units(a, security_id, dates, rows)
        counts, first, rejected, extra, valued_and_cash = measures(dates, states)
        own = [row for row in rows if row["anchor"] == a]
        entries = sum(row["kind"] == "entry" for row in own)
        path_rows = len(own) - entries
        counts["paths_missing_entry"] = int(entries == 0)
        counts["paths_missing_session"] = int(path_rows < len(dates))
        counts["cutoff_paths"] = int(truncated)
        counts["entry_rows"] = entries
        counts["path_rows"] = path_rows
        totals.update(counts)
        months[a].update(counts)
        ordinary_dates.update(rejected)
        extra_dates.update(extra)
        valued_dates.update(valued_and_cash)
        if extra:
            anchors.add(a)

        for kind, (d, reason) in first.items():
            bucket = blockers[kind, reason]
            bucket["paths"] += 1
            bucket["signals"].add(a)
            bucket["first"] = min(bucket["first"] or d, d)
            bucket["last"] = max(bucket["last"] or d, d)
            first_months[kind, reason, d[:7]] += 1
        size = _fingerprint(prefix_digest, a, security_id, states)
        prefix_paths += size > 0
        prefix_sessions += size

    decisions = {d for d in feed.dates(asof) if feed.FIRST <= d <= feed.LAST}
    return dict(
        totals=totals, monthly=months, blockers=blockers, first_months=first_months,
        chronology=dict(
            ordinary_refusal_dates=len(ordinary_dates), extra_refusal_dates=len(extra_dates),
            new_refusal_dates=len(extra_dates - ordinary_dates),
            false_rule_refusal_dates=len(ordinary_dates | extra_dates),
            affected_anchor_signals=len(anchors), affected_signal_session_dates=len(extra_dates & decisions),
            cash_and_valuation_dates=len(valued_dates),
        ),
        prefix_hash=prefix_digest.hexdigest(), prefix_paths=prefix_paths, prefix_sessions=prefix_sessions,
    )

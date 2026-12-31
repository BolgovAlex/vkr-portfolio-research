"""Переход состава между двумя закрытиями и отдельное назначение S04"""

from collections import defaultdict

from r126.results.sol_1.api import identify
from r127.results.sol_1.api import link

NAMESPACES = ("permno", "cusip")


def _different_key(previous, current):
    return any(
        previous[key] is not None and current[key] is not None and previous[key] != current[key]
        for key in NAMESPACES
    )


def _ambiguous(row):
    return "AMBIGUOUS" in row["reason"] or "SHARED_ID" in row["reason"]


def _transition(ticker, initial, right, matches, claimants):
    same_name = right.get(ticker)
    targets = set(matches.values())
    if same_name is not None and _different_key(initial, same_name):
        return None, "CONFLICT", "REUSED_TICKER"
    if len(targets) > 1:
        return None, "CONFLICT", "NAMESPACES_DISAGREE"
    if not targets:
        if same_name is None:
            return None, "OUTSIDE", "TICKER_ABSENT_NO_MATCH"
        if _ambiguous(initial) or _ambiguous(same_name):
            return None, "CONFLICT", "AMBIGUOUS_CANDIDATE"
        return None, "UNKNOWN", "NO_COMMON_KEY"

    target = next(iter(targets))
    current = right[target]
    if len(claimants[target]) > 1:
        return None, "CONFLICT", "MULTIPLE_START_LABELS"
    if _different_key(initial, current):
        return None, "CONFLICT", "TARGET_KEY_DISAGREES"
    if _ambiguous(initial) or _ambiguous(current):
        return None, "CONFLICT", "AMBIGUOUS_CANDIDATE"
    if ticker == target:
        return target, "SAME", "SAME_KEY_SAME_TICKER"
    return target, "RENAMED", "SAME_KEY_NEW_TICKER"


def bridge(previous, current) -> dict:
    """Сохранить каждую стартовую метку и проверить оба типа ключа независимо"""
    assignments = link(previous, current)
    left = identify(previous)
    right = identify(current)
    by_key = {
        namespace: {row[namespace]: ticker for ticker, row in right.items() if row[namespace] is not None}
        for namespace in NAMESPACES
    }
    matches = {
        ticker: {
            namespace: by_key[namespace][row[namespace]]
            for namespace in NAMESPACES
            if row[namespace] in by_key[namespace]
        }
        for ticker, row in left.items()
    }
    claimants = defaultdict(set)
    for ticker, evidence in matches.items():
        for target in evidence.values():
            claimants[target].add(ticker)

    result = {}
    for ticker, row in left.items():
        target, state, reason = _transition(ticker, row, right, matches[ticker], claimants)
        assignment = assignments[ticker]
        result[ticker] = {
            "cusip": row["cusip"],
            "permno": row["permno"],
            "next_ticker": target,
            "state": state,
            "price": assignment["price"],
            "reason": reason,
            "matched_on": list(matches[ticker]) if target is not None else [],
            "scheduled": assignment["scheduled"],
            "price_reason": assignment["reason"],
        }
    return result

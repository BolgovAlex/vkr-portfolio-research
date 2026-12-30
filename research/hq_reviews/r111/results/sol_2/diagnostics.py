"""Ретроспективное сравнение уже отобранных списков без расчета сделок."""

from collections import Counter, defaultdict
from statistics import median


def _failed_pool(t, key, dates, flags, ready, selection):
    current = flags[t].get(key)
    if current is None:
        return "CURRENT_KEY_ABSENT", []
    if not selection.flag(current, "price7"):
        return "CURRENT_PRICE7_MISSING", []
    issues = list(selection.history_issues(t, key, flags, ready, dates[t]["cutoff"], "price7"))
    if not issues:
        raise ValueError(f"STOP unexplained departure/{t}/{key}")
    return issues[0][1], issues


def _departed(t, group, key, slot, after, pool_slots, dates, flags, ready, selection):
    current = flags[t].get(key)
    position = pool_slots.get(key)
    if position is not None:
        reason, issues = "SLICE_BOUNDARY", []
    else:
        reason, issues = _failed_pool(t, key, dates, flags, ready, selection)
    opposite = {"FIRST": "LAST", "LAST": "FIRST"}[group]
    other = after[opposite]
    return dict(
        t=t, group=group, key=key, prior_slot=slot,
        prior_rank=flags[t - 1][key]["rank"],
        current_rank=current["rank"] if current is not None else None,
        pool_slot=position, other_group_slot=other.index(key) if key in other else None,
        reason=reason, first_failed_s=issues[0][0] if issues else None, failed_months=len(issues),
    )


def full_pool_losses(pools, dates, flags, ready, selection):
    counts = Counter()
    transitions = 0
    for t, keys in sorted(pools.items()):
        if t - 1 not in pools:
            continue
        transitions += 1
        for key in set(pools[t - 1]) - set(keys):
            reason, _ = _failed_pool(t, key, dates, flags, ready, selection)
            counts[reason] += 1
    return dict(transitions=transitions, lost=sum(counts.values()), reasons=dict(counts))


def compare_groups(t, before, after, pool, dates, flags, ready, selection):
    changes, departures, moves = [], [], []
    pool_slots = {key: i for i, key in enumerate(pool)}
    for group in selection.GROUPS:
        left, right = before[group], after[group]
        old = {key: i for i, key in enumerate(left)}
        new = {key: i for i, key in enumerate(right)}
        kept = old.keys() & new.keys()
        shifted = 0
        for key, old_slot in old.items():
            new_slot = new.get(key)
            if new_slot is None:
                departures.append(_departed(t, group, key, old_slot, after, pool_slots,
                                            dates, flags, ready, selection))
            elif new_slot != old_slot:
                old_prefix = set(left[:old_slot])
                new_prefix = set(right[:new_slot])
                entered_before = len(new_prefix - kept)
                removed_before = len(old_prefix - kept)
                kept_before_delta = len(new_prefix & kept) - len(old_prefix & kept)
                delta = new_slot - old_slot
                if delta != entered_before - removed_before + kept_before_delta:
                    raise ValueError(f"STOP shift identity/{t}/{group}/{key}")
                shifted += 1
                moves.append(dict(t=t, group=group, key=key, from_slot=old_slot, to_slot=new_slot,
                                  delta=delta, entered_before=entered_before, removed_before=removed_before,
                                  kept_before_delta=kept_before_delta,
                                  right_at_old_slot=right[old_slot] if old_slot < len(right) else None))
        changes.append(dict(t=t, group=group, kept=len(kept), entered=len(new) - len(kept),
                            removed=len(old) - len(kept), shifted=shifted))
    return changes, departures, moves


def _runs(months):
    start = end = None
    for t in months:
        if end is None:
            start = t
        elif t != end + 1:
            yield start, end
            start = t
        end = t
    if end is not None:
        yield start, end


def spells(groups_by_t, group, last_t):
    key_dates = defaultdict(list)
    for t, groups in sorted(groups_by_t.items()):
        for key in groups[group]:
            key_dates[key].append(t)
    first_t = min(groups_by_t)
    rows = []
    for key, months in sorted(key_dates.items()):
        for start, end in _runs(months):
            if end + 1 in groups_by_t:
                endpoint = "EXIT_OBSERVED"
            elif end == last_t:
                endpoint = "RIGHT_CENSORED"
            else:
                endpoint = "NEXT_GROUP_UNDEFINED"
            rows.append(dict(group=group, key=key, start_t=start, end_t=end, months=end - start + 1,
                             starts_at_first=int(start == first_t), endpoint=endpoint))
    return rows


def longest_same(groups_by_t, group, ordered):
    best = None
    previous = None
    start = None
    for t, groups in sorted(groups_by_t.items()):
        keys = tuple(groups[group]) if ordered else frozenset(groups[group])
        if previous is None or t != previous[0] + 1 or keys != previous[1]:
            start = t
        length = t - start + 1
        if best is None or length > best["months"]:
            best = dict(start_t=start, end_t=t, months=length)
        previous = t, keys
    return best


def _tenures(rows: list[dict]):
    if not rows:
        return dict(spells=0, unique_keys=0, observed_key_months=0, median_observed_months=None,
                    mean_observed_months=None, completed=None, right_censored=None, longest=None)
    lengths = [row["months"] for row in rows]
    completed = [row["months"] for row in rows if row["endpoint"] == "EXIT_OBSERVED"]
    censored = [row["months"] for row in rows if row["endpoint"] == "RIGHT_CENSORED"]
    return dict(spells=len(rows), unique_keys=len({row["key"] for row in rows}), observed_key_months=sum(lengths),
                median_observed_months=median(lengths), mean_observed_months=sum(lengths) / len(lengths),
                completed=dict(count=len(completed), median_months=median(completed) if completed else None),
                right_censored=dict(count=len(censored), median_observed_months=median(censored) if censored else None),
                longest=max(rows, key=lambda row: row["months"]))


def _summarize(group, changes, exits, moves, tenures, groups_by_t):
    selected = [row for row in changes if row["group"] == group]
    departures = [row for row in exits if row["group"] == group]
    shifted = [row for row in moves if row["group"] == group]
    reasons = Counter(row["reason"] for row in departures)
    kept = sum(row["kept"] for row in selected)
    slot_pairs = slot_correct = shared_order_changes = 0
    for row in selected:
        t = row["t"]
        old, new = groups_by_t[t - 1][group], groups_by_t[t][group]
        common = set(old) & set(new)
        slot_pairs += len(old)
        slot_correct += sum(left == right for left, right in zip(old, new))
        old_common = [key for key in old if key in common]
        new_common = [key for key in new if key in common]
        shared_order_changes += int(old_common != new_common)
    if slot_correct != kept - len(shifted):
        raise ValueError(f"STOP slot totals/{group}")
    return dict(
        transitions=len(selected), transitions_with_departure=sum(row["removed"] > 0 for row in selected),
        transitions_with_shift=sum(row["shifted"] > 0 for row in selected),
        kept=kept, departed=len(departures), still_in_pool=reasons["SLICE_BOUNDARY"],
        still_in_other_slice=sum(row["other_group_slot"] is not None for row in departures),
        fail_pool=len(departures) - reasons["SLICE_BOUNDARY"], reasons=dict(reasons),
        shifted=len(shifted), shifted_earlier=sum(row["delta"] < 0 for row in shifted),
        slot_pairs=slot_pairs, same_key_at_slot=slot_correct, different_key_at_slot=slot_pairs - slot_correct,
        shared_order_changes=shared_order_changes,
        shifted_later=sum(row["delta"] > 0 for row in shifted),
        shifted_from_entries_and_exits=sum(row["kept_before_delta"] == 0 for row in shifted),
        shifted_with_kept_rank_change=sum(row["kept_before_delta"] != 0 for row in shifted),
        max_shift=max(shifted, key=lambda row: abs(row["delta"]), default=None),
        departure_example=next((row for row in departures if row["reason"] == "SLICE_BOUNDARY"), None),
        longest_same_set=longest_same(groups_by_t, group, ordered=False),
        longest_same_order=longest_same(groups_by_t, group, ordered=True),
        tenure=_tenures([row for row in tenures if row["group"] == group]),
    )


def transitions(pools_by_t, groups_by_t, dates, flags, ready, selection):
    changes, exits, moves = [], [], []
    for t, after in sorted(groups_by_t.items()):
        if t - 1 in groups_by_t:
            observed = compare_groups(t, groups_by_t[t - 1], after, pools_by_t[t], dates, flags, ready, selection)
            for total, rows in zip((changes, exits, moves), observed):
                total.extend(rows)
    tenures = [row for group in selection.GROUPS for row in spells(groups_by_t, group, max(dates))]
    summary: dict[str, dict] = {group: _summarize(group, changes, exits, moves, tenures, groups_by_t) for group in selection.GROUPS}
    unique = {(row["t"], row["key"]): row for row in exits}
    reasons = Counter(row["reason"] for row in unique.values())
    history = [row for row in exits if row["first_failed_s"] is not None]
    summary["unique_departures"] = dict(
        pairs=len(unique), slice_only=reasons["SLICE_BOUNDARY"],
        failed_pool=len(unique) - reasons["SLICE_BOUNDARY"], reasons=dict(reasons),
    )
    summary["historic_failures"] = dict(
        occurrences=len(history), only_new_month=sum(
            row["failed_months"] == 1 and row["first_failed_s"] == row["t"] - 2 for row in history
        ),
        example=history[0] if history else None,
    )
    return changes, exits, moves, tenures, summary

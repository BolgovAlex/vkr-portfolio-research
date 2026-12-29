"""Покрытие путей на оси решений и очередь недостающих свидетельств"""

from collections import Counter, defaultdict

from r101_registry import COMPLETE, CENSORED, ENTRY_EVENT_GAPS, EVENT_KEY, PATH_KEY


def _key(row, columns):
    return tuple(row[k] for k in columns)


def path_flags(paths, events, by_path):
    result = {}
    for key, path in paths.items():
        links = by_path.get(key, [])
        blocked = {tuple(r[k] for k in EVENT_KEY) for r in links
                   if events[tuple(r[k] for k in EVENT_KEY)]["term_gap"]}
        entry_price = path["quote_status"] == "unresolved_price_basis"
        daily_price = path["path_status"] == "daily_price_path_incomplete" or (path["unpriced_days"] or 0) > 0
        source_entry_event = path["entry_event_status"] in ENTRY_EVENT_GAPS
        source_path_event = path["path_status"] == "holder_event_incomplete" or (path["blocked_events"] or 0) > 0
        at_entry = source_entry_event or any(r["placement"] == "ENTRY" and _key(r, EVENT_KEY) in blocked for r in links)
        along = any(r["placement"] in ("INSIDE", "END", "PATH_END_UNKNOWN")
                    and _key(r, EVENT_KEY) in blocked for r in links)
        price = entry_price or daily_price
        event = source_entry_event or source_path_event or bool(blocked)
        censored = path["path_status"] == CENSORED
        quarantine = path["label_quarantine"] == 1
        unknown = (path["unpriced_days"] is None or path["blocked_events"] is None or
                   path["label_quarantine"] is None or path["entry"] is None or path["end"] is None or
                   not path["quote_status"] or not path["entry_event_status"] or not path["path_status"])
        source_complete = path["path_status"] == COMPLETE and path["label_quarantine"] == 0
        reason = "|".join(name for name, flag in (
            ("PRICE", price), ("EVENT", event), ("CENSORED", censored), ("QUARANTINE", quarantine),
            ("UNKNOWN_FIELDS", unknown and not censored)) if flag) or "NO_RECORDED_BLOCK"
        result[key] = {
            "price": price, "event": event, "censored": censored, "quarantine": quarantine,
            "entry_price": entry_price, "daily_price": daily_price,
            "entry_event": at_entry, "inside_event": along, "event_keys": blocked,
            "source_complete": source_complete, "source_complete_with_link_gap": source_complete and bool(blocked),
            "complete_with_evidence": source_complete and not (price or event or censored or quarantine or unknown),
            "source_event_without_term_link": (source_entry_event or source_path_event) and not blocked,
            "zero_link_rows": not links, "intersection": reason,
        }
    return result


def _month_group(rows):
    by_month = defaultdict(list)
    for row in rows:
        by_month[row["signal_date"][:7]].append(row)
    return by_month


def monthly(timeline, cohorts, candidates, paths, links, registry, flags):
    cohorts_by = _month_group(cohorts)
    candidates_by = _month_group(candidates)
    paths_by = _month_group(paths.values())
    links_by = _month_group(links)
    rows, overlaps = [], []
    for axis in timeline:
        month = axis["month"]
        source_paths, source_links = paths_by[month], links_by[month]
        source = cohorts_by[month]
        n_candidates = len(candidates_by[month]) if source else None
        tracks = [flags[_key(r, PATH_KEY)] for r in source_paths]
        eligible_links = [r for r in source_links if registry[_key(r, EVENT_KEY)]["candidate_payable_on"]]
        missing_paths = n_candidates - len(source_paths) if n_candidates is not None else None
        rows.append({
            "month": month, "return_month": axis["return_month"],
            "cohort_status": "CONDITIONAL" if source else "NO_COHORT_SOURCE",
            "expected_cohort_positions": source[0]["expected_cohort_positions"] if source else None,
            "candidate_keys": n_candidates, "missing_path_keys": missing_paths,
            "path_rows": len(source_paths), "event_rows": len(source_links),
            "event_keys": len({_key(r, EVENT_KEY) for r in source_links}),
            "complete_paths": sum(f["source_complete"] for f in tracks),
            "complete_no_known_cause": sum(f["complete_with_evidence"] for f in tracks),
            "complete_with_link_gap": sum(f["source_complete_with_link_gap"] for f in tracks),
            **{f"{n}_paths": sum(f[n] for f in tracks) for n in (
                "price", "event", "censored", "quarantine", "entry_price", "daily_price",
                "entry_event", "inside_event", "source_event_without_term_link", "zero_link_rows"
            )},
            "price_and_event_paths": sum(f["price"] and f["event"] for f in tracks),
            "known_planned_links": len(eligible_links),
            **{k + "_links": sum(r[k] == 1 for r in eligible_links) for k in (
                "after_event_month", "after_event_year", "after_return_month", "after_return_year", "after_path_end"
            )},
            "known_plan_path_end_unknown_links": sum(r["after_path_end"] is None for r in eligible_links),
            "actual_availability_status": "UNKNOWN",
        })
        signatures = Counter(f["intersection"] for f in tracks)
        if missing_paths:
            signatures["NO_PATH_SOURCE"] = missing_paths
        overlaps.extend({"month": month, "intersection": k, "key_rows": n} for k, n in sorted(signatures.items()))
        if n_candidates is None:
            overlaps.append({"month": month, "intersection": "NO_COHORT_SOURCE", "key_rows": None})
    return rows, overlaps


def continuity(rows, predicate):
    current, best, years = [], [], defaultdict(set)
    observed = 0
    for row in rows:
        if predicate(row):
            observed += 1
            current.append(row["month"])
            years[row["return_month"][:4]].add(row["return_month"][5:])
            if len(current) > len(best):
                best = current.copy()
        else:
            current.clear()
    full = sorted(y for y, covered in years.items() if len(covered) == 12)
    return {
        "months": observed, "longest_months": len(best), "first": best[0] if best else None,
        "last": best[-1] if best else None, "full_return_years": len(full), "return_years": "|".join(full),
    }


def windows(timeline, months, links):
    out = []
    for n in (25, 35, 40, 50):
        select = {row["month"] for row in timeline if row[f"y{n}"] == "1"}
        active = [r for r in months if r["month"] in select]
        event_scope = [r for r in links if r["signal_date"][:7] in select]
        stats = {
            "cohort": continuity(active, lambda r: r["candidate_keys"] is not None),
            "path": continuity(active, lambda r: r["path_rows"] > 0),
            "some_complete": continuity(active, lambda r: r["complete_no_known_cause"] > 0),
            "all_admitted_complete": continuity(active, lambda r: bool(r["candidate_keys"]) and
                                                                        r["candidate_keys"] == r["complete_no_known_cause"]),
        }
        out.append({
            "years": n, "required": n * 12, "first_month": min(select), "last_month": max(select),
            "market_status": "UNKNOWN",
            "path_rows": sum(r["path_rows"] for r in active), "event_rows": len(event_scope),
            "event_keys": len({_key(r, EVENT_KEY) for r in event_scope}),
            "complete_paths": sum(r["complete_paths"] for r in active),
            "complete_no_known_cause": sum(r["complete_no_known_cause"] for r in active),
            "months_without_path_source": sum(r["path_rows"] == 0 for r in active),
            "known_candidate_keys_without_path": sum(r["missing_path_keys"] or 0 for r in active),
            "new_walk_completed_years": 0, "market_completed_years": None,
            **{f"{name}_{field}": value for name, stat in stats.items() for field, value in stat.items()},
        })
    return out


def _impact(affected, selected, flags):
    other = {p for p in affected if flags[p]["event_keys"] - selected}
    price = {p for p in affected if flags[p]["price"]}
    return {
        "linked_paths": len(affected), "also_price_paths": len(price), "also_other_event_paths": len(other),
        "also_price_and_other_event_paths": len(price & other),
        "also_censored_paths": sum(flags[p]["censored"] for p in affected),
        "also_quarantine_paths": sum(flags[p]["quarantine"] for p in affected),
        "source_event_without_term_link_paths": sum(flags[p]["source_event_without_term_link"] for p in affected),
    }


def remediation(events, links, flags):
    affected = defaultdict(set)
    for r in links:
        affected[_key(r, EVENT_KEY)].add(_key(r, PATH_KEY))
    per_event = []
    buckets = defaultdict(set)
    for key, row in events.items():
        if not (row["term_gap"] or row["repeat_rows"]):
            continue
        sid, stamp, kind = key
        y = stamp[:4]
        buckets[y, sid].add(key)
        per_event.append({
            "event_year": y, "security_id": sid, "date": stamp, "event_type": kind,
            "reason": row["basis_status"], "term_gap": row["term_gap"], "repeat_rows": row["repeat_rows"],
            "evidence": row["evidence"],
            "funds_evidence": ("Условия денежной компенсации дробей при их наличии" if kind == "splits"
                               else "Проводка погашения и дата расходуемости на счете"),
            **_impact(affected[key], {key}, flags),
        })
    per_issue = []
    for (year, sid), keys in sorted(buckets.items()):
        linked = set().union(*(affected[k] for k in keys))
        per_issue.append({
            "event_year": year, "security_id": sid, "event_keys": len(keys),
            "term_gap_keys": sum(events[k]["term_gap"] for k in keys),
            "repeat_candidate_keys": sum(bool(events[k]["repeat_rows"]) for k in keys),
            "evidence": "|".join(sorted({events[k]["evidence"] for k in keys})),
            **_impact(linked, keys, flags),
        })
    return sorted(per_event, key=lambda a: (a["event_year"], a["security_id"], a["date"], a["event_type"])), per_issue

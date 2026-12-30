"""Контроли и примеры после построения ведомости от пустой книги"""

from collections import Counter, defaultdict


CASES = {("2019", "H"): "81", ("2021", "H"): "95"}


def _quantity_status(estimated, observed):
    if estimated is None:
        return "UNKNOWN"
    return "MATCH" if estimated == observed else "MISMATCH"


def _count_status(known, unknown, observed):
    if not known <= observed <= known + unknown:
        return "MISMATCH"
    return "UNKNOWN" if unknown else "MATCH"


def _first_mismatch(rows, status):
    mismatches = (row for row in rows if row[status] == "MISMATCH")
    return min(mismatches, key=lambda row: (row["date"], row["year"], row["model"], row.get("issue", "")), default={})


def _compare_signal(state, observed, fills, splits):
    labels = {key: state[key] for key in ("year", "model", "date")}
    positions = state["positions"]
    details = []
    for issue in sorted(positions.keys() | observed.keys()):
        qty, truth = positions.get(issue, 0), observed.get(issue, 0)
        details.append(dict(
            **labels, issue=issue, observed=truth, closing=qty, status=_quantity_status(qty, truth),
            prior=state["prior"].get(issue, 0), recorded_fill_qty=fills.get(issue, ""),
            split=splits[issue]["split"] if issue in splits else "UNKNOWN",
            blocker=state["blockers"].get(issue, ""),
        ))
    counts = Counter(row["status"] for row in details)
    if counts["MISMATCH"]:
        status = "MISMATCH"
    elif counts["UNKNOWN"]:
        status = "UNKNOWN"
    else:
        status = "MATCH"
    check = dict(**labels, observed_positions=len(observed), matched=counts["MATCH"],
                 mismatched=counts["MISMATCH"], unknown=counts["UNKNOWN"], status=status)
    return check, details


def _comparison(labels, issue, prior, positions, changes, earlier_signal, stale):
    closing, imputed = positions.get(issue, 0), stale.get(issue, 0)
    return dict(
        **labels, issue=issue, prior=prior.get(issue, 0), closing=closing,
        recorded_fill_qty=changes.get(issue, ""), earlier_signal=earlier_signal, stale_position=imputed,
        difference=None if closing is None else closing - imputed,
    )


def analyze(histories, fills_by_key, actions_by_day, signals, controls):
    daily, lots, checked_signals, signal_lots, traces, blocked = [], [], [], [], [], []
    examples, summaries = {}, []
    incoming_by_day = defaultdict(Counter)
    for book, states in histories.items():
        earlier_signal, stale = None, {}
        blocked_once = set()
        book_counts, book_signals = Counter(), Counter()
        started = False
        trace_issue = CASES.get(book)
        for state in states:
            day, prior, positions = (state[field] for field in ("date", "prior", "positions"))
            key = (*book, day)
            labels = {field: state[field] for field in ("year", "model", "date")}
            changes, splits = fills_by_key.get(key, {}), actions_by_day.get(day, {})
            known = sum(quantity is not None for quantity in positions.values())
            unknown = len(positions) - known
            observed = controls[key]
            count_status = _count_status(known, unknown, observed)
            book_counts[count_status] += 1
            daily.append(dict(
                **labels, prior_known=sum(q is not None for q in prior.values()),
                prior_unknown=sum(q is None for q in prior.values()), closing_known=known, closing_unknown=unknown,
                position_count=None if unknown else known, control_position_count=observed,
                count_status=count_status, recorded_fills=len(changes),
            ))
            for issue in sorted(prior.keys() | positions.keys()):
                lots.append(dict(
                    **labels, issue=issue, prior=prior.get(issue, 0), closing=positions.get(issue, 0),
                    recorded_fill_qty=changes.get(issue, ""), blocker=state["blockers"].get(issue, ""),
                ))
            for issue in state["blockers"].keys() - blocked_once:
                action = splits.get(issue, {})
                blocked.append(dict(
                    **labels, issue=issue, prior=prior.get(issue, 0), recorded_fill_qty=changes.get(issue, ""),
                    split=action.get("split", "UNKNOWN"), unit_status=action.get("unit_status", ""),
                    reason=state["blockers"][issue],
                ))
                blocked_once.add(issue)
            for issue, value in prior.items():
                if issue in splits and splits[issue]["split"] in ("UNKNOWN", ""):
                    flag = "unknown_prior_books" if value is None else "positive_prior_books"
                    incoming_by_day[issue, day][flag] += 1

            if trace_issue is not None and (started or changes.get(trace_issue, 0) > 0):
                started = True
                example = _comparison(labels, trace_issue, prior, positions, changes, earlier_signal, stale)
                traces.append(dict(**example, signal_snapshot=key in signals))
            if key in signals:
                control, rows = _compare_signal(state, signals[key], changes, splits)
                checked_signals.append(control)
                signal_lots.extend(rows)
                book_signals[control["status"]] += 1
                earlier_signal, stale = day, signals[key]
            elif earlier_signal is not None and not unknown:
                for issue in sorted(positions.keys() | stale.keys()):
                    example = _comparison(labels, issue, prior, positions, changes, earlier_signal, stale)
                    for kind, value in (("largest_position", example["closing"]),
                                        ("largest_stale_error", abs(example["difference"]))):
                        if kind not in examples or value > examples[kind]["score"]:
                            examples[kind] = dict(score=value, **example)
        summaries.append(dict(
            year=book[0], model=book[1], days=len(states), count_matches=book_counts["MATCH"],
            count_unknown=book_counts["UNKNOWN"], count_mismatches=book_counts["MISMATCH"],
            signal_matches=book_signals["MATCH"], signal_unknown=book_signals["UNKNOWN"],
            signal_mismatches=book_signals["MISMATCH"], blocked_issues=len(blocked_once),
            final_positions=None if states[-1]["blockers"] else len(states[-1]["positions"]),
            last=states[-1]["date"],
        ))

    action_checks = []
    for day, rows in sorted(actions_by_day.items()):
        for issue, row in sorted(rows.items()):
            if row["split"] in ("UNKNOWN", ""):
                prior_cases = incoming_by_day[issue, day]
                action_checks.append(dict(
                    issue=issue, date=day, split="UNKNOWN", unit_status=row["unit_status"],
                    positive_prior_books=prior_cases["positive_prior_books"],
                    unknown_prior_books=prior_cases["unknown_prior_books"],
                ))
    blocked.sort(key=lambda r: (r["year"], r["model"], r["date"], r["issue"]))
    data = dict(
        books=summaries, book_days=len(daily), reconstructed_lot_days=len(lots),
        recorded_fills=sum(row["recorded_fills"] for row in daily), signal_count=len(checked_signals),
        matched_signals=sum(row["status"] == "MATCH" for row in checked_signals),
        matched_signal_lots=sum(row["status"] == "MATCH" for row in signal_lots),
        matched_daily_counts=sum(row["count_status"] == "MATCH" for row in daily),
        blocked_issues=len(blocked), unknown_unit_rows=len(action_checks),
        first_signal_mismatch=_first_mismatch(signal_lots, "status"),
        first_count_mismatch=_first_mismatch(daily, "count_status"),
        examples=examples,
    )
    return (daily, lots, checked_signals, signal_lots, traces, blocked, action_checks), data

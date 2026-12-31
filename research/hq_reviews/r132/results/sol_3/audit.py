"""Потоковые расчеты для 65 денежных месяцев и сетки из 3 836 срезов"""

from collections import Counter
from fractions import Fraction
from itertools import chain, groupby
import re

from r131.results.sol_3.api import evaluate
from r132.results.sol_3.api import (
    CHANGES, LINKS, RIGHT_STATUS, UNKNOWN, cash_month, cash_weights, removed_quantities, rights_change,
)


ORDER_FIELDS = ("day", "book", "bp", "positive", "missing")
DIAGNOSTICS = (
    "amount_known", "amount_unknown", "session_gap_paths", "unit_unknown_paths",
    "cash_unresolved_paths", "incompatible_entry_paths", "outside_right_edge",
)
SLICE_FIELDS = (
    *ORDER_FIELDS, "end", "prior", "status", "reason", "control", "comparison",
    *RIGHT_STATUS, *DIAGNOSTICS, *CHANGES,
)
CASH_FIELDS = (
    "day", "end", "long_block", "status", "series", "reason", "members", "known",
    *(f"{group}_{kind}" for group in LINKS for kind in ("known", "unknown")),
    "strict_sign", "flat_sign", "exit_loss_sign",
)


def reason(error):
    detail = str(error).rsplit(":", 1)[-1].strip()
    return detail if re.fullmatch(r"[A-Z][A-Z_]{4,60}", detail) else "INVALID_CONTRACT_INPUT"


def _show(value, scale=1, places=2):
    if value is None:
        return None
    sign = "-" if value < 0 else ""
    cap = 10 ** places
    scaled = round(abs(value) * scale * cap)
    return f"{sign}{scaled // cap}.{scaled % cap:0{places}d}"


def _sign(value):
    if value is None:
        return UNKNOWN
    return "POSITIVE" if value > 0 else "NEGATIVE" if value < 0 else "ZERO"


def freeze_cash(feed, root):
    fixed = []
    for i, (day, end, node, signal) in enumerate(zip(
        feed.DAYS, feed.CALENDAR[1:], feed.records(root), feed.signals(root), strict=True,
    )):
        job, _, _ = node
        if (job["day"], job["end"], signal["day"]) != (day, end, day):
            raise ValueError("CASH_SIGNAL_ALIGNMENT")
        if not job["ready"]:
            fixed.append((i, day, end, cash_weights(signal)))
    runs = [list(group) for _, group in groupby(enumerate(fixed), lambda x: x[1][0] - x[0])]
    block = [row for _, row in max(runs, key=len, default=[])]
    if len(fixed) != 65 or len(block) != 63:
        raise ValueError("CASH_WINDOW_SIZE_MISMATCH")
    return fixed, {r[1] for r in block}


def read_cash(feed, root, fixed, block):
    rows, audit, errors = [], [], []
    ends = {r[2]: r for r in fixed}
    observed = {}
    for outcome in feed.outcomes(root, first=fixed[0][2], through=fixed[-1][2]):
        end = outcome["day"]
        if end not in ends:
            continue
        if end in observed:
            raise ValueError("CASH_DUPLICATE_OUTCOME")
        observed[end] = outcome
    for _, day, end, weights in fixed:
        header = dict(day=day, end=end, long_block=day in block)
        try:
            outcome = observed.get(end)
            if outcome is not None and outcome["start"] != day:
                raise ValueError("CASH_OUTCOME_START_MISMATCH")
            r = cash_month(weights, outcome, end)
        except ValueError as exc:
            code = reason(exc)
            errors.append(dict(day=day, stage="CASH_MONTH", reason=code))
            audit.append({**header, **dict.fromkeys(CASH_FIELDS[3:], UNKNOWN), "status": "STOP", "reason": code})
            continue
        audit.append({
            **header, "status": r["status"], "series": r["series"], "reason": "",
            "members": r["n"], "known": r["known"],
            **{f"{group}_{k}": r["bucket"][group][k] for group in LINKS for k in ("known", "unknown")},
            "strict_sign": _sign(r["exact"]), "flat_sign": _sign(r["flat"]),
            "exit_loss_sign": _sign(r["exit_loss"]),
        })
        rows.append((header, r))
    return audit, rows, errors


def _scenario(values):
    n = len(values)
    signs = Counter(_sign(value) for value in values)
    return dict(
        n=n, mean_bp=_show(sum(values, Fraction()) / n, 10_000) if n else None,
        positive=signs["POSITIVE"], zero=signs["ZERO"], negative=signs["NEGATIVE"],
        positive_share_pct=_show(Fraction(signs["POSITIVE"], n), 100) if n else None,
        negative_share_pct=_show(Fraction(signs["NEGATIVE"], n), 100) if n else None,
    )


def cash_summary(table, details):
    report = {}
    for scope in ("all", "long_block"):
        cover = [r for r in table if scope == "all" or r["long_block"]]
        matching = [(h, r) for h, r in details if scope == "all" or h["long_block"]]
        vals = [r for _, r in matching]
        allocated = sum((r["assigned"] for r in vals), Fraction())
        unknown = sum((r["unknown_weight"] for r in vals), Fraction())
        comparable = [r for r in vals if r["flat"] is not None]
        return_set = {k: _scenario([r[k] for r in vals if r[k] is not None])
                      for k in ("flat", "exit_loss", "exact")}
        report[scope] = dict(
            signals=len(cover), first=cover[0]["day"] if cover else None,
            last=cover[-1]["day"] if cover else None, end=cover[-1]["end"] if cover else None,
            statuses=dict(Counter(r["status"] for r in cover)),
            rows=sum(r["n"] for r in vals), known_rows=sum(r["known"] for r in vals),
            coverage_pct=_show((allocated - unknown) / allocated, 100) if allocated else None,
            unknown_mean_capital_pct=_show(unknown / len(vals), 100) if vals else None,
            membership={
                group: dict(
                    known=sum(r["bucket"][group]["known"] for r in vals),
                    unknown=sum(r["bucket"][group]["unknown"] for r in vals),
                    unknown_mean_capital_pct=_show(
                        sum((r["bucket"][group]["unknown_weight"] for r in vals), Fraction()) / len(vals), 100
                    ) if vals else None,
                )
                for group in LINKS
            },
            scenarios=return_set,
            scenario_difference_bp=_show(
                sum((r["exit_loss"] - r["flat"] for r in comparable), Fraction()) / len(comparable), 10_000
            ) if comparable else None,
            scenario_sign_changed=sum(_sign(r["flat"]) != _sign(r["exit_loss"]) for r in comparable),
            positive_to_negative=sum(r["flat"] > 0 > r["exit_loss"] for r in comparable),
        )
    return report


def _base_control(row, job, order, qty, detail):
    if row["end"] != job["end"] or row["prior"] != order["prior"]:
        raise ValueError("R131_CONTROL_DATE_OR_PRIOR")
    targets = sum(x > 0 for x in order["x"])
    positive = sum(q is not None and q > 0 for q in qty.values())
    missing = sum(q is None for q in qty.values())
    for field, value in (("targets", targets), ("positive", positive), ("missing", missing)):
        if row[field] != str(value):
            raise ValueError("R131_CONTROL_SIZE_MISMATCH")
    for k in RIGHT_STATUS:
        expected = UNKNOWN if k == "shared" and job["end"] == "2021-12-31" else str(detail[0][k])
        if row[k] != expected:
            raise ValueError("R131_CONTROL_RIGHTS_MISMATCH")


def _slice_header(job, book, bp, order):
    return {
        **dict.fromkeys(SLICE_FIELDS, UNKNOWN),
        "day": job["day"], "end": job["end"], "book": book, "bp": bp, "reason": "",
        "prior": order["prior"] if order is not None else UNKNOWN,
        "control": UNKNOWN if bp == 0 else "NOT_APPLICABLE",
    }


def slices(feed, job, orders, signal, frame, following, sessions, control):
    if (signal["day"], frame["start"], frame["day"]) != (job["day"], job["day"], job["end"]):
        raise ValueError("SIZE_FRAME_ALIGNMENT")
    for book in feed.BOOKS:
        order = orders[book]
        base_qty = base_rights = None
        for bp in feed.BPS:
            row = _slice_header(job, book, bp, order)
            try:
                qty = feed.size_at(job, signal, order["x"], order["nav"], frame, bp)["quantities"]
                row["positive"] = sum(q is not None and q > 0 for q in qty.values())
                row["missing"] = sum(q is None for q in qty.values())
            except ValueError as exc:
                yield row | dict(status="STOP", reason=f"SIZE/{reason(exc)}")
                continue
            try:
                calc = evaluate(job, signal, qty, frame, following, sessions)
            except ValueError as exc:
                yield row | dict(status="STOP", reason=f"RIGHTS/{reason(exc)}")
                continue
            row.update({name: calc[0][name] for name in RIGHT_STATUS})
            row.update({name: calc[1][name] for name in DIAGNOSTICS})
            if following is None:
                row["shared"] = UNKNOWN
            row["status"] = "OK"
            if bp == 0:
                try:
                    prior = control.get((job["day"], book))
                    if prior is None:
                        raise ValueError("R131_CONTROL_MISSING")
                    _base_control(prior, job, order, qty, calc)
                except ValueError as exc:
                    yield row | dict(status="STOP", control="STOP", reason=f"CONTROL/{reason(exc)}")
                    continue
                base_qty, base_rights = qty, calc
                row["control"] = "MATCH"
            if base_qty is None:
                yield row | dict(comparison="STOP", reason="NO_VERIFIED_ZERO_CONTROL")
                continue
            try:
                gone = removed_quantities(base_qty, qty)
                isolated = (evaluate(job, signal, gone, frame, following, sessions)
                            if any(gone.values()) else None)
                row.update(rights_change(base_qty, qty, base_rights, calc, isolated))
            except ValueError as exc:
                yield row | dict(comparison="STOP", reason=f"COMPARISON/{reason(exc)}")
                continue
            if following is None:
                row["lost_shared"] = UNKNOWN
            row["comparison"] = "OK"
            yield row


def late_rows(feed, root, sessions, control):
    start = feed.DAYS.index(feed.LATE)
    choices = zip(feed.DAYS[start:], feed.records(root, first=feed.LATE),
                  feed.signals(root, first=feed.LATE), strict=True)
    frames = iter(feed.accounts(root, first=feed.CALENDAR[start + 1]))
    current = next(choices, None)
    frame = next(frames, None)
    if current is None or frame is None:
        raise ValueError("MISSING_FIRST_LATE_FRAME")
    for nxt in chain(choices, (None,)):
        following = next(frames, None) if nxt is not None else None
        if nxt is not None and following is None:
            raise ValueError("MISSING_FOLLOWING_FRAME")
        day, (job, orders, _), signal = current
        if day != job["day"] or frame["day"] != feed.CALENDAR[start + 1]:
            raise ValueError("LATE_JOB_ALIGNMENT")
        yield from slices(feed, job, orders, signal, frame, following, sessions, control)
        start += 1
        current, frame = nxt, following
    if next(frames, None) is not None:
        raise ValueError("EXCESS_ACCOUNT_FRAME")


def rights_summary(table, books, bps):
    summary = {}
    for book in books:
        groups = {}
        for prior in ("all", "STRICT", "FLAT"):
            rates = {}
            for bp in bps:
                rows = [r for r in table if r["book"] == book and r["bp"] == bp
                        and (prior == "all" or r["prior"] == prior)]
                compared = [r for r in rows if r["comparison"] == "OK"]
                totals = {k: sum(r[k] for r in rows if isinstance(r[k], int))
                          for k in ("positive", "missing", *RIGHT_STATUS, *DIAGNOSTICS, *CHANGES)}
                rates[str(bp)] = dict(
                    slices=len(rows), evaluated=sum(r["status"] == "OK" for r in rows),
                    compared=len(compared), common_evaluated=sum(isinstance(r["shared"], int) for r in rows),
                    slices_with_loss=sum(r["positive_to_zero"] > 0 for r in compared),
                    slices_with_reduction=sum(r["reduced_positive"] > 0 for r in compared),
                    slices_with_pending_amount_change=sum(r["retained_pending_amount_changed"] > 0 for r in compared),
                    slices_with_retained_disagreement=sum(any(r[k] for k in (
                        "retained_record_disagreement", "retained_status_changed",
                        "retained_amount_knowledge_changed", "retained_count_disagreement",
                    )) for r in compared),
                    **totals,
                )
            groups[prior] = rates
        summary[book] = groups
    return summary

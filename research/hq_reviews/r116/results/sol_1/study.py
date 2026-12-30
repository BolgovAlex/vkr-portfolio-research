"""Сравнение отметок и границы переноса на стыках S04."""

from collections import Counter
from fractions import Fraction


CENT = Fraction(1, 100)
MODES = ("paths", "main_vs_old", "cta_first_vs_old")


def _difference(old, mark):
    if old is None or mark is None:
        return None, None
    change = mark - old
    return change, 10000 * change / old


def _price_status(result):
    old, new = result["old_path"], result["new_path"]
    if old is None:
        return "BOTH_MISSING" if new is None else "ONLY_NEW"
    if new is None:
        return "ONLY_OLD"
    return "EQUAL" if old == new else "DIFFERENT"


def _fallback_reason(has_price, conflict):
    if conflict:
        return "PATH_CONFLICT"
    return "PATH" if has_price else "NO_MARK"


def _seam_row(key, rows, result, reason, aux, path_basis, carried):
    old, new = rows
    main_delta, main_bp = _difference(result["old_path"], result["common"])
    cta_delta, cta_bp = _difference(result["old_path"], result["cta_first"])
    return dict(
        date=key[0], issue=key[1], old_signal=old["signal"], new_signal=new["signal"],
        old_quote=old["quote"], new_quote=new["quote"],
        raw_status=_price_status(result), price_reason=reason, aux_disagrees=aux,
        **result,
        main_vs_old_usd=main_delta, main_vs_old_bp=main_bp,
        cta_first_vs_old_usd=cta_delta, cta_first_vs_old_bp=cta_bp,
        old_unit="OK" if path_basis is None else "UNKNOWN",
        old_unit_break_date=path_basis[0] if path_basis else "",
        carried_unit="OK" if carried is None else "UNKNOWN",
        carried_unit_break_date=carried[0] if carried else "",
        carried_unit_reason=carried[1] if carried else "",
        main_transfer="OK" if result["common"] is not None and carried is None else "UNKNOWN",
        cta_first_transfer="OK" if result["cta_first"] is not None and carried is None else "UNKNOWN",
    )


def _unchanged(row):
    return (row["raw_status"] == "EQUAL" and row["main_vs_old_usd"] == row["cta_first_vs_old_usd"] == 0
            and row["carried_unit"] == "OK" and not row["aux_disagrees"])


def _witness(row, delta, bp, mark):
    return dict(
        date=row["date"], issue=row["issue"], old_signal=row["old_signal"], new_signal=row["new_signal"],
        old=row["old_path"], compared=mark, delta_usd=delta, bp=bp, price_reason=row["price_reason"],
    )


class Differences:
    def __init__(self):
        self.valid = Counter()
        self.hist = {mode: Counter() for mode in MODES}
        self.samples = {mode: {} for mode in MODES}
        self.maxima = {mode: {} for mode in MODES}

    def observe(self, row):
        for mode, delta, bp, mark in (
            ("paths", row["delta"], row["bp"], row["new_path"]),
            ("main_vs_old", row["main_vs_old_usd"], row["main_vs_old_bp"], row["common"]),
            ("cta_first_vs_old", row["cta_first_vs_old_usd"], row["cta_first_vs_old_bp"], row["cta_first"]),
        ):
            if delta is None:
                continue
            self.valid[mode] += 1
            if delta == 0:
                continue
            flags = abs(delta) > CENT, abs(bp) > 1, abs(bp) > 10
            self.hist[mode][flags] += 1
            witness = _witness(row, delta, bp, mark)
            self.samples[mode].setdefault(flags, witness)
            for field in ("delta_usd", "bp"):
                best = self.maxima[mode].get(field)
                if best is None or abs(witness[field]) > abs(best[field]):
                    self.maxima[mode][field] = witness

    def result(self, shared):
        table, stats = [], {}
        for mode in MODES:
            hist = self.hist[mode]
            bins = []
            for flags, n in sorted(hist.items()):
                witness = self.samples[mode][flags]
                row = dict(
                    comparison=mode, gt_cent=flags[0], gt_1bp=flags[1], gt_10bp=flags[2], keys=n,
                    **witness,
                )
                bins.append(row)
                table.append(row)
            stats[mode] = dict(
                comparable=self.valid[mode], unknown=shared - self.valid[mode], changed=sum(hist.values()),
                above_cent=sum(n for (cent, _, _), n in hist.items() if cent),
                above_1bp=sum(n for (_, bp1, _), n in hist.items() if bp1),
                above_10bp=sum(n for (_, _, bp10), n in hist.items() if bp10),
                bins=bins, maxima=self.maxima[mode],
            )
        return table, stats


def _corporate_case(row, events, split, factor):
    from api import positive_price

    splits = [r for r in events if r["kind"] == "splits"]
    dividends = {r["signal"]: r for r in events if r["kind"] == "dividends"}
    old = dividends.get(row["old_signal"])
    new = dividends.get(row["new_signal"])
    old_rate = None
    if not dividends:
        dividend = "NO_RECORDED_DIVIDEND"
    elif old is None or old["entry"] != "0":
        dividend = "OLD_RECORD_UNKNOWN"
    else:
        old_rate = positive_price(old, "fix" if old["fix"] else "cash")
        dividend = "RATE_RECORDED" if old_rate is not None else "RATE_UNKNOWN"
    return dict(
        date=row["date"], issue=row["issue"], old_signal=row["old_signal"], new_signal=row["new_signal"],
        old_path=row["old_path"], new_path=row["new_path"], common=row["common"], cta_first=row["cta_first"],
        price_reason=row["price_reason"], carried_unit=row["carried_unit"],
        split_status=split, split_factor=factor, split_rows=len(splits),
        dividend_status=dividend, dividend_rows=len(dividends), old_dividend_rate=old_rate,
        old_dividend_record=old["status"] if old else "",
        new_dividend_record=new["status"] if new else "",
        new_purchase_dividend_eligible=False if dividends else None,
    )


def _hq_counts(coverage, rules, scope, counts):
    if any(coverage[key] != value for key, value in counts["coverage"].items()):
        raise ValueError("STOP: не сходятся опубликованные численности оценок")
    if dict(rules) != counts["keys_by_rule"]:
        raise ValueError("STOP: не сходятся числа по правилам оценки")
    if any(coverage[key] != scope[key] for key in ("daily", "keys", "events", "paths", "issues", "shared")):
        raise ValueError("STOP: не сходится календарный охват")


def _audit_rows(key, rows, events, patch, coverage, rules):
    from api import seam

    if any(e["signal"] not in {r["signal"] for r in rows} for e in events):
        raise ValueError(f"STOP: событие без исходного пути на {key}")
    coverage["keys"] += 1
    coverage["rows"] += len(rows)
    coverage["events"] += len(events)
    missing_rows = [r for r in rows if not r["old"]]
    has_price = len(missing_rows) != len(rows)
    result = seam(rows, patch) if len(rows) == 2 else None
    conflict = result is not None and _price_status(result) == "DIFFERENT"
    reason = patch["reason"] if patch is not None else _fallback_reason(has_price, conflict)
    rules[reason] += 1
    main = bool(patch["main"]) if patch is not None else has_price and not conflict
    cta = bool(patch["cta_first"]) if patch is not None else main
    coverage["old_missing_rows"] += len(missing_rows)
    coverage["old_missing"] += not has_price
    coverage["old_ambiguous"] += conflict
    coverage["main_missing"] += not main
    coverage["cta_first_missing"] += not cta
    coverage["new_marks"] += main and not has_price
    coverage["resolved_overlap"] += main and conflict
    if main:
        for row in missing_rows:
            coverage["new_" + row["quote"]] += 1
    else:
        coverage["previously_priced_rows_now_pending"] += len(rows) - len(missing_rows)
    aux = patch is not None and patch["aux_disagrees"] == "1"
    coverage["competing_supplement"] += aux
    return result, reason, aux


def _mark_counts(row, modes, failures):
    for mode, mark, transfer in (
        ("main", row["common"], row["main_transfer"]),
        ("cta_first", row["cta_first"], row["cta_first_transfer"]),
    ):
        data = modes[mode]
        data["with_mark" if mark is not None else "missing_mark"] += 1
        data["transfer_ok" if transfer == "OK" else "transfer_unknown"] += 1
        if mark is None:
            failures[mode][row["price_reason"]] += 1
            if row["delta"] is not None:
                data["lost_comparable"] += 1
        else:
            data["resolved_different"] += row["raw_status"] == "DIFFERENT"
            data["recovered_both_missing"] += row["raw_status"] == "BOTH_MISSING"
            data["with_mark_unknown_unit"] += row["carried_unit"] == "UNKNOWN"


def analyze(batches, overlay, events, scope, counts):
    from basis import Basis, split_evidence

    patches, pending_events = dict(overlay), dict(events)
    basis, differences = Basis(), Differences()
    coverage, rules = Counter(overlay_keys=len(patches)), Counter()
    mode_counts = {"main": Counter(), "cta_first": Counter()}
    failures = {"main": Counter(), "cta_first": Counter()}
    orig, units, corporations = Counter(), Counter(), Counter()
    seams, event_cases, examples = [], [], {}
    date, session, issues = None, -1, set()
    for key, rows in batches:
        if key[0] != date:
            date, session = key[0], session + 1
        issues.add(key[1])
        patch, todays_events = patches.pop(key, None), pending_events.pop(key, ())
        split, factor = split_evidence(todays_events)
        path_basis, carried = basis.advance(key[1], session, rows, todays_events, split)
        result, reason, aux = _audit_rows(key, rows, todays_events, patch, coverage, rules)
        if result is None:
            continue
        coverage["shared"] += 1
        row = _seam_row(key, rows, result, reason, aux, path_basis, carried)
        orig[row["raw_status"]] += 1
        units["old_path_unknown"] += path_basis is not None
        units["carry_unknown"] += carried is not None
        differences.observe(row)
        _mark_counts(row, mode_counts, failures)
        if not _unchanged(row):
            seams.append(row)
        if carried is not None and row["common"] is not None:
            examples.setdefault("price_known_unit_unknown", row)
        if todays_events:
            case = _corporate_case(row, todays_events, split, factor)
            event_cases.append(case)
            corporations["split_" + case["split_status"]] += bool(case["split_rows"])
            corporations["dividend_" + case["dividend_status"]] += bool(case["dividend_rows"])
            if split == "DOCUMENTED":
                examples.setdefault("documented_split", case)
            if case["dividend_status"] == "RATE_RECORDED":
                examples.setdefault("recorded_dividend", case)

    if patches or pending_events:
        raise ValueError("STOP: часть поправок или событий не имеет исходной строки")
    coverage.update(daily=coverage["rows"], paths=len(basis.last), issues=len(issues))
    _hq_counts(coverage, rules, scope, counts)

    thresholds, comparisons = differences.result(coverage["shared"])
    original_comparable = comparisons["paths"]["comparable"]
    modes = {}
    for mode, summary in mode_counts.items():
        modes[mode] = dict(
            summary, missing_reasons=dict(failures[mode]),
            share_original_comparisons_lost=(
                Fraction(summary["lost_comparable"], original_comparable) if original_comparable else None
            ),
            share_differences_resolved=(
                Fraction(summary["resolved_different"], orig["DIFFERENT"]) if orig["DIFFERENT"] else None
            ),
        )
    receipt = dict(
        panel=dict(coverage), original=dict(orig), price_modes=modes, units=dict(units),
        comparisons=comparisons, corporate_cases={k: v for k, v in corporations.items() if v},
        first_signal=min(signal for _, signal in basis.last), last_session=date,
        published_seams=len(seams), event_cases=len(event_cases), examples=examples,
    )
    return (seams, thresholds, event_cases), receipt

"""Контрфактическая сверка источников на готовой панели S04."""

import csv
from collections import Counter
from decimal import Decimal, localcontext
from fractions import Fraction

from api import SOURCES, UNKNOWN, explain, providers, shared_rules

MODES = ("main", "cta_first")
SCENARIOS = {f"NO_{name.upper()}": (name,) for name in SOURCES} | {"NO_ALL": SOURCES}
CONFLICTS = {"CTA_VS_PATH", "PATH_CONFLICT", "CTA_CONFLICT", "AUX_CONFLICT"}
PRICE_EFFECTS = ("APPEARED", "DISAPPEARED", "INCREASED", "DECREASED")
CENT = Fraction(1, 100)


def _show(value):
    return value or UNKNOWN


def _formatted(value, places):
    with localcontext() as context:
        context.prec = 40
        decimal = Decimal(value.numerator) / Decimal(value.denominator)
        return format(decimal, f".{places}f")


def _delta(new_price, old_price):
    old = Fraction(old_price)
    difference = Fraction(new_price) - old
    return difference, 10_000 * difference / old


def _move(full, reduced):
    if full == reduced:
        delta = "0" if full else UNKNOWN
        return "UNCHANGED", delta, delta
    if not full:
        return "APPEARED", UNKNOWN, UNKNOWN
    if not reduced:
        return "DISAPPEARED", UNKNOWN, UNKNOWN
    usd, bps = _delta(reduced, full)
    direction = "INCREASED" if usd > 0 else "DECREASED" if usd < 0 else "UNCHANGED"
    return direction, str(usd), str(bps)


def _read_overlay(folder, key):
    overlay = {}
    with (folder / "overlay.csv").open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream, strict=True):
            address = key(row)
            if address in overlay:
                raise ValueError(f"STOP повтор overlay {address}")
            overlay[address] = row
    return overlay


def _check_overlay(address, rows, decision, overlay):
    entry = overlay.pop(address, None)
    if entry is None:
        expected = {"reason": "PATH", "aux_disagrees": "0"}
        if any(decision[mode] != row["old"] for row in rows for mode in MODES):
            raise ValueError(f"STOP нет строки overlay для изменения {address}")
    else:
        expected = {name: entry[name] for name in (*MODES, "reason", "aux_disagrees")}
    if any(str(decision[name]) != value for name, value in expected.items()):
        raise ValueError(f"STOP расхождение с overlay {address}")


def _source_fields(source):
    return {name: _show(source.get(name)) for name in SOURCES} | {
        "extra_origins": _show(source.get("origins"))
    }


def _restored_rows(rows, source, full, explanation):
    for row in rows:
        if row["old"]:
            continue
        yield {
            "issue": row["issue"],
            "date": row["date"],
            "signal": row["signal"],
            "old_quote": row["quote"],
            "basis_failure_on_row": row["basis_failure"],
            "main": _show(full["main"]),
            "cta_first": _show(full["cta_first"]),
            "main_provider": explanation["provider"],
            "cta_first_provider": explanation["cta_first_provider"],
            "reason": explanation["reason"],
            **_source_fields(source),
            "old_position_basis": explanation["old_basis_by_signal"][row["signal"]],
            "old_position_value": UNKNOWN,
            "execution_allowed": "false",
        }


def _cta_differences(rows, source, old, decision, rules):
    candidates = rules.numbers(source.get("cta"))
    if len(candidates) != 1 or not old:
        return
    cta = next(iter(candidates))
    if old == {cta}:
        return
    for row in rows:
        previous = row["old"]
        if not previous:
            continue
        usd, bps = _delta(cta, previous)
        yield {
            "issue": row["issue"],
            "date": row["date"],
            "signal": row["signal"],
            "old_usd": previous,
            "cta_usd": cta,
            "cta_minus_old_usd": _formatted(usd, 6),
            "cta_minus_old_usd_exact": str(usd),
            "cta_minus_old_bp": _formatted(bps, 6),
            "cta_minus_old_bp_exact": str(bps),
            "abs_above_one_cent": int(abs(usd) > CENT),
            "abs_equal_one_cent": int(abs(usd) == CENT),
            "reason": decision["reason"],
            "execution_allowed": "false",
        }


def _conflict_change(full, reduced):
    if full == reduced:
        return "UNCHANGED"
    if full in CONFLICTS:
        return "CHANGED_KIND" if reduced in CONFLICTS else "CLEARED"
    return "CREATED" if reduced in CONFLICTS else "UNCHANGED"


def _source_effect(address, name, source, full, reduced, remaining):
    day, issue = address
    main_provider, cta_provider = providers(full, source)
    main_after, cta_after = providers(reduced, remaining)
    effect = {
        "scenario": name,
        "issue": issue,
        "date": day,
        **_source_fields(source),
        "reason_full": full["reason"],
        "reason_without": reduced["reason"],
        "conflict_change": _conflict_change(full["reason"], reduced["reason"]),
        "aux_disagrees_full": full["aux_disagrees"],
        "aux_disagrees_without": reduced["aux_disagrees"],
        "main_provider_full": main_provider,
        "main_provider_without": main_after,
        "cta_first_provider_full": cta_provider,
        "cta_first_provider_without": cta_after,
    }
    for mode in MODES:
        direction, usd, bps = _move(full[mode], reduced[mode])
        effect.update({
            f"{mode}_full": _show(full[mode]),
            f"{mode}_without": _show(reduced[mode]),
            f"{mode}_effect": direction,
            f"{mode}_delta_usd_exact": usd,
            f"{mode}_delta_bp_exact": bps,
        })
    return effect


def _ablation(address, rows, source, full, tested, quiet_providers, rules):
    for name, excluded in SCENARIOS.items():
        if not any(source.get(field) for field in excluded):
            continue
        tested[name] += 1
        remaining = {field: value for field, value in source.items() if field not in excluded}
        reduced = rules.decide(rows, remaining)
        if full == reduced:
            before, after = providers(full, source), providers(reduced, remaining)
            for mode, first, second in zip(MODES, before, after, strict=True):
                quiet_providers[name, mode] += first != second
            continue
        yield _source_effect(address, name, source, full, reduced, remaining)


def analyze(folder):
    """Применить опубликованное правило и снять по одному классу наблюдений."""
    rules = shared_rules()
    overlay = _read_overlay(folder, rules.key)
    coverage = Counter(overlay_keys=len(overlay))
    reason_counts = Counter()
    tested = Counter()
    quiet_providers = Counter()
    repairs = []
    comparisons = []
    effects = []

    for rows, source, full in rules.sessions(folder):
        address = rules.key(rows[0])
        _check_overlay(address, rows, full, overlay)
        old = {row["old"] for row in rows if row["old"]}
        missing_rows = sum(not row["old"] for row in rows)
        reason = full["reason"]
        reason_counts[reason] += 1
        coverage["keys"] += 1
        coverage["rows"] += len(rows)
        coverage["old_missing"] += not old
        coverage["old_ambiguous"] += len(old) > 1
        coverage["old_missing_rows"] += missing_rows
        coverage["main_missing"] += not full["main"]
        coverage["cta_first_missing"] += not full["cta_first"]
        coverage["new_marks"] += bool(full["main"]) and not old
        coverage["resolved_overlap"] += len(old) > 1 and bool(full["main"])
        coverage["competing_supplement"] += full["aux_disagrees"]
        if not full["main"]:
            coverage["previously_priced_rows_now_pending"] += sum(bool(row["old"]) for row in rows)

        if missing_rows and (full["main"] or full["cta_first"]):
            explanation = explain(rows, source)
            coverage.update(f"new_{row['quote']}" for row in rows if full["main"] and not row["old"])
            repairs.extend(_restored_rows(rows, source, full, explanation))
        if source:
            if source.get("cta"):
                comparisons.extend(_cta_differences(rows, source, old, full, rules))
            effects.extend(_ablation(address, rows, source, full, tested, quiet_providers, rules))

    if overlay:
        raise ValueError("STOP лишние ключи overlay")
    return {
        "coverage": dict(coverage),
        "keys_by_rule": dict(reason_counts),
        "restored_rows": repairs,
        "cta_differences": comparisons,
        "source_effects": effects,
        "source_tested": tested,
        "quiet_providers": quiet_providers,
    }


def _mode_effects(rows, mode, keys, missing, quiet_provider_changes):
    by_effect = Counter(row[f"{mode}_effect"] for row in rows)
    out = {kind: by_effect[kind] for kind in PRICE_EFFECTS}
    out["UNCHANGED"] = keys - sum(out.values())
    dependent = [row for row in rows if row[f"{mode}_effect"] in ("DISAPPEARED", "INCREASED", "DECREASED")]
    lost = {row["date"] for row in rows if row[f"{mode}_effect"] == "DISAPPEARED"}
    return {
        "price_effects": out,
        "keys_requiring_class_for_full_price": len(dependent),
        "calendar_dates_requiring_class_for_full_price": len({row["date"] for row in dependent}),
        "calendar_dates_with_price_disappearing": len(lost),
        "missing_after_removal": missing + out["DISAPPEARED"] - out["APPEARED"],
        "same_price_reason_and_warning_provider_changed": quiet_provider_changes,
    }


def ablation_summary(result):
    coverage = result["coverage"]
    out = {}
    for name in SCENARIOS:
        rows = [row for row in result["source_effects"] if row["scenario"] == name]
        conflict = Counter(row["conflict_change"] for row in rows)
        out[name] = {
            "keys_with_removed_source": result["source_tested"][name],
            "keys_with_reported_changes": len(rows),
            "reason_changed": sum(row["reason_full"] != row["reason_without"] for row in rows),
            "warning_changed": sum(row["aux_disagrees_full"] != row["aux_disagrees_without"] for row in rows),
            "conflicts_created": conflict["CREATED"],
            "conflicts_cleared": conflict["CLEARED"],
            "conflicts_changed_kind": conflict["CHANGED_KIND"],
            **{
                mode: _mode_effects(
                    rows, mode, coverage["keys"], coverage[f"{mode}_missing"],
                    result["quiet_providers"][name, mode],
                )
                for mode in MODES
            },
        }
    return out

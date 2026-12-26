"""Доказуемость норм и границы денежной оценки на закрытии 28.02"""

from fractions import Fraction

from .inputs import LAST, MODELS, MODES, SCOPE
from .linear import adverse_example, concentration_claims, need_for, valuation_range
from .search import minimum


DELETION_FIELDS = (
    "scope", "date", "mode", "model", "removed_key", "removed_symbol", "necessity",
    "broken_claim", "saved_status", "witness_margin_micro", "witness_status", "adverse_domain", "quote_overrides",
)


def worst_margin(claim, need, fixed):
    remaining = need.worst(set(fixed))
    return "-INF" if remaining is None else Fraction(remaining + claim.threshold, claim.denominator)


def claim_record(claim, keys):
    key = keys[claim.price_key] if claim.price_key else None
    return dict(
        scope=SCOPE, date=LAST, model=claim.model, rule=claim.rule, claim=claim.label,
        security_id=key.sid if key else None, symbol=key.symbol if key else None,
        saved_status=claim.saved_status, saved_margin_micro=Fraction(claim.saved, claim.denominator),
    )


def mode_blockers(mode, keys):
    return tuple(name for name, key in keys.items() if mode == "BAND20" and key.price
                 and not key.low <= key.actual <= key.high)


def first_failing(claims, needs, fixed):
    return next((claim for claim, need in zip(claims, needs, strict=True)
                 if (gap := need.worst(fixed)) is None or gap < 0), None)


def deletion_witnesses(mode, model, selected, candidates, claims, needs, keys):
    result = []
    all_prices = set(candidates)
    for removed in selected:
        remaining = all_prices - {removed}
        failed = first_failing(claims, needs, remaining)
        necessity = "GLOBALLY_FORCED"
        if failed is None:
            necessity = "SELECTED_PACKAGE"
            remaining = set(selected) - {removed}
            failed = first_failing(claims, needs, remaining)
        assert failed is not None
        margin, changes, unbounded = adverse_example(failed, keys, mode, all_prices - remaining)
        result.append(dict(
            scope=SCOPE, date=LAST, mode=mode, model=model, removed_key=removed, removed_symbol=keys[removed].symbol,
            necessity=necessity, broken_claim=failed.label, saved_status=failed.saved_status, witness_margin_micro=margin,
            witness_status="PASS" if margin >= 0 else "VIOLATION",
            adverse_domain="UNBOUNDED_OPEN" if unbounded else "FINITE",
            quote_overrides=" ".join(f"{name}={value}" for name, value in changes.items()),
        ))
    return result


def price_study(keys, models, groups, prices):
    margins, packages, witnesses, proof = [], [], [], []
    selections = {}
    for mode in MODES:
        incompatible = mode_blockers(mode, keys)
        needs = {}
        for claim in groups["ALL"]:
            minimum_prices, fixed_prices, bound = None, None, None
            if not incompatible:
                need = need_for(claim, keys, mode, prices)
                needs[claim.label] = need
                chosen = minimum((need,))
                minimum_prices, fixed_prices = len(chosen.fixed), " ".join(chosen.fixed)
                bound = worst_margin(claim, need, chosen.fixed)
            margins.append(dict(
                **claim_record(claim, keys), mode=mode, status="INCOMPATIBLE" if incompatible else "PROVED",
                min_prices=minimum_prices, fixed_keys=fixed_prices, worst_oriented_margin_micro=bound,
                incompatible_keys=" ".join(incompatible),
            ))
        for model in models:
            row_key = dict(scope=SCOPE, date=LAST, mode=mode, model=model)
            if incompatible:
                packages.append(dict(
                    **row_key, status="INCOMPATIBLE", min_prices=None, analytic_lower=None, proven_lower=None,
                    forced_keys=None, fixed_keys=None, indispensable_in_selected=None, deletion_summary=None,
                    incompatible_keys=" ".join(incompatible),
                ))
                continue
            claims = groups[model]
            requirements = [needs[claim.label] for claim in claims]
            optimum = minimum(requirements)
            size = len(optimum.fixed)
            selections[mode, model] = optimum.fixed
            removed = deletion_witnesses(mode, model, optimum.fixed, prices, claims, requirements, keys)
            witnesses.extend(removed)
            packages.append(dict(
                **row_key, status="PROVED", min_prices=size, analytic_lower=optimum.analytic_lower, proven_lower=size,
                forced_keys=" ".join(optimum.forced), fixed_keys=" ".join(optimum.fixed),
                indispensable_in_selected=" ".join(item["removed_key"] for item in removed),
                deletion_summary=" ".join(f"{item['removed_key']}|{item['broken_claim']}|{item['witness_margin_micro']}"
                                          for item in removed), incompatible_keys="",
            ))
            for attempt in optimum.attempts:
                proof.append(dict(
                    **row_key, analytic_lower=optimum.analytic_lower, lower_claims=" ".join(optimum.lower_claims),
                    tested_size=attempt.size, visited_nodes=attempt.visited, pruned_nodes=attempt.pruned,
                    result="FOUND" if attempt.found else "EXHAUSTED",
                ))
            if not optimum.attempts:
                proof.append(dict(
                    **row_key, analytic_lower=optimum.analytic_lower, lower_claims="",
                    tested_size=size, visited_nodes=0, pruned_nodes=0, result="FORCED_ONLY",
                ))
    return {
        "margins.csv": margins, "packages.csv": packages, "deletions.csv": witnesses, "search_proof.csv": proof,
    }, selections


def rights_study(keys, models, groups, rights):
    rows = []
    needs = {}
    for claim in groups["ALL"]:
        need = need_for(claim, keys, "OPEN", rights)
        needs[claim.label] = need
        chosen = minimum((need,))
        rows.append(dict(
            **claim_record(claim, keys), status_with_all_rights_unknown="LOST" if chosen.fixed else "PROVED",
            worst_oriented_unknown_micro=worst_margin(claim, need, ()),
            min_rights=len(chosen.fixed), fixed_keys=" ".join(chosen.fixed),
            worst_oriented_with_minimum_micro=worst_margin(claim, need, chosen.fixed),
        ))
    packages = []
    for model in models:
        relevant = [needs[claim.label] for claim in groups[model]]
        chosen = minimum(relevant)
        lost = [need.label for need in relevant if (worst := need.worst(set())) is None or worst < 0]
        packages.append(dict(
            scope=SCOPE, date=LAST, model=model, claims=len(relevant), preserved_without_rights=len(relevant) - len(lost),
            lost_claims=" ".join(lost), min_rights=len(chosen.fixed), fixed_keys=" ".join(chosen.fixed),
            analytic_lower=chosen.analytic_lower,
        ))
    return {"rights.csv": rows, "rights_packages.csv": packages}


def money_study(keys, forms, prices, rights, selections):
    rows = []
    for model in MODELS:
        form = forms[model, "FULL"]
        exact_prices = [name for name in prices if form.coefficients[name]]
        exact_rights = [name for name in rights if form.coefficients[name] and keys[name].high > keys[name].low]
        scenarios = [("OPEN", "ALL_PRICES_RIGHTS_UNKNOWN", prices)]
        for mode in MODES:
            for group, basis in ((model, "OWN_NORM_MINIMUM"), ("ALL", "JOINT_NORM_MINIMUM")):
                if (mode, group) in selections:
                    fixed = tuple(sorted((*selections[mode, group], *rights)))
                    scenarios.append((mode, basis, fixed))
        for mode, basis, fixed in scenarios:
            low, high = valuation_range(form, keys, mode, set(fixed))
            rows.append(dict(
                scope=SCOPE, date=LAST, model=model, mode=mode, basis=basis, saved_nav_micro=form.known,
                outside_equity_micro=form.constant, low_micro=low, high_micro=high if high is not None else "INF",
                width_micro=high - low if high is not None else "INF",
                exact_nav_price_keys=" ".join(exact_prices), exact_nav_right_keys=" ".join(exact_rights),
                num_exact_nav_price_keys=len(exact_prices), num_exact_nav_right_keys=len(exact_rights),
            ))
    return rows


def calculate(keys, forms):
    prices = tuple(name for name, key in keys.items() if key.price)
    rights = tuple(name for name, key in keys.items() if not key.price)
    groups = concentration_claims(keys, forms)
    groups["ALL"] = [claim for model in MODELS for claim in groups[model]]
    models = (*MODELS, "ALL")
    tables, selections = price_study(keys, models, groups, prices)
    tables.update(rights_study(keys, models, groups, rights))
    tables["valuation.csv"] = money_study(keys, forms, prices, rights, selections)
    return tables

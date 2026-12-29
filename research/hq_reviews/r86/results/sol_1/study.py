"""Парные ошибки масок и границы по полному составу даты"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from fractions import Fraction

from imputation import AccountBound, ISSUE_CAP, METHODS, account_error_bound, signed_error_bp
from inputs import KEY_NAMES, YEARS, Sample, Session, require


SAMPLES = ("ALL", "EVENT", "NO_EVENT")
BOTH_YEARS = "BOTH"
PAIR_REFERENCES = ("PREV", "MEAN5")
COMPARISONS = (("AVAILABLE", ()), ("ALL3", METHODS),
               *(("MED5_" + reference, ("MED5", reference)) for reference in PAIR_REFERENCES))
METRIC_NAMES = ("mae_bp", "p50_bp", "p95_bp", "max_bp", "above100", "above100_share", "mean_signed_bp")


@dataclass(frozen=True)
class Mask:
    row: Sample
    errors: dict[str, Fraction | None]


@dataclass(frozen=True)
class DateBound:
    session: Session
    method: str
    witness: AccountBound


def mask_errors(samples: Sequence[Sample]) -> list[Mask]:
    masks = []
    for sample in samples:
        truth = sample.truth_cents
        if truth is not None:
            errors = {method: signed_error_bp(estimate, truth) if estimate is not None else None
                      for method, estimate in sample.prior.prices().items()}
            masks.append(Mask(sample, errors))
    return masks


def subset(masks: Sequence[Mask], year: str, sample: str) -> list[Mask]:
    return [mask for mask in masks if (year == BOTH_YEARS or mask.row.key[0] == year)
            and (sample == "ALL" or bool(mask.row.event_rows) == (sample == "EVENT"))]


def common_masks(masks: Sequence[Mask], methods: Sequence[str]) -> list[Mask]:
    return [mask for mask in masks if all(mask.errors[method] is not None for method in methods)]


def distribution(errors: Sequence[Fraction]) -> dict[str, Fraction | int | None]:
    n = len(errors)
    if not n:
        return dict.fromkeys(METRIC_NAMES)
    absolute = sorted(map(abs, errors))
    above = sum(value > 100 for value in absolute)
    return dict(mae_bp=sum(absolute, start=Fraction(0)) / n, p50_bp=absolute[(50 * n + 99) // 100 - 1],
                p95_bp=absolute[(95 * n + 99) // 100 - 1], max_bp=absolute[-1], above100=above,
                above100_share=Fraction(above, n), mean_signed_bp=sum(errors, start=Fraction(0)) / n)


def metrics(masks: Sequence[Mask]) -> tuple[list[dict], list[dict]]:
    errors, deltas = [], []
    for year in (*YEARS, BOTH_YEARS):
        for sample in SAMPLES:
            group = subset(masks, year, sample)
            available = {method: common_masks(group, (method,)) for method in METHODS}
            for comparison, compared in COMPARISONS:
                common = common_masks(group, compared) if compared else []
                for method in compared or METHODS:
                    targets = common if compared else available[method]
                    values = [value for mask in targets if (value := mask.errors[method]) is not None]
                    require(len(values) == len(targets), (year, sample, method), "отсутствует ошибка общего ключа")
                    errors.append(dict(year=year, sample=sample, comparison=comparison, method=method,
                                       known=len(group), available=len(available[method]), common=len(targets),
                                       coverage=Fraction(len(available[method]), len(group)) if group else None,
                                       status="OK" if values else "UNKNOWN", **distribution(values)))
            for reference in PAIR_REFERENCES:
                common = common_masks(group, ("MED5", reference))
                differences = [abs(med) - abs(base) for mask in common
                               if (med := mask.errors["MED5"]) is not None
                               and (base := mask.errors[reference]) is not None]
                mean_delta = sum(differences, start=Fraction(0)) / len(common) if common else None
                deltas.append(dict(year=year, sample=sample, method="MED5", reference=reference, known=len(group),
                                   available_med5=len(available["MED5"]), available_reference=len(available[reference]),
                                   common=len(common), mean_delta_abs_bp=mean_delta,
                                   mean_delta_abs_account_bp=mean_delta * ISSUE_CAP if mean_delta is not None else None,
                                   wins=sum(value < 0 for value in differences), ties=sum(value == 0 for value in differences),
                                   losses=sum(value > 0 for value in differences), status="OK" if common else "UNKNOWN"))
    errors.sort(key=lambda row: (row["year"], row["sample"], row["comparison"], row["method"]))
    deltas.sort(key=lambda row: (row["year"], row["sample"], row["method"], row["reference"]))
    return errors, deltas


def price_columns(sample: Sample) -> dict[str, int | Fraction | None]:
    return {f"{method.lower()}_cents": estimate for method, estimate in sample.prior.prices().items()}


def estimates_rows(samples: Sequence[Sample]) -> list[dict]:
    return [dict(zip(KEY_NAMES, row.key, strict=True), method="MED5", estimate_cents=row.prior.median,
                 reason=row.prior.reason) for row in samples]


def gap_rows(samples: Sequence[Sample]) -> list[dict]:
    return [dict(zip(KEY_NAMES, row.key, strict=True), focus=row.focus, source_status=row.status,
                 source_reason=row.source_reason, **price_columns(row), med5_reason=row.prior.reason,
                 reference_status="UNKNOWN") for row in samples if row.truth_cents is None]


def mask_rows(masks: Sequence[Mask]) -> list[dict]:
    result = []
    for mask in masks:
        row = dict(zip(KEY_NAMES, mask.row.key, strict=True), event=int(mask.row.event_rows > 0),
                   true_cents=mask.row.truth_cents, **price_columns(mask.row), med5_reason=mask.row.prior.reason)
        for method, error in mask.errors.items():
            row[f"{method.lower()}_signed_bp"] = error
            row[f"{method.lower()}_abs_bp"] = abs(error) if error is not None else None
        for reference in PAIR_REFERENCES:
            median, base = mask.errors["MED5"], mask.errors[reference]
            delta = abs(median) - abs(base) if median is not None and base is not None else None
            row[f"med5_minus_{reference.lower()}_abs_bp"] = delta
            row[f"med5_minus_{reference.lower()}_abs_account_bp"] = delta * ISSUE_CAP if delta is not None else None
        result.append(row)
    return result


def date_bounds(samples: Sequence[Sample]) -> tuple[list[dict], list[DateBound]]:
    active = defaultdict(list)
    for row in samples:
        if row.ordinal is not None:
            active[row.key[:3]].append(row)
    coverage, results = [], []
    for session, rows in sorted(active.items()):
        require(len(rows) == 16 and len({row.key[3] for row in rows}) == 16, session,
                "ожидаются 16 разных активных выпусков")
        truth = sum(row.truth_cents is not None for row in rows)
        prices = {row.key[3]: row.prior.prices() for row in rows}
        available = {method: sum(value[method] is not None for value in prices.values()) for method in METHODS}
        comparable = sum(row.truth_cents is not None and all(value is not None for value in prices[row.key[3]].values())
                         for row in rows)
        reason = "OK"
        history_missing = min(available.values()) < 16
        if truth < 16:
            reason = "TRUTH_AND_HISTORY_MISSING" if history_missing else "TRUTH_MISSING"
        elif history_missing:
            reason = "HISTORY_MISSING"
        coverage.append(dict(zip(KEY_NAMES[:3], session, strict=True), active=len(rows), known_truth=truth,
                             prev_available=available["PREV"], mean5_available=available["MEAN5"],
                             med5_available=available["MED5"], common=comparable,
                             insufficient_history=sum(row.prior.reason == "INSUFFICIENT_HISTORY" for row in rows),
                             missing_history=sum(row.prior.reason == "MISSING_HISTORY" for row in rows),
                             status="OK" if reason == "OK" else "UNKNOWN", reason=reason))
        if reason == "OK":
            for method in METHODS:
                errors = {}
                for row in rows:
                    sid, underlying = row.key[3], row.truth_cents
                    estimated = prices[sid][method]
                    if underlying is None or estimated is None:
                        raise AssertionError("полный состав содержит пустую цену")
                    errors[sid] = signed_error_bp(estimated, underlying)
                results.append(DateBound(session, method, account_error_bound(errors)))
    return coverage, results

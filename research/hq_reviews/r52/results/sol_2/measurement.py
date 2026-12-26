from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations


SCOPE = "PREFIX_R25_R33"
BOOKS = ("H", "B", "M")
STATES = ("OLD", "EXIT", "FULL")
MODES = ("OPEN", "BAND20")
MICRO = 1_000_000
THRESHOLDS = tuple(value * MICRO for value in (10_000, 1_000, 100, 1, 0))


class DataError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DataError(message)


@dataclass(frozen=True)
class Record:
    value: int
    low: int
    high: int
    price: bool
    symbol: str


@dataclass(frozen=True)
class Form:
    constant: int
    terms: dict[str, int]
    known: int


@dataclass(frozen=True)
class Interval:
    minimum: int | None
    maximum: int | None

    @property
    def width(self):
        if self.minimum is None or self.maximum is None:
            return None
        return self.maximum - self.minimum


def free_edges(record, mode):
    if record.price and mode == "OPEN":
        return 0, None
    return record.low, record.high


def interval(form, records, mode, fixed):
    minimum = maximum = form.constant
    for key, coefficient in form.terms.items():
        if coefficient == 0:
            continue
        record = records[key]
        low, high = (record.value, record.value) if key in fixed else free_edges(record, mode)
        if coefficient < 0:
            low, high = high, low
        minimum = None if minimum is None or low is None else minimum + coefficient * low
        maximum = None if maximum is None or high is None else maximum + coefficient * high
    return Interval(minimum, maximum)


def common_difference(full, old):
    return Form(full.constant - old.constant,
                {key: value - old.terms[key] for key, value in full.terms.items()},
                full.known - old.known)


def separate_difference(full, old):
    minimum = (None if full.minimum is None or old.maximum is None
               else full.minimum - old.maximum)
    maximum = (None if full.maximum is None or old.minimum is None
               else full.maximum - old.minimum)
    return Interval(minimum, maximum)


def contraction(shared, separate):
    if separate.width is None:
        return ("+INF" if shared.width is not None else "", "")
    require(shared.width is not None and shared.width <= separate.width,
            "Общий диапазон вышел за пределы раздельного")
    saved = separate.width - shared.width
    relative = Fraction(saved, separate.width) if separate.width else None
    return saved, (f"{relative.numerator}/{relative.denominator}" if relative is not None else "")


def weight(form, records, mode):
    widths = {}
    for key, coefficient in form.terms.items():
        low, high = free_edges(records[key], mode)
        if high is None:
            widths[key] = None if coefficient else 0
        else:
            widths[key] = abs(coefficient) * (high - low)
    return widths


def nested_order(weights):
    mandatory = sorted(key for key, value in weights.items() if value is None)
    finite = sorted((key for key, value in weights.items() if value is not None),
                    key=lambda key: (-weights[key], key))
    return mandatory + finite


def width_symbol(width):
    return "+INF" if width is None else width


def key_list(keys):
    return " ".join(sorted(keys))


def interval_fields(value, prefix=""):
    if value is None:
        return {f"{prefix}{end}_micro": "" for end in ("min", "max", "width")}
    return {
        f"{prefix}min_micro": "-INF" if value.minimum is None else value.minimum,
        f"{prefix}max_micro": "+INF" if value.maximum is None else value.maximum,
        f"{prefix}width_micro": width_symbol(value.width),
    }


def least_lex_threshold(weights, count, threshold):
    mandatory = sorted(key for key, value in weights.items() if value is None)
    finite = sorted((key, value) for key, value in weights.items() if value is not None and value > 0)
    missing = sum(value for _, value in finite) - threshold
    picks = count - len(mandatory)
    selected = list(mandatory)
    for i, (key, value) in enumerate(finite):
        if picks == 0:
            break
        suffix = sorted((other for _, other in finite[i + 1:]), reverse=True)
        if len(suffix) >= picks - 1 and value + sum(suffix[:picks - 1]) >= missing:
            selected.append(key)
            picks -= 1
            missing -= value
    require(picks == 0 and missing <= 0, "Не найдена лексикографическая реализация порога")
    return tuple(sorted(selected))


@dataclass(frozen=True)
class Witness:
    width: int | None
    keys: tuple[str, ...]


def joint_search(weights_by_book, thresholds=THRESHOLDS):
    keys = sorted(weights_by_book[0])
    mandatory = tuple(key for key in keys if any(w[key] is None for w in weights_by_book))
    finite = tuple(key for key in keys if key not in mandatory and any(w[key] for w in weights_by_book))
    columns = {key: tuple(w[key] for w in weights_by_book) for key in finite}
    totals = [sum(w[key] for key in finite) for w in weights_by_book]
    frontier = {k: (Witness(None, mandatory[:k]), 0) for k in range(len(mandatory))}
    answers = {}
    for k in range(len(finite) + 1):
        smallest = None
        examined = 0
        for subset in combinations(finite, k):
            examined += 1
            widest = max(total - sum(columns[key][i] for key in subset)
                         for i, total in enumerate(totals))
            witness = Witness(widest, tuple(sorted(mandatory + subset)))
            if smallest is None or widest < smallest.width:
                smallest = witness
            for threshold in thresholds:
                if widest <= threshold:
                    answers.setdefault(threshold, witness)
        frontier[len(mandatory) + k] = smallest, examined
    require(answers.keys() == set(thresholds), "Нет достижимого единого набора для порога")
    return frontier, answers, mandatory


def bounds_rows(forms, records, mode, compatible):
    all_prices = {key for key, row in records.items() if row.price}
    all_rights = records.keys() - all_prices
    bounds = []
    differences = []
    for case, fixed in (("NONE", set()), ("PRICES", all_prices), ("RIGHTS", all_rights),
                        ("ALL", set(records))):
        for book in BOOKS:
            by_state = {}
            for state in STATES:
                form = forms[book, state]
                limits = interval(form, records, mode, fixed) if compatible else None
                if compatible:
                    require((limits.minimum is None or limits.minimum <= form.known)
                            and (limits.maximum is None or limits.maximum >= form.known),
                            f"Известное значение вне интервала {(book, state, mode, case)}")
                by_state[state] = limits
                bounds.append({
                    "mode": mode, "fixed_group": case, "model": book, "variant": state,
                    "status": "OK" if compatible else "INCOMPATIBLE",
                    **interval_fields(limits), "known_micro": form.known, "scope": SCOPE,
                })
            full, old = forms[book, "FULL"], forms[book, "OLD"]
            shared = separate = None
            saved = share = ""
            if compatible:
                shared = interval(common_difference(full, old), records, mode, fixed)
                separate = separate_difference(by_state["FULL"], by_state["OLD"])
                saved, share = contraction(shared, separate)
            differences.append({
                "mode": mode, "fixed_group": case, "model": book, "difference": "FULL-OLD",
                "status": "OK" if compatible else "INCOMPATIBLE",
                **interval_fields(shared, "common_"), **interval_fields(separate, "separate_"),
                "width_saved_micro": saved, "width_saved_share": share,
                "known_micro": full.known - old.known, "scope": SCOPE,
            })
    return bounds, differences


def single_rows(forms, records, mode, compatible):
    curve = []
    budgets = []
    for book in BOOKS:
        form = forms[book, "FULL"]
        weights = weight(form, records, mode)
        sequence = nested_order(weights)
        intervals = []
        for n in range(len(records) + 1):
            fixed = sequence[:n] if compatible else []
            limits = interval(form, records, mode, fixed) if compatible else None
            intervals.append(limits)
            curve.append({
                "mode": mode, "model": book, "records": n,
                "status": "OK" if compatible else "INCOMPATIBLE",
                "reveal_key": fixed[-1] if fixed else "", "fixed_keys": key_list(fixed),
                **interval_fields(limits), "known_micro": form.known, "scope": SCOPE,
            })
        for threshold in THRESHOLDS:
            n, previous, fixed, limits = "", "", (), None
            if compatible:
                n = next(i for i, iv in enumerate(intervals)
                         if iv.width is not None and iv.width <= threshold)
                previous = width_symbol(intervals[n - 1].width) if n else ""
                fixed = least_lex_threshold(weights, n, threshold)
                limits = interval(form, records, mode, fixed)
                require(limits.width is not None and limits.width <= threshold,
                        f"Набор не достиг порога {(book, mode, threshold)}")
            budgets.append({
                "mode": mode, "model": book, "threshold_micro": threshold,
                "status": "OK" if compatible else "INCOMPATIBLE",
                "min_records": n, "best_width_one_fewer_micro": previous,
                "fixed_keys": key_list(fixed), **interval_fields(limits),
                "omittable_for_exact_keys": key_list(records.keys() - set(fixed))
                if compatible and threshold == 0 else "", "scope": SCOPE,
            })
    return curve, budgets


def joint_rows(forms, records, mode, compatible, single_budgets):
    full = [forms[book, "FULL"] for book in BOOKS]
    frontier = answers = {}
    mandatory = ()
    if compatible:
        frontier, answers, mandatory = joint_search([weight(form, records, mode) for form in full])
    rows = []
    for threshold in THRESHOLDS:
        single = [r for r in single_budgets if r["threshold_micro"] == threshold]
        fixed, n, previous, independent_sum, independent_union = (), "", "", "", ""
        book_widths = [""] * len(BOOKS)
        if compatible:
            witness = answers[threshold]
            fixed, n = witness.keys, len(witness.keys)
            previous = width_symbol(frontier[n - 1][0].width) if n else ""
            book_widths = [interval(form, records, mode, fixed).width for form in full]
            require(all(w is not None for w in book_widths) and max(book_widths) == witness.width
                    and witness.width <= threshold,
                    f"Единый набор не достиг порога {(mode, threshold)}")
            require(n == 0 or frontier[n - 1][0].width is None
                    or frontier[n - 1][0].width > threshold,
                    f"Набор не минимален {(mode, threshold)}")
            independent_sum = sum(record["min_records"] for record in single)
            independent_union = len(set().union(*(r["fixed_keys"].split() for r in single)))
        rows.append({
            "mode": mode, "threshold_micro": threshold,
            "status": "OK" if compatible else "INCOMPATIBLE",
            "mandatory_unbounded_prices": len(mandatory) if compatible else "",
            "min_records": n, "fixed_keys": key_list(fixed),
            **{f"width_{book}_micro": value for book, value in zip(BOOKS, book_widths, strict=True)},
            "best_max_width_one_fewer_micro": previous,
            "independent_H": single[0]["min_records"], "independent_B": single[1]["min_records"],
            "independent_M": single[2]["min_records"], "independent_sum": independent_sum,
            "records_saved_vs_separate": independent_sum - n if compatible else "",
            "independent_union": independent_union,
            "records_saved_vs_union": independent_union - n if compatible else "",
            "scope": SCOPE,
        })
    dynamic = [{
        "mode": mode, "records": n, "status": "OK",
        "best_max_width_micro": width_symbol(witness.width), "minimax_keys": key_list(witness.keys),
        "relevant_subsets_examined": examined, "scope": SCOPE,
    } for n, (witness, examined) in frontier.items()]
    if not compatible:
        dynamic.append({
            "mode": mode, "records": "", "status": "INCOMPATIBLE", "best_max_width_micro": "",
            "minimax_keys": "", "relevant_subsets_examined": "", "scope": SCOPE,
        })
    return rows, dynamic

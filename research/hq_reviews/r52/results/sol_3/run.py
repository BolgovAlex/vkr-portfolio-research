"""Ценность подтверждений прав при общей неопределенности цен R52."""

import argparse
import csv
import hashlib
import io
import json
from dataclasses import dataclass
from fractions import Fraction
from itertools import combinations
from pathlib import Path
from typing import NamedTuple

BASE_SHA = "a21c54b9b36397fc08d1a9ab3f009daeb8c15db3"
HERE = Path(__file__).resolve().parent
HQ = "research/hq_reviews"
R52 = f"{HQ}/r52/inputs"
R51_POSITIONS = f"{HQ}/r51/inputs/positions.csv"
R33_RIGHTS = f"{HQ}/r33/results/terra_b/output/rights.csv"
BEGIN, END = "2020-02-03", "2020-02-28"
SCOPE = "PREFIX_R25_R33"
MODELS = ("B", "H", "M")
VARIANTS = ("OLD", "EXIT", "FULL")
MODES = ("OPEN", "BAND20")
TARGETS = {
    "BM": (("B", "FULL"), ("M", "FULL")),
    "MH": (("M", "FULL"), ("H", "FULL")),
    **{f"G_{m}": ((m, "FULL"), (m, "OLD")) for m in ("H", "B", "M")},
}


def require(condition, reason):
    if not condition:
        raise ValueError(f"STOP: {reason}")


def micro(value):
    exact = Fraction(value) * 1_000_000
    require(exact.denominator == 1, f"единицы суммы {value}")
    return exact.numerator


class Sources:
    def __init__(self, root):
        self.root = root
        self.hashes = dict(reversed(line.split()) for line in (HERE / "inputs.sha256").read_text().splitlines())
        kit = self.table(f"{R52}/kit.csv")
        version = {row["path"]: row["sha256"] for row in kit}
        require(len(version) == len(kit) == 3 and not (self.hashes.keys() & version.keys()), "опись входов R52")
        self.hashes.update(version)

    def table(self, path):
        require(path in self.hashes, f"вход вне описи {path}")
        try:
            body = (self.root / path).read_bytes()
        except OSError as error:
            raise ValueError(f"STOP: недоступен вход {path}") from error
        require(hashlib.sha256(body).hexdigest() == self.hashes[path], f"хеш входа {path}")
        return list(csv.DictReader(io.StringIO(body.decode("utf-8-sig"), newline="")))


class Key(NamedTuple):
    sid: str
    symbol: str
    date: str
    value: int
    low: int
    high: int


class Form(NamedTuple):
    constant: int
    known: int
    coeffs: dict

    def value(self, values):
        return self.constant + sum(c * values[k] for k, c in self.coeffs.items())

    def difference(self, other):
        return Form(self.constant - other.constant, self.known - other.known,
                    {k: c - other.coeffs[k] for k, c in self.coeffs.items()})


def load_keys(sources):
    rows = sources.table(f"{R52}/keys.csv")
    keys = {}
    for row in rows:
        k, sid, date = row["key"], row["security_id"], row["date"]
        item = Key(sid, row["symbol"], date, *(int(row[f]) for f in ("value", "low", "high")))
        require(k not in keys and row["scope"] == SCOPE and item.value >= 0, f"ключ {k}")
        if k.startswith("D:"):
            require(k == f"D:{sid}:{date}" and BEGIN < date <= END and row["unit"] == "micro"
                    and item.low == 0 and item.high == item.value, f"границы права {k}")
        else:
            anchor = int(row["anchor"])
            require(k == f"P:{sid}" and date == END and row["unit"] == "cents" and anchor > 0
                    and item.low == (4 * anchor + 4) // 5 and item.high == (6 * anchor) // 5, f"границы цены {k}")
        keys[k] = item
    require(len(keys) == 29 and sum(k.startswith("D:") for k in keys) == 7, "22 цены и семь прав")
    return dict(sorted(keys.items()))


def load_forms(sources, keys):
    rows = sources.table(f"{R52}/forms.csv")
    allocations = {(r["model"], r["variant"]): r for r in sources.table(f"{R52}/allocations.csv")}
    raw_positions = sources.table(R51_POSITIONS)
    positions = {(r["model"], r["security_id"]): r for r in raw_positions}
    require(len(raw_positions) == len(positions) == 66, "66 исходных позиций")
    forms = {}
    for r in rows:
        key = r["model"], r["variant"]
        model, variant = key
        require(r["scope"] == SCOPE and model in MODELS and variant in VARIANTS and key not in forms
                and list(r)[5:] == list(keys), f"ключ или порядок коэффициентов {key}")
        form = Form(int(r["constant_micro"]), int(r["known_micro"]), {k: int(r[k]) for k in keys})
        quantity = {}
        equity = fees = 0
        for k, item in keys.items():
            if k.startswith("P:"):
                p = positions[model, item.sid]
                anchor = int(p["close_0203_cents"])
                require(p["scope"] == SCOPE and p["symbol"] == item.symbol
                        and int(p["close_0228_cents"]) == item.value
                        and (item.low, item.high) == ((4 * anchor + 4) // 5, (6 * anchor) // 5), f"стык позиции {model}/{k}")
                amount = int(p["before"])
                if variant == "FULL" or (variant == "EXIT" and p["active"] == "0"):
                    amount = int(p["after"])
                    fees += int(p["fee_micro"])
                quantity[item.sid] = amount
                equity += amount * anchor * 10_000
        for k, item in keys.items():
            expected = quantity[item.sid] * (1 if k.startswith("D:") else 10_000)
            require(form.coeffs[k] == expected, f"количество формы {key}/{k}")
        a = allocations[key]
        require(a["scope"] == SCOPE and fees == int(a["fee_micro"]) and equity == int(a["equity_micro"])
                and form.constant == int(a["before_micro"]) - fees - equity
                and form.value({k: item.value for k, item in keys.items()}) == form.known == int(a["end_micro"]),
                f"полная стоимость {key}")
        forms[key] = form
    require(len(rows) == len(forms) == len(allocations) == 9, "девять форм")
    return forms


def load_settlement(sources, keys, forms):
    events = {}
    for r in sources.table(R33_RIGHTS):
        if r["entry"] != "NEW_IN_WINDOW":
            continue
        model, k = r["model"], f"D:{r['security_id']}:{r['origin']}"
        status, paid = r["status_at_2020_02_28"], r["paid_date"]
        require(model in MODELS and k in keys and (model, k) not in events, f"ключ R33 {model}/{k}")
        item = keys[k]
        amount = item.value * forms[model, "FULL"].coeffs[k]
        require(micro(r["per_share_usd"]) == item.value and micro(r["amount_usd"]) == amount
                and int(r["quantity_before"]) == forms[model, "FULL"].coeffs[k] and r["symbol"] == item.symbol
                and r["actual_credit"] == r["cash_available"] == "UNKNOWN"
                and r["source_admission"] == "SOURCE_CONDITIONAL"
                and ((status == "PAID_CONDITIONAL" and paid == r["planned_date"] and BEGIN < paid <= END)
                     or (status == "OPEN" and paid == "" and r["planned_date"] > END)),
                f"условный платеж R33 {model}/{k}")
        events[model, k] = status, paid, r["planned_date"]
    require(len(events) == 21, "семь новых событий R33 на книгу")
    return events


def subsets(items):
    for size in range(len(items) + 1):
        yield from combinations(items, size)


def right_masks(rights):
    return [tuple(k for bit, k in enumerate(rights) if mask & (1 << bit)) for mask in range(1 << len(rights))]


def text_keys(keys):
    return " ".join(keys) or "EMPTY"


@dataclass(frozen=True)
class Problem:
    name: str
    mode: str
    form: Form
    keys: dict
    right_loss: dict
    price_loss: dict
    mandatory: tuple

    def base_floor(self, rights):
        return self.form.known - sum(self.price_loss.values()) - sum(
            loss for k, loss in self.right_loss.items() if k not in rights
        )

    def price_floor(self, rights, prices):
        if not set(self.mandatory) <= set(prices):
            return None
        return self.base_floor(rights) + sum(self.price_loss.get(k, 0) for k in prices)


def prepare_problem(name, mode, form, keys):
    prices, rights, mandatory = {}, {}, []
    for k, item in keys.items():
        coefficient = form.coeffs[k]
        is_price = k.startswith("P:")
        if is_price and mode == "OPEN" and coefficient < 0:
            mandatory.append(k)
            continue
        low = 0 if is_price and mode == "OPEN" else item.low
        edge = low if coefficient >= 0 else item.high
        loss = coefficient * (item.value - edge)
        require(loss >= 0, f"закрепленное значение вне области {mode}/{k}")
        (prices if is_price else rights)[k] = loss
    return Problem(name, mode, form, keys, rights, prices, tuple(sorted(mandatory)))


def best_keys(losses, count):
    return tuple(sorted(sorted(losses, key=lambda k: (-losses[k], k))[:count]))


def top_sum(losses, count):
    return sum(sorted(losses, reverse=True)[:count])


def lex_prices(problem, base, size):
    remaining = list(sorted(problem.price_loss))
    selected = []
    for index, key in enumerate(remaining):
        if not size:
            break
        loss = problem.price_loss[key]
        rest = remaining[index+1:]
        if len(rest) >= size - 1 and base + loss + top_sum((problem.price_loss[k] for k in rest), size-1) > 0:
            selected.append(key)
            size -= 1
            base += loss
    require(size == 0 and base > 0, f"лексикографический свидетель {problem.name}/{problem.mode}")
    return tuple(sorted((*problem.mandatory, *selected)))


class Certificate(NamedTuple):
    prices: tuple
    margin: int


def price_minimum(problem, rights):
    base = problem.base_floor(rights)
    margin = base
    gains = sorted(problem.price_loss.values(), reverse=True)
    for count in range(len(gains) + 1):
        if margin > 0:
            prices = lex_prices(problem, base, count)
            return Certificate(prices, problem.price_floor(rights, prices))
        if count < len(gains):
            margin += gains[count]
    return None


def completion(problem, rights, prices):
    fixed = set(rights) | set(prices)
    values = {}
    for k, item in problem.keys.items():
        if k in fixed:
            values[k] = item.value
        elif k.startswith("P:") and problem.mode == "OPEN":
            values[k] = 0
        else:
            values[k] = item.low if problem.form.coeffs[k] >= 0 else item.high
    escaping = next((k for k in problem.mandatory if k not in fixed), None)
    if escaping:
        divisor = -problem.form.coeffs[escaping]
        values[escaping] = max(0, (problem.form.value(values) + divisor - 1) // divisor)
    result = problem.form.value(values)
    require(result <= 0 if escaping else result == problem.price_floor(rights, prices),
            f"краевой вектор {problem.name}/{problem.mode}")
    return dict(
        realized_margin_micro=result, unbounded_price_key=escaping,
        unbounded_price_cents=values[escaping] if escaping else None, values=values,
    )


def strongest_at_budget(problem, right_count, price_count):
    rights = best_keys(problem.right_loss, right_count)
    mandatory_count = len(problem.mandatory)
    if price_count < mandatory_count:
        prices = tuple(sorted(k for k in problem.keys if k.startswith("P:"))[:price_count])
    else:
        prices = tuple(sorted((*problem.mandatory, *best_keys(problem.price_loss, price_count-mandatory_count))))
    return rights, prices, problem.price_floor(rights, prices)


def frontier_rows(problem, masks, answers):
    rows = []
    total_prices = len(problem.price_loss) + len(problem.mandatory)
    for right_count in range(len(problem.right_loss) + 1):
        possible = [
            (len(result.prices), (*rights, *result.prices), mask, rights, result)
            for mask, (rights, result) in enumerate(zip(masks, answers))
            if len(rights) == right_count and result is not None
        ]
        best = min(possible) if possible else None
        _, _, all_floor = strongest_at_budget(problem, right_count, total_prices)
        key = dict(scope=SCOPE, mode=problem.mode, assertion=problem.name, rights_budget=right_count,
                   all_prices_best_floor_micro=all_floor, mandatory_prices=text_keys(problem.mandatory))
        if best:
            count, _, mask, rights, result = best
            row = dict(**key, status="FOUND", min_prices=count, rights_mask=mask,
                       fixed_rights=text_keys(rights), fixed_prices=text_keys(result.prices),
                       worst_margin_micro=result.margin)
        else:
            count = total_prices + 1
            row = dict(**key, status="IMPOSSIBLE", min_prices=None)
        if count == 0:
            row.update(lower_bound="ZERO_COUNT")
        else:
            lr, lp, floor = strongest_at_budget(problem, right_count, count-1)
            proof = completion(problem, lr, lp)
            require(floor is None or floor <= 0, f"нижняя граница {problem.name}/{right_count}")
            row.update(
                lower_bound="UNBOUNDED" if floor is None else "NONPOSITIVE",
                lower_prices=count-1, lower_best_floor_micro=floor,
                lower_example_rights=text_keys(lr), lower_example_prices=text_keys(lp),
                lower_realized_margin_micro=proof["realized_margin_micro"],
                lower_unbounded_price_key=proof["unbounded_price_key"],
                lower_unbounded_price_cents=proof["unbounded_price_cents"],
            )
        rows.append(row)
    return rows


def marginal_rows(problem, masks, answers):
    output = []
    for bit, (key, loss) in enumerate(problem.right_loss.items()):
        flag = 1 << bit
        finite, unlocked, unavailable = [], [], 0
        for mask, before in enumerate(answers):
            if mask & flag:
                continue
            after = answers[mask | flag]
            if before is None:
                if after is None:
                    unavailable += 1
                else:
                    unlocked.append((len(after.prices), masks[mask], mask))
            else:
                require(after is not None and len(after.prices) <= len(before.prices), "монотонность подтверждения")
                finite.append((len(before.prices) - len(after.prices), masks[mask], mask))

        row = dict(
            scope=SCOPE, mode=problem.mode, assertion=problem.name, event_key=key,
            symbol=problem.keys[key].symbol, adverse_loss_removed_micro=loss,
            comparable_backgrounds=len(finite), unlocked_backgrounds=len(unlocked),
            both_impossible_backgrounds=unavailable,
        )
        if finite:
            low = min(finite)
            high = min(finite, key=lambda x: (-x[0], x[1]))
            for label, (saving, background, mask) in (("min", low), ("max", high)):
                row.update({
                    f"{label}_price_saving": saving, f"{label}_background_mask": mask,
                    f"{label}_prior_rights": text_keys(background),
                    f"{label}_prior_price_count": len(answers[mask].prices),
                    f"{label}_new_price_count": len(answers[mask | flag].prices),
                })
        if unlocked:
            new_count, background, mask = min(unlocked)
            row.update(unlocked_example_mask=mask, unlocked_prior_rights=text_keys(background),
                       unlocked_new_price_count=new_count, unlocked_fixed_prices=text_keys(answers[mask | flag].prices))
        output.append(row)
    return output


def conditional_substitutions(problem):
    positive_prices = tuple(k for k, loss in problem.price_loss.items() if loss)
    positive_rights = tuple(k for k, loss in problem.right_loss.items() if loss)
    price_cases = [
        (tuple(sorted((*problem.mandatory, *optional))), sum(problem.price_loss[k] for k in optional))
        for optional in subsets(positive_prices)
    ]
    rows = []
    for key in positive_rights:
        gain = problem.right_loss[key]
        decisive, substitutes = [], []
        for rights in subsets(tuple(other for other in positive_rights if other != key)):
            base = problem.base_floor(rights)
            for prices, fixed_price_gain in price_cases:
                before = base + fixed_price_gain
                if before <= 0 < before + gain:
                    alternate = next((p for p in positive_prices if p not in prices and before + problem.price_loss[p] > 0), None)
                    witness = (len(prices), len(rights), (*rights, *prices), rights, prices, before, alternate)
                    decisive.append(witness)
                    if alternate:
                        substitutes.append(witness)
        best = min(substitutes or decisive, default=None)
        row = dict(
            scope=SCOPE, mode=problem.mode, assertion=problem.name, event_key=key, symbol=problem.keys[key].symbol,
            reduced_cases_decisive=len(decisive), reduced_cases_with_price_alternative=len(substitutes),
            min_prices_for_decisiveness=min((x[0] for x in decisive), default=None),
            min_prices_for_substitution=min((x[0] for x in substitutes), default=None),
            status="SUBSTITUTION_FOUND" if substitutes else "DECISIVE_ONLY" if decisive else "IMPOSSIBLE",
        )
        if best:
            _, _, _, rights, prices, before, alternate = best
            row.update(
                prior_rights=text_keys(rights), fixed_prices=text_keys(prices),
                worst_before_micro=before, worst_after_right_micro=before+gain,
                extra_price_key=alternate, extra_price_symbol=problem.keys[alternate].symbol if alternate else None,
                worst_after_extra_price_micro=before+problem.price_loss[alternate] if alternate else None,
            )
        rows.append(row)
    return rows


def known_price_reports(problems, masks):
    prices = tuple(k for k in next(iter(problems.values())).keys if k.startswith("P:"))
    margins = [
        {name: problem.price_floor(rights, prices) for name, problem in problems.items()}
        for rights in masks
    ]
    passes = [all(v > 0 for v in group.values()) for group in margins]
    minimal = [
        mask for mask, ok in enumerate(passes)
        if ok and all(not passes[mask ^ (1 << bit)] for bit in range(len(masks).bit_length()-1) if mask & (1 << bit))
    ]
    require(minimal, "исходные пять утверждений")
    rows = [
        dict(scope=SCOPE, status="FOUND", mask=mask, rights_count=len(masks[mask]), fixed_rights=text_keys(masks[mask]),
             **{f"{name}_worst_micro": margin for name, margin in margins[mask].items()})
        for mask in minimal
    ]
    return rows, minimal, passes


def event_impacts(keys, forms, settlement, masks, minimal, passes):
    rows, importance = [], []
    for bit, key in enumerate(masks[-1]):
        item = keys[key]
        bitmask = 1 << bit
        unlocks = sum(not passes[m] and passes[m | bitmask] for m in range(len(masks)) if not m & bitmask)
        importance.append(dict(
            scope=SCOPE, bit_index0=bit, event_key=key, symbol=item.symbol, ex=item.date,
            in_inclusion_minimal_sets=sum(bool(m & bitmask) for m in minimal),
            inclusion_minimal_sets=len(minimal), simultaneous_guarantee_unlocks_at_known_prices=unlocks,
        ))
        for model in MODELS:
            status, paid, planned = settlement[model, key]
            for variant in VARIANTS:
                shares = forms[model, variant].coeffs[key]
                amount = shares * item.value
                rows.append(dict(
                    scope=SCOPE, event_key=key, symbol=item.symbol, ex=item.date, model=model, variant=variant,
                    full_model_payment_status=status, paid_conditional_date=paid, planned_date=planned,
                    quantity_at_ex=shares, rate_micro=item.value,
                    excluded_w_delta_micro=-amount,
                    excluded_cash_delta_micro=-amount if paid else 0,
                    excluded_open_rights_delta_micro=0 if paid else -amount,
                    actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
                ))
    return rows, importance


def no_rights_report(problems):
    rows, examples = [], []
    for (mode, name), problem in problems.items():
        all_prices = tuple(k for k in problem.keys if k.startswith("P:"))
        for kind, prices in (("ALL_PRICES", all_prices), ("NO_PRICES", ())):
            floor = problem.price_floor((), prices)
            example = completion(problem, (), prices)
            ident = f"{mode}/{name}/{kind}"
            rows.append(dict(
                scope=SCOPE, mode=mode, assertion=name, fixed_prices=kind,
                bound="UNBOUNDED" if floor is None else "FINITE",
                worst_micro=floor, witness=ident,
                witness_margin_micro=example["realized_margin_micro"],
                zero_rights=text_keys(k for k in problem.right_loss if example["values"][k] == 0),
                retained_rights=text_keys(k for k in problem.right_loss if example["values"][k] != 0),
                unbounded_price_key=example["unbounded_price_key"],
                unbounded_price_cents=example["unbounded_price_cents"],
            ))
            examples.append(dict(scope=SCOPE, id=ident, fixed_prices=text_keys(prices), **example))
    return rows, examples


def write_csv(path, rows):
    fields = list(dict.fromkeys(k for row in rows for k in row))
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    sources = Sources(args.root)
    keys = load_keys(sources)
    forms = load_forms(sources, keys)
    settlement = load_settlement(sources, keys, forms)
    claims = {name: forms[left].difference(forms[right]) for name, (left, right) in TARGETS.items()}
    rights = tuple(k for k in keys if k.startswith("D:"))
    masks = right_masks(rights)
    incompatible = [k for k, item in keys.items() if k.startswith("P:") and not item.low <= item.value <= item.high]
    problems, frontier, marginals, substitutes = {}, [], [], []
    by_rights = [dict(scope=SCOPE, rights_mask=mask, rights_count=len(rs), fixed_rights=text_keys(rs))
                 for mask, rs in enumerate(masks)]
    for mode in MODES:
        for name, form in claims.items():
            label = f"{mode}_{name}_min_prices"
            if mode == "BAND20" and incompatible:
                frontier.extend(dict(scope=SCOPE, mode=mode, assertion=name, rights_budget=k, status="INCOMPATIBLE")
                                for k in range(len(rights) + 1))
                for row in by_rights:
                    row[label] = "INCOMPATIBLE"
                continue
            problem = prepare_problem(name, mode, form, keys)
            problems[mode, name] = problem
            answers = [price_minimum(problem, rs) for rs in masks]
            for row, answer in zip(by_rights, answers):
                row[label] = len(answer.prices) if answer else "IMPOSSIBLE"
            frontier.extend(frontier_rows(problem, masks, answers))
            marginals.extend(marginal_rows(problem, masks, answers))
            substitutes.extend(conditional_substitutions(problem))

    no_rights, examples = no_rights_report(problems)
    known_problems = {name: problems["OPEN", name] for name in claims}
    known_sets, minimal, passes = known_price_reports(known_problems, masks)
    impacts, importance = event_impacts(keys, forms, settlement, masks, minimal, passes)
    args.output.mkdir(parents=True, exist_ok=True)
    require(not any(args.output.iterdir()), "выходная папка должна быть пустой")
    for name, rows in (
        ("frontier", frontier), ("by_rights", by_rights), ("marginal", marginals),
        ("conditional", substitutes), ("known_prices", known_sets), ("right_keys", importance),
        ("rights_impact", impacts), ("no_rights", no_rights),
    ):
        write_csv(args.output / f"{name}.csv", rows)
    write_json(args.output / "no_rights_witnesses.json", examples)
    write_json(args.output / "status.json", dict(
        scope=SCOPE, base_sha=BASE_SHA, BAND20="INCOMPATIBLE" if incompatible else "COMPATIBLE",
        incompatible_keys=incompatible, order_submission="STOP", real_transition="STOP", S09_M2="STOP", annual_slots_not_granted=72,
        market_coverage="UNKNOWN", actual_execution="UNKNOWN", actual_credit="UNKNOWN", actual_spendability="UNKNOWN",
    ))


if __name__ == "__main__":
    main()

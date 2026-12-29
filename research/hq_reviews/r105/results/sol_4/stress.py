"""Независимые заявки на ленте TEST без ведения счета."""

from collections import Counter, defaultdict
from decimal import Decimal, localcontext
from fractions import Fraction

from execution import MICRO_PER_CENT, prepare, prepare_one_cent, settle

PRICE_GROUPS = ("LT_10_USD", "10_TO_LT_20_USD", "20_TO_LT_50_USD", "GE_50_USD")
SIDES = ("BUY", "SELL")
POLICIES = ("10_BP", "ONE_CENT")


def price_group(mark):
    for bound, name in zip((1000, 2000, 5000), PRICE_GROUPS[:-1], strict=True):
        if mark < bound:
            return name
    return PRICE_GROUPS[-1]


def plan_probes(signal, cash):
    """Зафиксировать заявки одного шага до вызова outcome."""
    plans = []
    step = signal["step"]
    for key in sorted(signal["active"]):
        mark = signal["marks"][key]
        for direction, old, target in ((1, {}, {key: 1}), (-1, {key: 1}, {})):
            relative = prepare(old, target, cash, signal["marks"])
            absolute = prepare_one_cent(old, target, cash, signal["marks"])
            if (relative["orders"].get(key, (0, 0))[0] != direction
                    or absolute["orders"].get(key, (0, 0))[0] != direction):
                raise ValueError(f"STOP недостаточное обеспечение учебной заявки {step}/{key}")
            side = "BUY" if direction > 0 else "SELL"
            plans.append((key, mark, side, direction, relative, absolute))
    return plans


def _less(left, right):
    delta0, mark0 = left
    delta1, mark1 = right
    return delta0 * mark1 < delta1 * mark0


def _decimal(value):
    return format(value, ".8f")


class FilledStats:
    def __init__(self):
        self.submitted = self.filled = self.adverse_fills = 0
        self.fee = self.gross = 0
        self.moves_by_mark = Counter()
        self.extreme = {}

    def record(self, accepted, mark, price, signed_move, fee, sample):
        self.submitted += 1
        if not accepted:
            return
        self.filled += 1
        self.adverse_fills += signed_move > 0
        self.fee += fee
        self.gross += price * MICRO_PER_CENT
        self.moves_by_mark[mark] += signed_move
        rate = signed_move, mark
        for label in ("MIN_EXECUTED_MOVE", "MAX_EXECUTED_MOVE"):
            prior = self.extreme.get(label)
            better = prior is None or (
                _less(rate, prior[0]) if label == "MIN_EXECUTED_MOVE" else _less(prior[0], rate)
            )
            if better:
                self.extreme[label] = rate, sample

    def summary(self):
        with localcontext() as context:
            context.prec = 45
            relative = (
                sum((Decimal(move) / mark for mark, move in sorted(self.moves_by_mark.items())), Decimal(0))
                / self.filled if self.filled else None
            )
            low = self.extreme.get("MIN_EXECUTED_MOVE")
            high = self.extreme.get("MAX_EXECUTED_MOVE")
            return {
                "submissions": self.submitted, "fills": self.filled,
                "limit_refusals": self.submitted - self.filled,
                "refusal_share_exact": str(Fraction(self.submitted - self.filled, self.submitted)) if self.submitted else None,
                "adverse_fills": self.adverse_fills,
                "mean_signed_slippage_pct": _decimal(relative * 100) if relative is not None else None,
                "mean_signed_slippage_bp": _decimal(relative * 10_000) if relative is not None else None,
                "min_signed_slippage_bp": _decimal(Decimal(10_000 * low[0][0]) / low[0][1]) if low is not None else None,
                "max_signed_slippage_bp": _decimal(Decimal(10_000 * high[0][0]) / high[0][1]) if high is not None else None,
                "commission_micro": self.fee, "filled_notional_micro": self.gross,
                "commission_bp_exact": str(Fraction(self.fee * 10_000, self.gross)) if self.gross else None,
            }


def _example(label, group, side, policy, sample):
    step, key, mark, price, signed, limit10, limit1, fill10, fill1, fee10, fee1 = sample
    return {
        "case": label, "price_group": group, "side": side, "policy": policy,
        "step": step, "key": key, "mark_cents": mark, "price_cents": price,
        "limit_10bp_cents": limit10, "limit_1cent_cents": limit1,
        "filled_10bp": fill10, "filled_1cent": fill1, "signed_slippage_cents": signed,
        "signed_move_pct_exact": str(Fraction(signed * 100, mark)),
        "signed_move_bp_exact": str(Fraction(signed * 10_000, mark)),
        "commission_10bp_micro": fee10, "commission_1cent_micro": fee1,
    }


def evaluate(fixture):
    stats = defaultdict(FilledStats)
    differences = defaultdict(Counter)
    first_difference = {}
    cash = fixture.initial()["cash"]
    for step in range(fixture.SIZE):
        signal = fixture.signal(step)
        plans = plan_probes(signal, cash)
        later = fixture.outcome(step)
        if later["step"] != signal["step"]:
            raise ValueError(f"STOP учебные шаги не совпадают {step}")
        for key, mark, side, direction, relative, absolute in plans:
            group = price_group(mark)
            quotes = later["prices"]
            result10 = settle(relative, quotes)
            result1 = settle(absolute, quotes)
            fill10 = result10["filled"].get(key, 0)
            fill1 = result1["filled"].get(key, 0)
            price = quotes[key]
            signed_move = direction * (price - mark)
            sample = (
                step, key, mark, price, signed_move, relative["orders"][key][1], absolute["orders"][key][1],
                fill10, fill1, result10["fee"], result1["fee"],
            )
            for policy, quantity, fee in (
                ("10_BP", fill10, result10["fee"]), ("ONE_CENT", fill1, result1["fee"]),
            ):
                stats[group, side, policy].record(quantity != 0, mark, price, signed_move, fee, sample)
            pair = differences[group, side]
            pair["submissions"] += 1
            pair["both_filled"] += bool(fill10 and fill1)
            pair["both_refused"] += not fill10 and not fill1
            if fill10 != fill1:
                reason = "only_10bp_filled" if fill10 else "only_1cent_filled"
                pair[reason] += 1
                first_difference.setdefault((group, side, reason), sample)

    outcomes, paired, examples = [], [], []
    for group in PRICE_GROUPS:
        for side in SIDES:
            pair = differences[group, side]
            paired.append({
                "price_group": group, "side": side,
                **{name: pair[name] for name in (
                    "submissions", "both_filled", "both_refused", "only_10bp_filled", "only_1cent_filled",
                )},
                "different_decisions": pair["only_10bp_filled"] + pair["only_1cent_filled"],
                "difference_refusals_10bp_minus_1cent": pair["only_1cent_filled"] - pair["only_10bp_filled"],
            })
            for policy in POLICIES:
                bucket = stats[group, side, policy]
                outcomes.append({"price_group": group, "side": side, "policy": policy, **bucket.summary()})
                for label, (_, sample) in bucket.extreme.items():
                    examples.append(_example(label, group, side, policy, sample))
            for reason in ("only_10bp_filled", "only_1cent_filled"):
                key = group, side, reason
                if key in first_difference:
                    examples.append(_example(reason.upper(), group, side, "PAIR", first_difference[key]))
    return outcomes, paired, examples


def contract_examples(fixture):
    first = fixture.signal(0)
    cash = fixture.initial()["cash"]
    old = {"T599": 2}
    target = {key: 1 for key in first["h"]}
    package = prepare(old, target, cash, first["marks"])
    quote = fixture.outcome(0)["prices"]
    example = {"case": "FIRST_TEST_STEP", "step": 0, "old": old, "target": target, "cash": cash,
               "marks": {key: first["marks"][key] for key in sorted(old.keys() | target.keys())},
               "package": package, "prices": {key: quote[key] for key in package["orders"]},
               "status": "OK", "result": settle(package, quote)}
    cash = 30_039_008
    old, target = {"T599": 2}, {"T001": 1, "T000": 1}
    marks = {"T000": 1000, "T001": 2000, "T599": 2000}
    package = prepare(old, target, cash, marks)
    examples = [example]
    for name, quotes in (
        ("REFUSAL_WITHOUT_REALLOCATION", {"T000": 1002, "T599": 1997}),
        ("LIMIT_TOUCH", {"T000": 1001, "T599": 1998}),
        ("MISSING_UNUSED_QUOTE", {"T000": 1001, "T001": None, "T599": 2000}),
        ("MISSING_SUBMITTED_QUOTE", {"T000": 1001}),
        ("INVALID_SUBMITTED_QUOTE", {"T000": 0, "T599": 2000}),
    ):
        row = {"case": name, "old": old, "target": target, "cash": cash, "marks": marks,
               "package": package, "prices": quotes}
        try:
            row.update(status="OK", result=settle(package, quotes))
        except ValueError as error:
            row.update(status=str(error).split(" ", 1)[0], error=str(error))
        examples.append(row)
    return examples

"""Номиналы, доли и концентрация по уже сохраненным партиям"""

from collections.abc import Iterable
from dataclasses import dataclass
from fractions import Fraction

from data import INITIAL, ZERO, Batch, Order


def usd(value: Fraction | None) -> str:
    """Точное десятичное представление денежной суммы"""

    if value is None:
        return ""
    denominator, counts = value.denominator, []
    for prime in (2, 5):
        count = 0
        while denominator % prime == 0:
            denominator //= prime
            count += 1
        counts.append(count)
    if denominator != 1:
        raise ValueError(f"Денежное значение не имеет конечной десятичной записи: {value}")
    return format(value, f".{max(counts)}f")


def decimal(value: Fraction | None) -> str:
    return "" if value is None else format(value, ".12f")


def exact(value: Fraction | None) -> str:
    return "" if value is None else str(value)


def ratio(num: Fraction | int | None, den: Fraction | int | None, scale=1) -> Fraction | None:
    if num is None or den is None or den == 0:
        return None
    return Fraction(num) * scale / den


def optional_sum(values: Iterable[Fraction | None]) -> Fraction | None:
    total = ZERO
    for value in values:
        if value is None:
            return None
        total += value
    return total


@dataclass(frozen=True)
class Side:
    submitted: int
    recorded: int
    nominal: Fraction | None
    fee: Fraction | None

    @property
    def missing(self) -> int:
        return self.submitted - self.recorded


@dataclass(frozen=True)
class Flow:
    buy: Side
    sell: Side

    @property
    def submitted(self) -> int:
        return self.buy.submitted + self.sell.submitted

    @property
    def recorded(self) -> int:
        return self.buy.recorded + self.sell.recorded

    @property
    def gross(self) -> Fraction | None:
        return optional_sum((self.buy.nominal, self.sell.nominal))

    @property
    def fee(self) -> Fraction | None:
        return optional_sum((self.buy.fee, self.sell.fee))

    def nominal(self, scope: str) -> Fraction | None:
        if scope == "GROSS":
            return self.gross
        return self.buy.nominal if scope == "BUY" else self.sell.nominal


def _side(orders: list[Order]) -> Side:
    observed = [row for row in orders if row.recorded]
    return Side(len(orders), len(observed), optional_sum(row.nominal for row in observed),
                optional_sum(row.fee for row in observed))


def flow(orders: Iterable[Order]) -> Flow:
    buy, sell = [], []
    for row in orders:
        (buy if row.side == "BUY" else sell).append(row)
    return Flow(_side(buy), _side(sell))


def reconcile(ref: Batch) -> Flow:
    result = flow(ref.orders)
    amounts = (result.buy.nominal, result.sell.nominal, result.gross, result.fee)
    target = (ref.reference.buy, ref.reference.sell, ref.reference.gross, ref.reference.fee)
    if any(a is not None and a != b for a, b in zip(amounts, target, strict=True)):
        raise ValueError(f"Суммы R70 и R78 расходятся: {ref.period.year}, {ref.period.model}, {ref.reference.execution}")
    return result


def screen_fields(ledger: Flow) -> dict:
    return {
        "submitted": ledger.submitted, "recorded": ledger.recorded, "missing": ledger.submitted - ledger.recorded,
        "buy_usd": usd(ledger.buy.nominal), "sell_usd": usd(ledger.sell.nominal), "fee_usd": usd(ledger.fee),
    }


def _rate_reason(denominator: Fraction | int | None, numerator: Fraction | int | None, zero_reason: str) -> str:
    if denominator is None or numerator is None:
        return "UNKNOWN_AMOUNT"
    return zero_reason if denominator == 0 else ""


def detail_fields(ledger: Flow) -> dict:
    buy, sell = ledger.buy, ledger.sell
    gross, fee = ledger.gross, ledger.fee
    return {
        **screen_fields(ledger),
        "gross_usd": usd(gross), "gross_pct_initial": decimal(ratio(gross, INITIAL, 100)),
        "recorded_pct": decimal(ratio(ledger.recorded, ledger.submitted, 100)),
        "recorded_pct_reason": _rate_reason(ledger.submitted, ledger.recorded, "NO_SUBMISSIONS"),
        "buy_submitted": buy.submitted, "buy_recorded": buy.recorded, "buy_missing": buy.missing,
        "sell_submitted": sell.submitted, "sell_recorded": sell.recorded, "sell_missing": sell.missing,
        "buy_recorded_pct": decimal(ratio(buy.recorded, buy.submitted, 100)),
        "buy_recorded_pct_reason": _rate_reason(buy.submitted, buy.recorded, "NO_SUBMISSIONS"),
        "sell_recorded_pct": decimal(ratio(sell.recorded, sell.submitted, 100)),
        "sell_recorded_pct_reason": _rate_reason(sell.submitted, sell.recorded, "NO_SUBMISSIONS"),
        "buy_fee_usd": usd(buy.fee), "sell_fee_usd": usd(sell.fee),
        "buy_fee_bp": decimal(ratio(buy.fee, buy.nominal, 10_000)),
        "sell_fee_bp": decimal(ratio(sell.fee, sell.nominal, 10_000)),
        "fee_bp_of_nominal": decimal(ratio(fee, gross, 10_000)),
        "buy_fee_bp_reason": _rate_reason(buy.nominal, buy.fee, "NO_EXECUTED_NOMINAL"),
        "sell_fee_bp_reason": _rate_reason(sell.nominal, sell.fee, "NO_EXECUTED_NOMINAL"),
        "fee_bp_reason": _rate_reason(gross, fee, "NO_EXECUTED_NOMINAL"),
    }


def concentration(entries: list[tuple[str, Fraction | None]]) -> dict:
    total = optional_sum(gross for _, gross in entries)
    ordered = sorted(((day, nominal) for day, nominal in entries if nominal is not None and nominal > 0),
                     key=lambda row: (-row[1], row[0]))
    blank = {
        "hhi": "", "hhi_exact": "", "largest_date": "", "largest_share_pct": "",
        "batches_to_half": "", "reaching_dates": "", "before_half_usd": "", "at_half_usd": "",
        "at_half_pct": "",
    }
    if total is None or total == 0:
        return {
            "status": "UNKNOWN" if total is None else "NO_EXECUTED_NOMINAL",
            "gross_for_basis_usd": usd(total), "n_batches": len(ordered) if total is not None else "", **blank,
        }

    hhi = sum((nominal ** 2 for _, nominal in ordered), ZERO) / total ** 2
    cumulative = ZERO
    chosen = []
    for day, nominal in ordered:
        before = cumulative
        cumulative += nominal
        chosen.append(day)
        if cumulative * 2 >= total:
            return {
                "status": "KNOWN", "gross_for_basis_usd": usd(total), "n_batches": len(ordered),
                "hhi": decimal(hhi), "hhi_exact": exact(hhi),
                "largest_date": ordered[0][0], "largest_share_pct": decimal(ratio(ordered[0][1], total, 100)),
                "batches_to_half": len(chosen), "reaching_dates": "|".join(chosen),
                "before_half_usd": usd(before), "at_half_usd": usd(cumulative),
                "at_half_pct": decimal(ratio(cumulative, total, 100)),
            }
    raise AssertionError("Положительный номинал должен достичь половины суммы")

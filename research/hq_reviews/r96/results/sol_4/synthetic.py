"""Сравнение одинаковых префиксов записанного исполнения в учебном стакане"""

from collections import defaultdict
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from evidence import BP, FEE, HQ, ZERO, EvidenceIssue, exact, indexed, integer, key_row, numeric, records, require, verdict

R46 = HQ / "r46/results/sol_4/output"
ORDERS = R46 / "orders.csv"
FILLS = R46 / "fills.csv"
LEVELS = R46 / "levels.csv"
CONTRASTS = R46 / "contrasts.csv"
RECEIPTS = HQ / "r47/inputs/execution.csv"
CASES = ("WALK", "THIN")
MODELS = ("H", "B", "M")
TICKET_KEYS = ("case", "model", "security_id")
EXAMPLES = (("BUY", "B", "CUSIP.65473P105"), ("SELL", "B", "CUSIP.478160104"))


@dataclass(frozen=True)
class Level:
    number: int
    signed_qty: int
    price: int


@dataclass(frozen=True)
class Slice:
    qty: int
    gross: Fraction
    movement: Fraction
    spread: Fraction
    depth: Fraction
    fee: Fraction
    levels: tuple[tuple[int, int, int], ...]

    @property
    def vwap(self) -> Fraction | None:
        return self.gross * 100 / self.qty if self.qty else None

    @property
    def price_cost(self) -> Fraction:
        return self.movement + self.spread + self.depth

    @property
    def all_in(self) -> Fraction:
        return self.price_cost + self.fee


@dataclass(frozen=True)
class Ticket:
    case: str
    model: str
    security: str
    side: str
    requested: int
    filled: int
    mark: Fraction
    mid: Fraction
    best: Fraction
    limit: Fraction
    levels: tuple[Level, ...]

    @property
    def sign(self) -> int:
        return 1 if self.side == "BUY" else -1

    def prefix(self, quantity: int) -> Slice:
        """Берем первые quantity акций из уже записанного исполнения"""

        require(0 <= quantity <= self.filled, "Префикс выходит за записанное исполнение")
        remaining, cents, slices = quantity, 0, []
        for level in self.levels:
            qty = min(abs(level.signed_qty), remaining)
            if qty:
                cents += qty * level.price
                remaining -= qty
                slices.append((level.number, qty, level.price))
        require(remaining == 0, "Количество уровней расходится с исполнением")
        sign = self.sign
        gross = Fraction(cents, 100)
        movement = sign * quantity * (self.mid - self.mark) / 100
        spread = sign * quantity * (self.best - self.mid) / 100
        depth = sign * (cents - quantity * self.best) / 100
        return Slice(quantity, gross, movement, spread, depth, FEE * gross, tuple(slices))


def _table(root, path, keys=TICKET_KEYS):
    subset = [row for row in records(root, path) if row.get("case") in CASES]
    return indexed(subset, keys)


def _ticket(order, fill, level_rows) -> Ticket:
    status = order.get("status")
    if status != "OK":
        raise EvidenceIssue("STOP" if status == "STOP" else "UNKNOWN", f"Исходный статус заявки {status or 'UNKNOWN'}")
    require(all(row.get("scope") == "SYNTHETIC_ONLY" for row in (order, fill, *level_rows)), "Граница учебного опыта")
    side = order["trade_side"]
    require(side in {"BUY", "SELL"}, "Неизвестная сторона")
    filled = integer(order, "visible_filled_qty")
    requested = integer(order, "requested_qty")
    mark = numeric(order, "mark_cents")
    mid = numeric(order, "midpoint_cents")
    best = numeric(order, "best_cents")
    limit = numeric(order, "limit_cents")
    require(min(mark, mid, best, limit) > 0 and 0 <= filled <= requested, "Непригодная цена или количество")
    levels = tuple(sorted((Level(integer(r, "level"), integer(r, "signed_qty"), integer(r, "price_cents"))
                           for r in level_rows), key=lambda r: r.number))
    require(len({level.number for level in levels}) == len(levels), "Дубликат уровня")
    level_ids = {level.number for level in levels}
    require(level_ids <= {1, 2, 3, 4}, "Лишний уровень в записи")
    if len(levels) != 4:
        raise EvidenceIssue("UNKNOWN", "Неполная последовательность четырех исходных уровней")
    t = Ticket(order["case"], order["model"], order["security_id"], side, requested, filled, mark, mid, best, limit, levels)
    require(sum(level.signed_qty for level in levels) == t.sign * t.filled == integer(fill, "signed_qty"),
            "Количество по уровням не совпадает с заявкой и исполнением")
    require(all(level.price > 0 and t.sign * level.signed_qty >= 0 for level in levels),
            "Непригодная цена уровня или знак количества")
    require(levels[0].price == t.best and all(t.sign * (b.price - a.price) >= 0 for a, b in zip(levels, levels[1:])),
            "Лучший уровень или порядок цен расходится")
    require(all(t.sign * (level.price - t.limit) <= 0 for level in levels if level.signed_qty),
            "Записанная цена исполнения нарушает лимит")
    require(t.requested - t.filled == integer(order, "remaining_qty") == integer(fill, "remaining_qty"),
            "Остаток количества не совпадает")
    actual = t.prefix(t.filled)
    for field in ("gross", "spread", "depth", "fee", "movement"):
        column = "move_usd" if field == "movement" else f"{field}_usd"
        require(getattr(actual, field) == numeric(order, column) == numeric(fill, column), f"Расход не сходится: {column}")
    if actual.vwap is not None:
        require(actual.vwap == numeric(order, "vwap_cents"), "Средняя цена не сходится")
        require(t.sign * (actual.vwap - t.mark) * BP / t.mark == numeric(order, "slippage_bps"),
                "Проскальзывание к отметке не сходится")
        require(t.sign * (actual.vwap - t.best) * BP / t.mark == numeric(order, "depth_bps"),
                "Вклад глубины к отметке не сходится")
    return t


@dataclass(frozen=True)
class Pair:
    walk: Ticket
    thin: Ticket
    full_walk: Slice
    full_thin: Slice
    equal_walk: Slice
    equal_thin: Slice

    @property
    def quantity(self) -> int:
        return self.equal_walk.qty

    @property
    def matched_delta(self) -> Fraction:
        return self.equal_thin.all_in - self.equal_walk.all_in

    @property
    def volume_delta(self) -> Fraction:
        return (self.full_thin.all_in - self.equal_thin.all_in) - (self.full_walk.all_in - self.equal_walk.all_in)

    @property
    def total_delta(self) -> Fraction:
        return self.full_thin.all_in - self.full_walk.all_in


def compare(walk: Ticket, thin: Ticket) -> Pair:
    require((walk.case, thin.case) == CASES, "Ожидались WALK и THIN")
    require(walk.filled >= thin.filled, "Глубина THIN дала больше записанных акций")
    for field in ("model", "security", "side", "requested", "mark", "mid", "best", "limit"):
        require(getattr(walk, field) == getattr(thin, field), f"Сменился исходный ключ или ориентир: {field}")
    require(tuple(l.price for l in walk.levels) == tuple(l.price for l in thin.levels),
            "Сменились цены уровней")
    quantity = min(walk.filled, thin.filled)
    return Pair(walk, thin, walk.prefix(walk.filled), thin.prefix(thin.filled),
                walk.prefix(quantity), thin.prefix(quantity))


def _pair_row(m, security, pair: Pair) -> dict:
    equal_w, equal_t = pair.equal_walk, pair.equal_thin
    return {
        "model": m, "security_id": security, **verdict(), "side": pair.walk.side, "requested": pair.walk.requested,
        "walk_filled": pair.full_walk.qty, "thin_filled": pair.full_thin.qty, "matched_qty": pair.quantity,
        "walk_total_usd_exact": exact(pair.full_walk.all_in), "thin_total_usd_exact": exact(pair.full_thin.all_in),
        "walk_matched_total_usd_exact": exact(equal_w.all_in), "thin_matched_total_usd_exact": exact(equal_t.all_in),
        "matched_depth_delta_usd_exact": exact(equal_t.depth - equal_w.depth),
        "matched_fee_delta_usd_exact": exact(equal_t.fee - equal_w.fee),
        "matched_all_in_delta_usd_exact": exact(pair.matched_delta),
        "volume_effect_usd_exact": exact(pair.volume_delta),
        "full_delta_usd_exact": exact(pair.total_delta),
        "input_key": f"WALK|THIN,{m},{security}",
    }


def _book(model, pairs: list[Pair], contrast, receipts) -> dict:
    require(contrast["scope"] == "SYNTHETIC_ONLY" and contrast["baseline"] == "WALK", "Некорректная база контраста")
    if contrast.get("status") != "OK":
        raise EvidenceIssue("STOP" if contrast.get("status") == "STOP" else "UNKNOWN", "Контраст не допущен")
    if len(pairs) < integer(contrast, "orders"):
        raise EvidenceIssue("UNKNOWN", "Не все заявки книги доступны")
    require(len(pairs) == integer(contrast, "orders"), "Число заявок выше принятого")
    same_qty = sum(pair.quantity for pair in pairs)
    same_depth = sum((p.equal_thin.depth - p.equal_walk.depth for p in pairs), start=ZERO)
    same_fee = sum((p.equal_thin.fee - p.equal_walk.fee for p in pairs), start=ZERO)
    matched = sum((p.matched_delta for p in pairs), start=ZERO)
    volume = sum((p.volume_delta for p in pairs), start=ZERO)
    delta = sum((p.total_delta for p in pairs), start=ZERO)
    require(matched == same_depth + same_fee and delta == matched + volume, "Не сходится разложение двух режимов")
    for name, value in (("matched_qty", same_qty), ("matched_qty_depth_delta_usd", same_depth),
                        ("matched_qty_all_in_delta_usd", matched), ("volume_effect_all_in_usd", volume),
                        ("all_in_delta_usd", delta)):
        require(numeric(contrast, name) == value, f"Не сходится принятый контраст {model}/{name}")
    quantities, totals = {}, {}
    for case, member in (("WALK", "full_walk"), ("THIN", "full_thin")):
        pieces = [getattr(p, member) for p in pairs]
        quantities[case] = sum(s.qty for s in pieces)
        totals[case] = sum((s.all_in for s in pieces), start=ZERO)
        receipt = key_row(receipts, (case, model))
        require(receipt["scope"] == "SYNTHETIC_ONLY", "Граница контрольной сводки")
        require(numeric(receipt, "filled_shares") == quantities[case] and numeric(receipt, "total_cost_usd") == totals[case],
                f"Не сходится контрольная сводка {case}/{model}")
        require(numeric(contrast, f"{'walk' if case == 'WALK' else 'case'}_filled_qty") == quantities[case],
                f"Не сходится количество {case}/{model}")
    return {
        "model": model, **verdict(), "orders": len(pairs), "walk_filled": quantities["WALK"], "thin_filled": quantities["THIN"],
        "matched_qty": same_qty, "unfilled_vs_walk": quantities["WALK"] - quantities["THIN"],
        "walk_total_usd_exact": exact(totals["WALK"]), "thin_total_usd_exact": exact(totals["THIN"]),
        "matched_depth_delta_usd_exact": exact(same_depth), "matched_fee_delta_usd_exact": exact(same_fee),
        "matched_all_in_delta_usd_exact": exact(matched), "volume_effect_usd_exact": exact(volume),
        "full_delta_usd_exact": exact(delta),
        "input_key": f"THIN/WALK,{model}",
    }


def _example(ticket: Ticket, part: Slice, sample: str) -> tuple[dict, list[dict]]:
    vwap = part.vwap
    adverse = ticket.sign * (vwap - ticket.mark) if vwap is not None else None
    relative = adverse / ticket.mark if adverse is not None else None
    key = {"side": ticket.side, "sample": sample}
    issue = EvidenceIssue("UNKNOWN", "Нулевое исполненное количество") if vwap is None else None
    base = {
        **key, **verdict(issue), "model": ticket.model, "security_id": ticket.security,
        "fee_rate_bp": exact(FEE * BP), "quantity": part.qty, "mark_usd_exact": exact(ticket.mark / 100),
        "midpoint_usd_exact": exact(ticket.mid / 100), "best_usd_exact": exact(ticket.best / 100),
        "vwap_usd_exact": exact(vwap / 100 if vwap is not None else None),
        "adverse_cents_exact": exact(adverse), "adverse_pct_exact": exact(100 * relative if relative is not None else None),
        "adverse_bp_exact": exact(BP * relative if relative is not None else None),
        "gross_usd_exact": exact(part.gross), "movement_usd_exact": exact(part.movement), "spread_usd_exact": exact(part.spread),
        "depth_usd_exact": exact(part.depth), "price_cost_usd_exact": exact(part.price_cost),
        "fee_usd_exact": exact(part.fee), "all_in_usd_exact": exact(part.all_in),
        "input_key": f"{ticket.case},{ticket.model},{ticket.security}",
    }
    details = [{**key, "security_id": ticket.security, "level": no, "matched_qty": qty,
                "price_usd_exact": exact(Fraction(price, 100)), "gross_usd_exact": exact(Fraction(price * qty, 100)),
                "input_key": f"{ticket.case},{ticket.model},{ticket.security},{no}"} for no, qty, price in part.levels]
    return base, details


def calculate(root: Path) -> dict[str, list[dict]]:
    orders, fills = _table(root, ORDERS), _table(root, FILLS)
    check_issue = None
    try:
        contrasts = indexed((r for r in records(root, CONTRASTS) if r.get("case") == "THIN"), ("case", "model"))
        receipts = _table(root, RECEIPTS, ("case", "model"))
    except EvidenceIssue as issue:
        check_issue = issue
        contrasts, receipts = {}, {}
    levels = defaultdict(list)
    for row in records(root, LEVELS):
        if row.get("case") in CASES:
            levels[tuple(row[field] for field in TICKET_KEYS)].append(row)
    keys = sorted({key[1:] for key in (*orders, *fills, *levels)})
    results, problems, ticket_rows = {}, {}, []
    for model, security in keys:
        try:
            parts = []
            for case in CASES:
                key = case, model, security
                parts.append(_ticket(key_row(orders, key), key_row(fills, key), key_row(levels, key)))
            pair = compare(*parts)
            results[model, security] = pair
            ticket_rows.append(_pair_row(model, security, pair))
        except EvidenceIssue as issue:
            problems[model, security] = issue
            ticket_rows.append({"model": model, "security_id": security, **verdict(issue)})
    books, examples, detail = [], [], []
    for model in MODELS:
        try:
            failures = [v for k, v in problems.items() if k[0] == model]
            if failures:
                raise next((x for x in failures if x.status == "STOP"), failures[0])
            if check_issue is not None:
                raise check_issue
            book = _book(model, [p for k, p in results.items() if k[0] == model],
                         key_row(contrasts, ("THIN", model)), receipts)
        except EvidenceIssue as issue:
            book = {"model": model, **verdict(issue)}
        books.append(book)
    for side, model, security in EXAMPLES:
        pair = results.get((model, security))
        if pair is None:
            err = problems.get((model, security), EvidenceIssue("UNKNOWN", "Нет учебной заявки"))
            examples.extend({"side": side, "sample": s, "model": model, "security_id": security, **verdict(err)}
                            for s in ("WALK_FULL", "WALK_MATCHED", "THIN_MATCHED"))
            continue
        require(pair.walk.side == side, "Сторона учебного примера изменилась")
        for sample, ticket, part in (("WALK_FULL", pair.walk, pair.full_walk), ("WALK_MATCHED", pair.walk, pair.equal_walk),
                                     ("THIN_MATCHED", pair.thin, pair.equal_thin)):
            row, sub = _example(ticket, part, sample)
            examples.append(row)
            detail.extend(sub)
    return {"tickets": ticket_rows, "walk_thin": books, "execution_example": examples, "example_levels": detail}

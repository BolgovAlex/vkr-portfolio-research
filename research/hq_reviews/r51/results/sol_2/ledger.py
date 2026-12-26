from collections import defaultdict
from dataclasses import dataclass
from datetime import date
from decimal import Decimal, ROUND_HALF_EVEN, localcontext


SCOPE = "PREFIX_R25_R33"
BOOKS = ("H", "B", "M")
STATES = ("OLD", "EXIT", "FULL")
PAIRS = (("B", "H"), ("H", "M"), ("B", "M"))
INITIAL, FIRST, SIGNAL, MARK, END = (
    "2019-12-31", "2020-01-02", "2020-01-31", "2020-02-03", "2020-02-28"
)
MICRO = 1_000_000
CENT = 10_000
START_NAV = 100_000 * MICRO
SIX = Decimal("0.000001")


class DataError(ValueError):
    pass


def require(condition, message):
    if not condition:
        raise DataError(message)


def index(records, *fields):
    keyed = {}
    for row in records:
        key = tuple(row[field] for field in fields)
        require(key not in keyed, f"Дубликат ключа {key}")
        keyed[key] = row
    return keyed


@dataclass(frozen=True)
class Position:
    model: str
    security_id: str
    symbol: str
    active: bool
    before: int
    change: int
    after: int
    mark_cents: int
    close_0203_cents: int
    close_0228_cents: int
    limit_cents: int | None
    fee_micro: int

    @property
    def action(self):
        if self.change > 0:
            return "BUY"
        if self.change < 0:
            return "ACTIVE_SELL" if self.active else "EXIT_SELL"
        return "HOLD"

    @property
    def move(self):
        return (self.close_0228_cents - self.close_0203_cents) * CENT


def read_positions(rows):
    positions = {}
    common = {}
    for key, row in index(rows, "model", "security_id").items():
        model, security_id = key
        require(model in BOOKS and row["scope"] == SCOPE, f"Граница позиции {key}")
        require(row["active"] in ("0", "1"), f"Неизвестный список для {key}")
        position = Position(
            model, security_id, row["symbol"], row["active"] == "1",
            int(row["before"]), int(row["change"]), int(row["after"]),
            int(row["mark_cents"]), int(row["close_0203_cents"]),
            int(row["close_0228_cents"]),
            int(row["limit_cents"]) if row["limit_cents"] else None,
            int(row["fee_micro"]),
        )
        require(position.before >= 0 and position.after >= 0
                and position.before + position.change == position.after,
                f"Баланс акций {key}")
        require(position.active or position.after == 0, f"Неполный обязательный выход {key}")
        require(min(position.mark_cents, position.close_0203_cents,
                    position.close_0228_cents) > 0, f"Нет положительной отметки {key}")
        require(position.fee_micro >= 0
                and (position.change != 0 or position.fee_micro == 0)
                and (position.limit_cents is not None) == (position.change != 0),
                f"Комиссия или лимит без соответствующей сделки {key}")
        marks = (position.symbol, position.active, position.mark_cents,
                 position.close_0203_cents, position.close_0228_cents)
        require(marks == common.setdefault(security_id, marks), f"Общие отметки {key}")
        positions[key] = position
    require(len(positions) == 66 and len(common) == 22, "Неполная сетка 66 позиций")
    return positions


def check_trades(rows, positions):
    trades = index(rows, "model", "security_id", "execution")
    expected = {(p.model, p.security_id, execution) for p in positions.values()
                for execution, quantity in ((FIRST, p.before), (MARK, p.change)) if quantity}
    require(trades.keys() == expected, "Ключи сделок двух пакетов не совпали с позициями")
    first = {book: (0, 0) for book in BOOKS}
    for key, row in trades.items():
        book, security, execution = key
        p = positions[book, security]
        quantity, price, fee = [int(row[name]) for name in
                                ("signed_qty", "price_cents", "commission_micro")]
        require(row["scope"] == SCOPE and price > 0 and fee >= 0, f"Граница сделки {key}")
        if execution == FIRST:
            require(row["signal"] == INITIAL and int(row["held"]) == 0
                    and quantity == p.before, f"Первый пакет {key}")
            nominal, accumulated_fee = first[book]
            first[book] = nominal + quantity * price * CENT, accumulated_fee + fee
        else:
            require(row["signal"] == SIGNAL and int(row["held"]) == p.before
                    and (quantity, price, fee) == (p.change, p.close_0203_cents, p.fee_micro)
                    and int(row["mark_cents"]) == p.mark_cents
                    and int(row["limit_cents"]) == p.limit_cents, f"Второй пакет {key}")
    return first


def micro_from_usd(value):
    with localcontext() as ctx:
        ctx.prec = 50
        scaled = Decimal(value) * MICRO
        require(scaled.is_finite() and scaled == scaled.to_integral_value(),
                f"Недопустимая сумма в USD {value}")
        return int(scaled)


def read_rights(rows, positions):
    events = {}
    old = defaultdict(int)
    paid = defaultdict(int)
    for (book, security, origin), row in index(rows, "model", "security_id", "origin").items():
        p = positions[book, security]
        key = (security, origin)
        require(row["scope"] == "ARCHIVE_MODEL_CONDITIONAL"
                and row["source_admission"] == "SOURCE_CONDITIONAL"
                and row["symbol"] == p.symbol
                and row["actual_credit"] == row["cash_available"] == "UNKNOWN",
                f"Граница права {(book, *key)}")
        event_date = date.fromisoformat(origin).isoformat()
        is_new = MARK < event_date <= END
        require(event_date <= END and row["entry"] ==
                ("NEW_IN_WINDOW" if is_new else "OPEN_AT_2020_02_03"), f"Дата права {key}")
        rate = micro_from_usd(row["per_share_usd"])
        quantity = p.after if is_new else p.before
        amount = micro_from_usd(row["amount_usd"])
        require(rate >= 0 and int(row["quantity_before"]) == quantity
                and amount == quantity * rate, f"Сумма права {(book, *key)}")
        paid_date = row["paid_date"]
        status = row["status_at_2020_02_28"]
        require((status == "OPEN" and not paid_date)
                or (status == "PAID_CONDITIONAL" and MARK <
                    date.fromisoformat(paid_date).isoformat() <= END),
                f"Дата условного погашения {(book, *key)}")
        previous_rate, books = events.setdefault(key, (rate, set()))
        require(rate == previous_rate, f"Разная сумма на акцию {key}")
        books.add(book)
        if not is_new:
            old[book] += amount
        if status == "PAID_CONDITIONAL":
            paid[book] += amount
    require(all(books == set(BOOKS) for _, books in events.values()),
            "Неполное покрытие сохраненного события по книгам")
    per_share = defaultdict(int)
    for (security, origin), (rate, _) in events.items():
        if MARK < origin <= END:
            per_share[security] += rate
    return per_share, old, paid


@dataclass(frozen=True)
class Snapshot:
    cash: int
    pending: int
    rights: int
    equity: int
    nav: int

    @property
    def funds(self):
        return self.cash + self.pending

    @property
    def non_equity(self):
        return self.funds + self.rights


def snapshots(rows):
    dates = (INITIAL, FIRST, SIGNAL, MARK, END)
    selected = index((row for row in rows if row["date"] in dates), "model", "date")
    require(selected.keys() == {(book, day) for book in BOOKS for day in dates},
            "Отсутствует контрольное закрытие")
    result = {}
    for key, row in selected.items():
        source = "R33" if row["date"] == END else "R25"
        require(row["scope"] == SCOPE and row["source"] == source, f"Граница NAV {key}")
        names = ("cash", "pending", "rights", "equity", "nav")
        account = Snapshot(*(int(row[f"{name}_micro"]) for name in names))
        require(account.nav == account.non_equity + account.equity, f"Баланс NAV {key}")
        result[key] = account
    return result


def source_bridge(book, positions, panel, first, old):
    start, buy, jan, feb, end = [panel[book, day] for day in (INITIAL, FIRST, SIGNAL, MARK, END)]
    nominal_first, first_fee = first[book]
    require(start == Snapshot(START_NAV, 0, 0, 0, START_NAV)
            and buy.equity == nominal_first and buy.nav == start.nav - first_fee,
            f"Старт и первый пакет {book}")
    jan_equity = sum(p.before * p.mark_cents * CENT for p in positions)
    pre_equity = sum(p.before * p.close_0203_cents * CENT for p in positions)
    post_equity = sum(p.after * p.close_0203_cents * CENT for p in positions)
    end_equity = sum(p.after * p.close_0228_cents * CENT for p in positions)
    fee = sum(p.fee_micro for p in positions)
    require((jan_equity, post_equity, end_equity) == (jan.equity, feb.equity, end.equity)
            and old[book] == feb.rights, f"Контроль стоимости акций или старых прав {book}")
    pre_non_equity = feb.non_equity + (post_equity - pre_equity) + fee
    require(pre_non_equity == jan.non_equity, f"Сверка средств до второго пакета {book}")
    v = pre_equity + pre_non_equity
    require(v - fee == feb.nav, f"Восстановление предторгового NAV {book}")
    return {
        "start_nav_micro": start.nav, "first_fee_micro": first_fee,
        "jan_price_pnl_micro": jan.equity - buy.equity,
        "jan_non_equity_pnl_micro": jan.non_equity - buy.non_equity,
        "jan31_nav_micro": jan.nav, "jan31_to_v_micro": pre_equity - jan_equity,
        "v_micro": v,
    }


def position_effect(position, right_rate):
    price = position.change * position.move
    rights = position.change * right_rate
    return {
        "model": position.model, "security_id": position.security_id,
        "symbol": position.symbol, "action": position.action,
        "before": position.before, "change": position.change, "after": position.after,
        "close_0203_cents": position.close_0203_cents,
        "close_0228_cents": position.close_0228_cents,
        "new_rights_per_share_micro": right_rate,
        "price_effect_micro": price, "rights_effect_micro": rights,
        "fee_micro": position.fee_micro, "net_effect_micro": price + rights - position.fee_micro,
        "scope": SCOPE,
    }


def account_level(book, state, positions, rates, opening):
    price = rights = fees = 0
    for p in positions:
        use_trade = state == "FULL" or (state == "EXIT" and not p.active)
        quantity = p.after if use_trade else p.before
        price += quantity * p.move
        rights += quantity * rates[p.security_id]
        if use_trade:
            fees += p.fee_micro
    w = opening["v_micro"] - fees + price + rights
    require(w > 0, f"Неположительная стоимость {(book, state)}")
    return {
        "model": book, "variant": state, **opening, "second_fee_micro": fees,
        "price_pnl_micro": price, "new_rights_micro": rights,
        "holding_pnl_micro": price + rights, "w_micro": w,
        "net_from_start_micro": w - opening["start_nav_micro"], "scope": SCOPE,
    }


def decompose(position_rows, panel_rows, trade_rows, right_rows):
    positions = read_positions(position_rows)
    first = check_trades(trade_rows, positions)
    panel = snapshots(panel_rows)
    rates, old, paid = read_rights(right_rows, positions)

    levels = []
    effects = []
    for book in BOOKS:
        held = [positions[key] for key in sorted(positions) if key[0] == book]
        opening = source_bridge(book, held, panel, first, old)
        book_levels = [account_level(book, state, held, rates, opening) for state in STATES]
        old_level, exit_level, full = book_levels
        before, end = panel[book, MARK], panel[book, END]
        require(full["w_micro"] == end.nav and end.funds - before.funds == paid[book]
                and end.rights == before.rights + full["new_rights_micro"] - paid[book],
                f"FULL не совпал с опубликованным учетом {book}")
        deals = [position_effect(p, rates[p.security_id]) for p in held if p.change]
        exit_effect = sum(r["net_effect_micro"] for r in deals if r["action"] == "EXIT_SELL")
        require(exit_level["w_micro"] - old_level["w_micro"] == exit_effect
                and full["w_micro"] - old_level["w_micro"] ==
                sum(r["net_effect_micro"] for r in deals), f"Разложение сделок {book}")
        levels.extend(book_levels)
        effects.extend(deals)
    return levels, effects


def usd(micro):
    return f"{Decimal(micro) / MICRO:.6f}"


def log_bp(numerator, denominator):
    with localcontext() as ctx:
        ctx.prec = 50
        ctx.rounding = ROUND_HALF_EVEN
        return ((Decimal(numerator) / denominator).ln() * 10_000).quantize(SIX)


def bridge(levels):
    nav = {(r["model"], r["variant"]): r["w_micro"] for r in levels}
    result = []
    for left, right in PAIRS:
        l0, lx, lf = [nav[left, state] for state in STATES]
        r0, rx, rf = [nav[right, state] for state in STATES]
        old, exit_, full = l0 - r0, lx - rx, lf - rf
        result.append({
            "pair": f"{left}-{right}", "old_usd": usd(old),
            "exit_change_usd": usd(exit_ - old), "exit_usd": usd(exit_),
            "active_change_usd": usd(full - exit_), "full_usd": usd(full),
            "package_change_usd": usd(full - old),
            "old_log_bp": log_bp(l0, r0), "exit_change_log_bp": log_bp(lx * r0, rx * l0),
            "exit_log_bp": log_bp(lx, rx), "active_change_log_bp": log_bp(lf * rx, rf * lx),
            "full_log_bp": log_bp(lf, rf), "package_change_log_bp": log_bp(lf * r0, rf * l0),
            "scope": SCOPE,
        })
    return result


def compare_deals(deals, pairs):
    by_key = {(r["model"], r["security_id"]): r for r in deals}
    symbols = {r["security_id"]: r["symbol"] for r in deals}
    issues = []
    drivers = []
    for pair, totals in zip(PAIRS, pairs, strict=True):
        left, right = pair
        name = f"{left}-{right}"
        require(totals["pair"] == name, f"Порядок пары {name}")
        pair_issues = []
        for security, symbol in sorted(symbols.items()):
            l = by_key.get((left, security), {})
            r = by_key.get((right, security), {})
            if not (l or r):
                continue
            l_net = l.get("net_effect_micro", 0)
            r_net = r.get("net_effect_micro", 0)
            exit_effect = ((l_net if l.get("action") == "EXIT_SELL" else 0)
                           - (r_net if r.get("action") == "EXIT_SELL" else 0))
            pair_issues.append({
                "pair": name, "security_id": security, "symbol": symbol,
                "left_action": l.get("action", "NO_TRADE"), "left_change": l.get("change", 0),
                "left_net_effect_micro": l_net,
                "right_action": r.get("action", "NO_TRADE"), "right_change": r.get("change", 0),
                "right_net_effect_micro": r_net,
                "exit_effect_micro": exit_effect, "active_effect_micro": l_net - r_net - exit_effect,
                "package_effect_micro": l_net - r_net, "scope": SCOPE,
            })
        for step in ("exit", "active", "package"):
            field = f"{step}_effect_micro"
            require(usd(sum(r[field] for r in pair_issues)) == totals[f"{step}_change_usd"],
                    f"Разность вкладов {name} {step}")
            signed_deals = []
            for row in deals:
                book = row["model"]
                if book not in pair:
                    continue
                group = "exit" if row["action"] == "EXIT_SELL" else "active"
                if step != "package" and group != step:
                    continue
                signed_deals.append((row["net_effect_micro"] * (1 if book == left else -1), row))
            for bound, extreme, direction in (("MAX_POS", max, 1), ("MIN_NEG", min, -1)):
                value, evidence = extreme(signed_deals, key=lambda deal: deal[0], default=(0, None))
                if direction * value > 0:
                    drivers.append({
                        "pair": name, "step": step.upper(), "bound": bound,
                        "model": evidence["model"], "security_id": evidence["security_id"],
                        "symbol": evidence["symbol"], "action": evidence["action"],
                        "change": evidence["change"], "pair_effect_micro": value, "scope": SCOPE,
                    })
        issues.extend(pair_issues)
    return issues, drivers

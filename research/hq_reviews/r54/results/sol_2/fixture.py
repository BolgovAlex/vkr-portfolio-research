from dataclasses import dataclass


BOOKS = ("H", "B", "M")
METHODS = ("LOCKED", "RESTATED")
POLICIES = ("KEEP", "PLAN_CLOSE")
SCOPE = "SYNTHETIC_ONLY"
CENT = 10_000


def require(condition, message):
    if not condition:
        raise ValueError(message)


def fixture_prices(universe, rows):
    """Подставляет закрепленные цены в 20 срезов демонстрации"""
    schedule = {int(r["correction_tick"]): r["security_id"] for r in universe if r["need_price"] == "YES"}
    require(sorted(schedule) == list(range(1, 20)), "Расписание 19 редакций")
    prices = {(int(r["available_tick"]), r["security_id"]): int(r["cents"]) for r in rows}
    keys = {(0, key) for key in schedule.values()} | set(schedule.items())
    require(prices.keys() == keys and len(prices) == len(rows) and all(v > 0 for v in prices.values()),
            "Закрепленные цены не совпали с расписанием")
    snapshots = [{key: prices[0, key] for key in sorted(schedule.values())}]
    for tick, key in sorted(schedule.items()):
        snapshots.append(snapshots[-1] | {key: prices[tick, key]})
    return schedule, snapshots


@dataclass(frozen=True)
class Packet:
    security: str
    held: int
    change: int
    limit: int | None


def fixture_packets(rows, securities, priced):
    """Берет неизмененные количества и лимиты тестовых пакетов"""
    books = {book: {} for book in BOOKS}
    for row in rows:
        book, security = row["model"], row["security_id"]
        key = book, security
        held, change = int(row["held"]), int(row["change"])
        limit = int(row["limit_cents"]) if row["limit_cents"] else None
        require(security in securities and security not in books[book]
                and held >= 0 and held + change >= 0 and (limit is not None) == bool(change)
                and (security in priced or not (held or change)), f"Неполная позиция {key}")
        books[book][security] = Packet(security, held, change, limit)
    require(sum(len(book) for book in books.values()) == 59, "Ожидаются 59 ключей пакета")
    return books


def fixture_rights(book, policy, packets, old, rates):
    """Подставляет денежные результаты из закрепленного теста прав"""
    require(policy in POLICIES, f"FE: в этом тесте доступен только перенос или сохранение, режим {policy}")
    entering = [r for r in old if r["model"] == book]
    fe = [r for r in entering if r["non_session"] == "YES"]
    require(len(entering) == 6 and len(fe) == 1 and fe[0]["security_id"] == "CUSIP.337932107",
            f"Состав старых прав и FE {book}")
    old_amount = sum(int(r["amount_micro"]) for r in entering)
    paid = int(fe[0]["amount_micro"]) if policy == "PLAN_CLOSE" else 0
    earned = sum(rate * packets[key].held for key, rate in rates.items() if key in packets)
    return {
        "old_micro": old_amount, "earned_micro": earned, "paid_micro": paid,
        "open_micro": old_amount + earned - paid,
        "open_count": len(entering) + len(rates) - (policy == "PLAN_CLOSE"),
    }


@dataclass(frozen=True)
class Fill:
    held: int = 0
    shares: int = 0
    trade_cents: int = 0
    mark_cents: int = 0

    @property
    def close_shares(self):
        return self.held + self.shares

    @property
    def buy_nominal(self):
        return max(self.shares, 0) * self.trade_cents * CENT

    @property
    def sale_nominal(self):
        return max(-self.shares, 0) * self.trade_cents * CENT

    @property
    def buy_fee(self):
        return max(self.shares, 0) * self.trade_cents * 3

    @property
    def sale_fee(self):
        return max(-self.shares, 0) * self.trade_cents * 3

    @property
    def equity(self):
        return self.close_shares * self.mark_cents * CENT


def fixture_positions(packets, trades, marks):
    """Подставляет денежные значения исполнений без движка"""
    details = {}
    for key, row in packets.items():
        price = trades.get(key, 0)
        mark = marks.get(key, 0)
        fill = row.change
        if fill and (price - row.limit) * fill > 0:
            fill = 0
        details[key] = Fill(row.held, fill, price, mark)
    parts = {
        "buy_micro": sum(r.buy_nominal + r.buy_fee for r in details.values()),
        "sales_micro": sum(r.sale_nominal - r.sale_fee for r in details.values()),
        "fees_micro": sum(r.buy_fee + r.sale_fee for r in details.values()),
        "equity_micro": sum(r.equity for r in details.values()),
    }
    return parts, details

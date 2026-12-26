"""Автономный учет позиций в одной искусственной сессии R54"""

import csv
from typing import NamedTuple, TypedDict


MODELS = ("H", "B", "M")
SCOPE = "SYNTHETIC_ONLY"
CENT = 10_000
FEE_UNIT = 3
BUY_UNIT = CENT + FEE_UNIT
SELL_UNIT = CENT - FEE_UNIT
# Общие строки трех книг закрепленного пакета R54, включая нулевые позиции
COMMON_PACKET_ISSUES = (
    "CUSIP.00206R102",
    "CUSIP.023608102",
    "CUSIP.233331107",
    "CUSIP.26441C204",
    "CUSIP.29364G103",
    "CUSIP.478160104",
    "CUSIP.494368103",
    "CUSIP.580135101",
    "CUSIP.61174X109",
    "CUSIP.65473P105",
    "CUSIP.704326107",
    "CUSIP.713448108",
    "CUSIP.74834L100",
    "CUSIP.760759100",
    "CUSIP.871829107",
    "CUSIP.92343V104",
    "CUSIP.92345Y106",
    "CUSIP.931142103",
    "CUSIP.94106L109",
)


class Packet(NamedTuple):
    held: int
    change: int
    limit: int | None
    required_exit: bool


class PositionResult(TypedDict):
    buy_micro: int
    sales_micro: int
    fees_micro: int
    equity_micro: int
    fills: int
    failed_exits: int
    holdings: dict[str, int]


def fixture_rows(folder, name, key_fields):
    try:
        with (folder / name).open(encoding="utf-8", newline="") as stream:
            reader = csv.DictReader(stream, strict=True)
            fields = reader.fieldnames or []
            if len(set(fields)) != len(fields) or not {*key_fields, "scope"} <= set(fields):
                raise ValueError(f"{name} неверный заголовок")
            rows = {}
            for row in reader:
                if None in row or None in row.values() or row.get("scope") != SCOPE:
                    raise ValueError(f"{name} неверная область или неполная строка {reader.line_num}")
                key = tuple(row[field] for field in key_fields)
                if not all(key) or key in rows:
                    raise ValueError(f"{name} пустой или повторный ключ {key}")
                rows[key] = row
            return rows
    except (OSError, UnicodeError, csv.Error) as error:
        raise ValueError(f"{name} отсутствует или некорректен") from error


def price_keys(folder):
    rows = fixture_rows(folder, "universe.csv", ("security_id",))
    if len(rows) != 24 or any(row["need_price"] not in ("YES", "NO") for row in rows.values()):
        raise ValueError("universe.csv другой состав запроса")
    priced = {sid for (sid,), row in rows.items() if row["need_price"] == "YES"}
    if len(priced) != 19:
        raise ValueError("universe.csv другой набор 19 цен")
    return priced, {sid for sid, in rows}


def load_book(folder, model):
    if model not in MODELS:
        raise ValueError(f"неподдерживаемая книга {model}")
    rows = fixture_rows(folder, "packets.csv", ("model", "security_id"))
    expected = {(name, sid) for name in MODELS for sid in COMMON_PACKET_ISSUES}
    expected.update((name, "CUSIP.337932107") for name in ("H", "M"))
    if rows.keys() != expected:
        missing = " ".join(f"{name},{sid}" for name, sid in sorted(expected - rows.keys()))
        unexpected = " ".join(f"{name},{sid}" for name, sid in sorted(rows.keys() - expected))
        raise ValueError(f"packets.csv отличается состав ключей, отсутствуют [{missing}], лишние [{unexpected}]")
    balances = fixture_rows(folder, "cash.csv", ("model",))
    if balances.keys() != {(name,) for name in MODELS}:
        raise ValueError("cash.csv другой состав книг")
    try:
        cash = int(balances[model,]["cash_micro"])
        reserve = int(balances[model,]["reserve_micro"])
        positions = {}
        for (name, sid), row in sorted(rows.items()):
            if name != model:
                continue
            held, change = int(row["held"]), int(row["change"])
            limit = int(row["limit_cents"]) if row["limit_cents"] else None
            flag = row["required_exit"]
            if (min(held, held + change) < 0 or flag not in ("YES", "NO")
                    or bool(change) != (limit is not None)
                    or (limit is not None and limit <= 0)
                    or (flag == "YES" and (held == 0 or change != -held))):
                raise ValueError(f"packets.csv некорректная позиция {model} {sid}")
            positions[sid] = Packet(held, change, limit, flag == "YES")
        requested = sum(BUY_UNIT * packet.change * packet.limit
                        for packet in positions.values() if packet.change > 0 and packet.limit is not None)
        if not positions or not 0 <= reserve == requested <= cash:
            raise ValueError(f"cash.csv резерв не сходится по {model}")
        return positions, cash, reserve
    except KeyError as error:
        raise ValueError(f"cash.csv или packets.csv отсутствует обязательное поле {error}") from error


def executed(packet, price):
    if packet.limit is None:
        return 0
    if packet.change > 0:
        return packet.change if price <= packet.limit else 0
    return packet.change if price >= packet.limit else 0


def positions(folder, model, trade_prices, marks) -> PositionResult:
    """Вернуть исполнения и оценку без изменений входов или счета"""
    try:
        expected, universe = price_keys(folder)
    except KeyError as error:
        raise ValueError(f"universe.csv отсутствует поле {error}") from error
    for prices, label in ((trade_prices, "trade_prices"), (marks, "marks")):
        if not isinstance(prices, dict) or prices.keys() != expected or any(
            type(cents) is not int or cents < 0 for cents in prices.values()
        ):
            raise ValueError(f"{label} требуется точный набор из 19 целых цен в центах")
    book, _, reserve = load_book(folder, model)
    buy, sales, fees, equity, fills, failed = 0, 0, 0, 0, 0, 0
    holdings = {}
    for sid, packet in book.items():
        if sid not in universe or ((packet.held or packet.change) and sid not in expected):
            raise ValueError(f"{model} UNKNOWN отсутствует оценка или ключ {sid}")
        price = trade_prices.get(sid, 0)
        fill = executed(packet, price)
        amount = packet.held + fill
        holdings[sid] = amount
        turnover = abs(fill) * price
        fees += FEE_UNIT * turnover
        if fill > 0:
            buy += BUY_UNIT * turnover
        elif fill < 0:
            sales += SELL_UNIT * turnover
        fills += int(fill != 0)
        failed += int(packet.required_exit and amount > 0)
        equity += amount * marks.get(sid, 0) * CENT
    if buy > reserve:
        raise ValueError(f"{model} покупки превышают резерв")
    return {
        "buy_micro": buy, "sales_micro": sales, "fees_micro": fees, "equity_micro": equity,
        "fills": fills, "failed_exits": failed, "holdings": holdings,
    }

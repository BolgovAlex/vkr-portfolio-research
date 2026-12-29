"""Статическая проверка резерва на R93 и изолированные примеры для M"""

from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path

from impact import analyze
from r97_sol1_evidence import (BUY_RATE, CENT, FEE_PER_CENT, MODELS, YEARS, Book, Packet, Refusal,
                               price_limit, read_book, require, shifted_price)


REVISION = "f62772e1ec45a7e602487dc694c29220471c9a5c"
ROUND = Path("research/hq_reviews/r97")
MANIFEST_SHA256 = "e2b4ed7355d80f4ac21f7b9370890667a86cf6680d915c03f102d154e5c288f5"
FEE = Fraction(FEE_PER_CENT, CENT)
USD_MICRO = 1_000_000
TARGET_MARK = "CUSIP.ZZ0000004"


def pinned(root: Path, relative: Path, expected: str) -> bytes:
    key = relative.as_posix()
    try:
        raw = (root / relative).read_bytes()
    except OSError:
        raise Refusal("UNKNOWN", key, "вход из описи недоступен") from None
    require(sha256(raw).hexdigest() == expected, key, "вход расходится с SHA-256 описи")
    return raw


def manifest(root: Path) -> dict:
    raw = pinned(root, ROUND / "sol_1.sha256", MANIFEST_SHA256)
    return {path: digest for digest, path in (line.split() for line in raw.decode("utf-8").splitlines())}


def unique_object(rows):
    result = dict(rows)
    if len(result) != len(rows):
        raise ValueError("повтор ключа в учебном входе")
    return result


def forbid_constant(value):
    raise ValueError(f"{value} вне формата учебных данных")


def load_control(root: Path, hashes: dict, year: str, model: str) -> tuple[dict, str, str]:
    path = ROUND / f"shared/{year}_{model}.json"
    key = path.as_posix()
    raw = pinned(root, path, hashes[key])
    try:
        return json.loads(raw, object_pairs_hook=unique_object, parse_constant=forbid_constant), key, hashes[key]
    except (ValueError, UnicodeError) as error:
        raise Refusal("STOP", key, f"неверный учебный JSON - {error}") from None


def buy_estimate(packet: Packet, override: dict[str, int] | None = None) -> dict:
    """Та же подача, сдвинутые цены и отдельный контроль лимита"""
    replacement = override or {}
    with_refusal = mechanically = forced_payment = unfilled_release = headroom = rejected = buy_orders = buy_qty = 0
    for order in packet.orders:
        qty = order["order_change"]
        if qty < 0:
            continue
        buy_orders += 1
        buy_qty += qty
        close = replacement.get(order["security_id"], order["close_cents"])
        price = shifted_price(close, qty)
        limit = order["limit_cents"]
        forced_payment += qty * price * BUY_RATE
        mechanically += order["filled"] * price * BUY_RATE
        if price <= limit:
            with_refusal += qty * price * BUY_RATE
            headroom += qty * (limit - price) * BUY_RATE
        else:
            rejected += 1
            unfilled_release += qty * limit * BUY_RATE
    slack = packet.buy_reserve - with_refusal
    require(0 <= slack <= packet.buy_reserve and slack == unfilled_release + headroom,
            f"{packet.signal}/{packet.date}", "статическая оценка нарушает денежную границу")
    return dict(buy_orders=buy_orders, buy_shares=buy_qty, shifted_payment_on_base_fills_micro=mechanically,
                shifted_payment_on_full_submission_micro=forced_payment, shifted_payment_with_limit_micro=with_refusal,
                shifted_slack_full_submission_micro=packet.buy_reserve - forced_payment, shifted_slack_with_limit_micro=slack,
                shifted_unfilled_release_micro=unfilled_release, shifted_price_headroom_micro=headroom, shifted_limit_refusals=rejected)


def packet_rows(book: Book) -> list[dict]:
    rows = []
    for packet in book.packets.values():
        day = book.days[packet.date]
        rows.append(dict(year=book.header.year, model=book.header.model, signal=packet.signal, date=packet.date,
                         cash_on_signal_micro=packet.cash, excluded_signal_payment_micro=packet.posted,
                         uncut_buy_reserve_micro=packet.raw_buy_reserve, reserve_micro=packet.buy_reserve,
                         cash_after_reserve_micro=packet.cash - packet.buy_reserve, buy_paid_c_micro=packet.buy_paid,
                         slack_c_micro=packet.buy_slack, c_unfilled_release_micro=packet.unfilled_release,
                         c_price_headroom_micro=packet.limit_headroom, paid_on_execution_day_micro=day["paid_micro"],
                         released_on_execution_day_micro=day["released_micro"],
                         sale_gross_c_micro=sum(-o["filled"] * o["price_cents"] * CENT for o in packet.orders if o["filled"] < 0),
                         **buy_estimate(packet)))
    return rows


def second_packet(book: Book) -> Packet:
    packets = list(book.packets.values())
    require(len(packets) >= 2, f"{book.header.year}/{book.header.model}", "нет второго подтвержденного пакета", "UNKNOWN")
    return packets[1]


def forced_refusal_probe(book: Book) -> dict:
    """Проверить два соседних закрытия одного выпуска в сохраненном пакете M"""
    packet = second_packet(book)
    order = next((row for row in packet.orders if row["security_id"] == TARGET_MARK and row["order_change"] > 0), None)
    require(order is not None, packet.signal, "нет выбранной покупки для пробы отказа", "UNKNOWN")
    limit = order["limit_cents"]
    allowed_close = limit * 1000 // 1001
    denied_close = allowed_close + 1
    at = buy_estimate(packet, {TARGET_MARK: allowed_close})
    beyond = buy_estimate(packet, {TARGET_MARK: denied_close})
    attempted_paid = order["order_change"] * shifted_price(denied_close, 1) * BUY_RATE
    return dict(year=book.header.year, model=book.header.model, signal=packet.signal, date=packet.date,
                security_id=TARGET_MARK, shares=order["order_change"], limit_cents=limit, last_allowed_close_cents=allowed_close,
                last_allowed_p_cents=shifted_price(allowed_close, 1), first_refused_close_cents=denied_close,
                first_refused_p_cents=shifted_price(denied_close, 1), order_reserve_micro=order["order_change"] * limit * BUY_RATE,
                hypothetical_overpayment_micro=attempted_paid - order["order_change"] * limit * BUY_RATE,
                at_limit_packet_slack_micro=at["shifted_slack_with_limit_micro"],
                after_refusal_packet_slack_micro=beyond["shifted_slack_with_limit_micro"],
                extra_released_by_refusal_micro=beyond["shifted_slack_with_limit_micro"] - at["shifted_slack_with_limit_micro"])


def isolated_m_first(path: dict) -> tuple[dict, int]:
    """Один фиксированный первый пакет, оценка позиции остается по C"""
    first = min(path["daily"], key=lambda row: row["date"])
    end = first["date"]
    base = dict(year=path["year"], model="M", synthetic=True, through=end, daily=[deepcopy(first)],
                lots=[deepcopy(row) for row in path["lots"] if row["date"] == end],
                orders=[deepcopy(row) for row in path["orders"] if row["date"] == end],
                claims=[deepcopy(row) for row in path["claims"] if row["origin"] == end])
    for claim in base["claims"]:
        if claim["pay_close"] is not None and claim["pay_close"] > end:
            claim["pay_close"] = None
    require(len(base["orders"]) == 1, end, "первый пример M требует одну покупку")
    changed = deepcopy(base)
    order = changed["orders"][0]
    qty = order["filled"]
    close, price = order["close_cents"], shifted_price(order["close_cents"], order["order_change"])
    require(qty > 0 and price <= order["limit_cents"], end, "в изолированной пробе полный лот за лимитом")
    difference = qty * (price - close) * BUY_RATE
    order.update(price_cents=price, fee_micro=qty * price * FEE_PER_CENT)
    daily = changed["daily"][0]
    daily.update(cash_micro=first["cash_micro"] - difference, nav_micro=first["nav_micro"] - difference,
                 gross_micro=qty * price * CENT, fees_micro=order["fee_micro"], slip_micro=qty * (price - close) * CENT)
    return analyze(base, changed), difference


def sign(value) -> int:
    return int(value > 0) - int(value < 0)


def m_fixed_face(book: Book, loss: int) -> list[dict]:
    """Перенос только первого денежного эффекта на замороженный второй сигнал"""
    packet = second_packet(book)
    lots = {sid: row for (_, day, sid), row in book.lots.items() if day == packet.date}
    positive = {sid: row for sid, row in lots.items() if row["target"] > 0}
    require(len(positive) == 4, packet.signal, "для пробы требуется доказанная грань из четырех потолков", "UNKNOWN")
    first = next(iter(lots.values()))
    nav = first["nav_micro"]
    z = Fraction(first["capital"]) * nav / 10
    equity = {sid: row["held"] * row["mark_cents"] * CENT for sid, row in lots.items()}
    outside = sum(value for sid, value in equity.items() if sid not in positive)
    require(10 * z + FEE * (outside + sum(abs(z - equity[s]) for s in positive)) == nav, packet.signal,
            "не сошлось уравнение сохраненной грани once/exact")
    signs = {sid: sign(z - equity[sid]) for sid in positive}
    rate = 10 + FEE * sum(signs.values())
    adjusted = z - loss / rate
    require(adjusted > 0 and all(sign(adjusted - equity[sid]) == side for sid, side in signs.items()), packet.signal,
            "денежный сдвиг пересекает границу знака на сохраненной грани", "UNKNOWN")
    counterfactual = {}
    prices = {}
    for sid, row in positive.items():
        mark = row["mark_cents"] * CENT
        require(z // mark == row["target"], f"{packet.signal}/{sid}", "сохраненная доля не дает принятый лот")
        counterfactual[sid] = adjusted // mark
        prices[sid] = mark
    desired = {sid: counterfactual.get(sid, 0) - row["held"] for sid, row in lots.items()}
    new_cash = packet.cash - loss
    require(new_cash >= 0, packet.signal, "денежный сдвиг превышает доступную кассу", "UNKNOWN")
    raw = sum(qty * price_limit(lots[sid]["mark_cents"], qty) * BUY_RATE for sid, qty in desired.items() if qty > 0)
    rows = []
    for sid, row in sorted(positive.items()):
        qty = desired[sid]
        sent = qty * new_cash // raw if qty > 0 and raw > new_cash else qty
        below = (z - row["target"] * prices[sid]) * rate
        rows.append(dict(year=book.header.year, model="M", signal=packet.signal, security_id=sid, mark_cents=row["mark_cents"],
                         held_shares=row["held"], base_target_shares=row["target"], conditional_target_shares=counterfactual[sid],
                         base_submitted_shares=row["submitted"], conditional_submitted_shares=sent,
                         base_continuous_shares_q=str(z / prices[sid]), conditional_continuous_shares_q=str(adjusted / prices[sid]),
                         nav_loss_to_touch_lower_q_micro=str(below), first_whole_micro_to_lower_lot=below.numerator // below.denominator + 1,
                         first_direct_cost_micro=loss, base_nav_micro=nav, conditional_nav_micro=nav-loss,
                         base_cash_micro=packet.cash, conditional_cash_micro=new_cash,
                         base_raw_reserve_micro=packet.raw_buy_reserve, conditional_raw_reserve_micro=raw))
    return rows

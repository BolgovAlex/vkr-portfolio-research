"""Прием закрепленного пакета и условные цены одного окна R27.

Хеши передаются вызывающей стороной из независимой фиксации. Функции не
подтверждают реальные сделки, полноту состояния или допуск сигнальной отметки.
"""

import csv
import hashlib
import io
import re
import types
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path


R26_ENGINE = "research/hq_reviews/r26/results/terra_a/engine.py"
R26_ENGINE_SHA = "2990a0aa84bdd4623ae3c520666b0a233efb364e12e786d53f73f2674b1a227b"
ARCHIVED_ORDER_SHAS = frozenset((
    "4fef2b61274b89144ba9ca199a13eb186873c739394f31117bb3e33739b60b53",
    "dbf96b73b58e0f718c20748c8437eec77664aa2057845d32fdc868dcd489af50",
    "b4bc91c00530c892f78bb179881ed15976acc4cdeb2c83125b59a875d4fca912",
))
ORDER_FIELDS = ("model", "signal", "execution", "security_id", "held_at_signal",
                "signed_order", "signal_mark_usd", "order_limit_usd")
PACKET_FIELDS = ("model", "signal", "execution", "order_count", "orders_sha256")
PRICE_REQUIRED = ("signal", "date", "security_id", "source_rows", "source_status",
                  "source_close_usd", "share_factor_from_anchor", "cash_failure",
                  "basis_failure", "unit", "admissible", "admissible_close_usd", "reason")
HEX256 = re.compile(r"[0-9a-f]{64}\Z")
_TOKEN = object()


class Stop(ValueError):
    """Нарушение контракта с известным ключом и зависимым действием."""

    def __init__(self, reason, *, key=None, action=""):
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action
        super().__init__(self.reason)


def _with_context(error, *, key=None, action=""):
    combined = dict(key or {})
    combined.update(getattr(error, "key", {}))
    return Stop(getattr(error, "reason", str(error)), key=combined,
                action=getattr(error, "action", "") or action)


def _r22_details(error):
    """Восстановить известный ключ из цепочки исключений R26/R22."""
    current = error
    fallback = str(error)
    while current is not None:
        details = current.args[0] if current.args else None
        if isinstance(details, tuple) and details and isinstance(details[0], str):
            reason = details[0]
            key = {}
            if (len(details) >= 3 and isinstance(details[1], tuple)
                    and isinstance(details[2], tuple)):
                for name, value in zip(details[1], details[2]):
                    if name in ("model", "signal", "execution", "security_id", "date") and value:
                        key[name] = value
            elif len(details) >= 2 and isinstance(details[1], tuple):
                values = details[1]
                if len(values) in (3, 4):
                    key = dict(zip(ORDER_FIELDS[:len(values)], values))
            return reason, key
        if isinstance(current, ValueError) and str(current):
            fallback = str(current)
        current = current.__cause__
    return fallback, {}


def _checked(raw, expected, label):
    if (not isinstance(raw, bytes) or not isinstance(expected, str)
            or not HEX256.fullmatch(expected)
            or hashlib.sha256(raw).hexdigest() != expected):
        raise Stop(f"{label}: SHA mismatch or missing trusted SHA",
                   action=f"verify_{label.replace(' ', '_')}_sha")
    return raw


def _csv(raw, required, label, *, exact=False):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        names = reader.fieldnames or []
        if (len(names) != len(set(names)) or not set(required).issubset(names)
                or (exact and tuple(names) != tuple(required))):
            raise Stop(f"{label}: invalid header")
        rows = list(reader)
        if any(None in row or any(value is None for value in row.values()) for row in rows):
            raise Stop(f"{label}: malformed row")
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop(f"{label}: malformed CSV") from error


def _iso(value, label):
    try:
        parsed = date.fromisoformat(value)
        if parsed.isoformat() != value:
            raise ValueError("noncanonical")
        return parsed
    except (TypeError, ValueError) as error:
        raise Stop(f"{label}: invalid date") from error


def _engine(root):
    path = Path(root) / R26_ENGINE
    try:
        source = path.read_bytes()
    except OSError as error:
        raise Stop("R26 engine unavailable") from error
    _checked(source, R26_ENGINE_SHA, "R26 engine")
    module = types.ModuleType("r27_trusted_r26_terra_a")
    exec(compile(source, str(path), "exec"), module.__dict__)
    return module


def _legacy_mark(text):
    """Точное числовое представление без изменения остальных строк заявки."""
    if not isinstance(text, str) or not text or text != text.strip():
        raise Stop("legacy signal mark: missing or padded")
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise Stop("legacy signal mark: invalid") from error
    if not value.is_finite() or value <= 0:
        raise Stop("legacy signal mark: nonpositive or nonfinite")
    result = format(value, "f")
    return result.rstrip("0").rstrip(".") if "." in result else result


def _window_prices(raw, signal):
    """Разобрать значения только нужного сигнала, не значения будущих окон."""
    reader = io.BytesIO(raw)
    header = reader.readline()
    if not header:
        raise Stop("prices: missing header")
    selected = [header]
    previous = ""
    for line in reader:
        first, separator, _ = line.partition(b",")
        try:
            current = first.decode("ascii")
            _iso(current, "price signal")
        except (UnicodeError, Stop) as error:
            raise Stop("prices: invalid signal column") from error
        if not separator or current < previous:
            raise Stop("prices: source not sorted by signal")
        previous = current
        if current == signal:
            selected.append(line)
    # Поле signal должно быть первым - иначе фильтр сам был бы недостоверен
    rows = _csv(b"".join(selected), PRICE_REQUIRED, "prices")
    try:
        first_name = next(csv.reader(io.StringIO(header.decode("utf-8-sig"))))[0]
    except (UnicodeError, csv.Error, StopIteration, IndexError) as error:
        raise Stop("prices: invalid header") from error
    if first_name != "signal":
        raise Stop("prices: signal must be the first column")
    return rows


class VerifiedPacket:
    """Неизменяемый результат проверки фиксации, R22 и всех подач.

    Защита от случайного изменения, не песочница от произвольного Python-кода.
    """

    __slots__ = ("_engine", "_orders", "_packets", "orders_sha256",
                 "manifest_sha256", "legacy", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("verified packet is immutable")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("verified packet is immutable")
        object.__delattr__(self, name)

    def __init__(self, token, engine, orders, packets, orders_sha, manifest_sha, legacy):
        if token is not _TOKEN:
            raise Stop("packet was not verified")
        self._engine = engine
        self._orders = tuple(tuple(row[name] for name in ORDER_FIELDS) for row in orders)
        self._packets = tuple(tuple(row[name] for name in PACKET_FIELDS) for row in packets)
        self.orders_sha256 = orders_sha
        self.manifest_sha256 = manifest_sha
        self.legacy = legacy
        self._sealed = True

    @property
    def orders(self):
        return [dict(zip(ORDER_FIELDS, row)) for row in self._orders]

    @property
    def packets(self):
        return [dict(zip(PACKET_FIELDS, row)) for row in self._packets]


def prepare(root, order_bytes, trusted_orders_sha, manifest_bytes, trusted_manifest_sha,
            *, legacy=False, signal_filter=None, trusted_legacy_sha256=()):
    """Зафиксировать полные байты, затем сверить нормализованный legacy с R22.

    signal_filter допустим только для архивного префикса, когда исходный
    файл подач содержит и следующий сигнал, а независимая опись - только первый.
    Нормализация нового пакета и самоутверждение его хеша не допускаются.
    SHA известных архивов закреплены здесь, внешний набор - отдельное
    утверждение вызывающей стороны о происхождении искусственного архива.
    """
    if type(legacy) is not bool:
        raise Stop("legacy flag must be bool")
    if signal_filter is not None:
        if not legacy:
            raise Stop("signal_filter is only available for legacy prefix")
        _iso(signal_filter, "prefix signal")
    _checked(order_bytes, trusted_orders_sha, "orders")
    _checked(manifest_bytes, trusted_manifest_sha, "packet manifest")
    if legacy:
        if isinstance(trusted_legacy_sha256, (str, bytes)):
            raise Stop("legacy source trust must be an independent collection")
        try:
            trusted_legacy = (trusted_orders_sha in ARCHIVED_ORDER_SHAS
                              or trusted_orders_sha in trusted_legacy_sha256)
        except TypeError as error:
            raise Stop("invalid legacy source trust") from error
        if not trusted_legacy:
            raise Stop("legacy source not independently admitted")
    engine = _engine(root)
    orders = _csv(order_bytes, ORDER_FIELDS, "orders", exact=True)
    packets = _csv(manifest_bytes, PACKET_FIELDS, "packet manifest", exact=True)
    if signal_filter is not None:
        if not packets or any(row["signal"] != signal_filter for row in packets):
            raise Stop("prefix manifest covers different signals")
        orders = [row for row in orders if row["signal"] == signal_filter]
    if legacy:
        normalized = []
        for row in orders:
            try:
                normalized.append(dict(row, signal_mark_usd=_legacy_mark(row["signal_mark_usd"])))
            except Stop as error:
                key = {name: row[name] for name in ORDER_FIELDS[:4] if row.get(name)}
                raise _with_context(error, key=key, action="normalize_legacy_mark") from error
        orders = normalized
    for row in orders:
        try:
            int(row["signed_order"])
        except (ValueError, TypeError) as error:
            key = {name: row[name] for name in ORDER_FIELDS[:4] if row.get(name)}
            raise Stop("invalid signed_order", key=key, action="verify_packet_manifest") from error
    for row in packets:
        key = {name: row[name] for name in ORDER_FIELDS[:3] if row.get(name)}
        try:
            signal = _iso(row["signal"], "packet signal")
            execution = _iso(row["execution"], "packet execution")
        except Stop as error:
            raise _with_context(error, key=key, action="verify_packet_manifest") from error
        if not (date(2019, 12, 31) <= signal <= date(2020, 12, 30)
                and signal < execution <= date(2020, 12, 30)):
            raise Stop("packet date outside allowed development period", key=key,
                       action="verify_packet_manifest")
    try:
        engine.verify_packets(root, manifest_bytes, trusted_manifest_sha, orders)
    except ValueError as error:
        reason, key = _r22_details(error)
        raise Stop(f"R22 packet verification failed: {reason}", key=key,
                   action="verify_packet_manifest") from error
    return VerifiedPacket(_TOKEN, engine, orders, packets, trusted_orders_sha,
                          trusted_manifest_sha, legacy)


def _index(rows, fields, label, signal):
    result = {}
    for row in rows:
        if not isinstance(row, dict):
            raise Stop(f"{label}: invalid row", key={"signal": signal}, action=f"index_{label}")
        key = tuple(row.get(field) for field in fields)
        details = {"signal": signal}
        details.update({name: row[name] for name in fields if row.get(name)})
        if any(not isinstance(value, str) or not value or value != value.strip() for value in key):
            raise Stop(f"{label}: incomplete key", key=details, action=f"index_{label}")
        if row.get("signal") != signal:
            raise Stop(f"{label}: different signal, expected {signal}", key=details,
                       action=f"index_{label}")
        if key in result:
            raise Stop(f"{label}: duplicate key {key}", key=details, action=f"index_{label}")
        result[key] = row
    return result


class Window:
    """Только выбранный сигнал, его торговые сессии и заранее проверенный пакет."""

    def __init__(self, token, packet, signal, dates, prices):
        if token is not _TOKEN:
            raise Stop("window was not verified")
        self._packet = packet
        self.signal = signal
        self.sessions = tuple(dates)
        self._book = packet._engine.PriceBook(prices)

    def quote(self, day, security_id):
        key = {"signal": self.signal, "date": day, "security_id": security_id}
        if day not in self.sessions:
            raise Stop(f"price date outside window: {(self.signal, day, security_id)}",
                       key=key, action="quote_price")
        answer = self._book.quote(self.signal, day, security_id)
        answer["action"] = "quote_price"
        return answer

    def fills(self, holdings_rows, marks_rows, *, inventory_complete=False, mark_verified=False):
        if type(inventory_complete) is not bool or type(mark_verified) is not bool:
            raise Stop("inventory and mark attestations must be bool",
                       key={"signal": self.signal}, action="execute_order")
        holdings = _index(holdings_rows, ("model", "signal", "security_id"), "holdings", self.signal)
        marks = _index(marks_rows, ("signal", "security_id"), "marks", self.signal)
        result = []
        for order in self._packet.orders:
            if order["signal"] != self.signal:
                continue
            holding = holdings.get((order["model"], self.signal, order["security_id"]))
            mark = marks.get((self.signal, order["security_id"]))
            quote = self.quote(order["execution"], order["security_id"])
            key = {name: order[name] for name in ORDER_FIELDS[:4]}
            if quote["status"] == "STOP":
                raise Stop(f"invalid execution price: {quote['reason']}", key=key,
                           action="execute_order")
            try:
                answer = self._packet._engine.execute_order(
                    order, holding, mark, self.sessions[0], quote,
                    inventory_complete=inventory_complete, mark_verified=mark_verified)
            except ValueError as error:
                raise Stop(f"execution {tuple(key.values())}: {error}", key=key,
                           action="execute_order") from error
            if quote["status"] == "UNKNOWN" and answer["status"] == "UNKNOWN":
                answer["reason"] += f";PRICE_SOURCE:{quote['reason']}"
            answer["action"] = "execute_order"
            result.append(answer)
        return result


def open_window(packet, signal, session_bytes, trusted_sessions_sha, price_bytes, trusted_prices_sha):
    """Проверить календарь и цены после приема пакета, выделить одно окно."""
    context = {"signal": signal} if signal else {}
    if not isinstance(packet, VerifiedPacket):
        raise Stop("window requires a verified packet", key=context, action="open_window")
    try:
        signal_day = _iso(signal, "window signal")
    except Stop as error:
        raise _with_context(error, key=context, action="open_window") from error
    packages = [row for row in packet.packets if row["signal"] == signal]
    if not packages:
        raise Stop("signal absent from verified packet", key=context, action="open_window")
    if len(packages) == 1:
        context["model"] = packages[0]["model"]
    executions = {row["execution"] for row in packages}
    if len(executions) != 1:
        raise Stop("different execution sessions in the same window", key=context,
                   action="open_window_calendar")
    context["execution"] = next(iter(executions))
    try:
        _checked(session_bytes, trusted_sessions_sha, "sessions")
        calendar = _csv(session_bytes, ("signal", "date"), "sessions", exact=True)
        days = [row["date"] for row in calendar if row["signal"] == signal]
        if not days:
            raise Stop("sessions missing for signal")
        parsed = [_iso(day, "session") for day in days]
        if (len(set(days)) != len(days) or parsed != sorted(parsed)
                or any(day <= signal_day or day > date(2020, 12, 30) for day in parsed)):
            raise Stop("invalid window sessions")
        if days[0] != context["execution"]:
            raise Stop("execution is not the first session")
    except Stop as error:
        raise _with_context(error, key=context, action="open_window_calendar") from error
    try:
        _checked(price_bytes, trusted_prices_sha, "prices")
        prices = _window_prices(price_bytes, signal)
    except Stop as error:
        raise _with_context(error, key=context, action="load_window_prices") from error
    seen = set()
    for row in prices:
        key = (row["signal"], row["date"], row["security_id"])
        if (any(not isinstance(item, str) or not item or item != item.strip() for item in key)
                or row["date"] not in days or key in seen):
            details = {name: value for name, value in zip(("signal", "date", "security_id"), key) if value}
            raise Stop(f"invalid or duplicate window price key: {key}", key=details,
                       action="load_window_prices")
        seen.add(key)
    return Window(_TOKEN, packet, signal, days, prices)

"""Доступ к сигналу и одной сессии проверенного пакета R29

Координатор отдельно фиксирует commitment каждого пути и подтверждает
независимое происхождение состава, SHA одинаковых значений историю не доказывает
"""

import csv
import hashlib
import importlib.util
import io
import json
import re
import sys
import threading
import types
from datetime import date
from pathlib import Path
from types import MappingProxyType


def _load_prices():
    """Загрузить модуль роли по пути и хешу содержимого без общего имени prices"""
    path = Path(__file__).resolve().with_name("prices.py")
    source = path.read_bytes()
    path_sha = hashlib.sha256(str(path).encode("utf-8")).hexdigest()
    source_sha = hashlib.sha256(source).hexdigest()
    name = "_vkr_r29_terra_a_prices_" + path_sha + "_" + source_sha
    registry_name = "_vkr_r29_terra_a_prices_loader_v1"
    candidate = types.ModuleType(registry_name)
    candidate.lock = threading.RLock()
    registry = sys.modules.setdefault(registry_name, candidate)
    if not isinstance(registry, types.ModuleType) or not hasattr(registry, "lock"):
        raise ImportError("R29 prices loader registry conflict")
    with registry.lock:
        module = sys.modules.get(name)
        if module is not None:
            if (not isinstance(module, types.ModuleType) or Path(module.__file__).resolve() != path
                    or getattr(module, "_vkr_source_sha256", None) != source_sha):
                raise ImportError("R29 prices module cache conflict")
        else:
            spec = importlib.util.spec_from_file_location(name, path)
            if spec is None or spec.loader is None:
                raise ImportError("R29 prices module unavailable")
            module = importlib.util.module_from_spec(spec)
            sys.modules[name] = module
            try:
                # Исполняется именно проверенное содержимое, без старого pyc
                exec(compile(source, str(path), "exec"), module.__dict__)
                module._vkr_source_sha256 = source_sha
            except BaseException:
                sys.modules.pop(name, None)
                raise
    return module, path, source_sha


prices, _PRICES_PATH, _PRICES_SOURCE_SHA256 = _load_prices()


QUOTE_PATH = "research/hq_reviews/r28/results/terra_a/quote.py"
QUOTE_SHA256 = "8eeb37f473d3dd5ad2d3b0fc2ecf0b289eee371e5ed622dcf63e4a175d2cc409"
SLOT_FIELDS = ("slot", "path", "model", "signal", "execution", "end", "sessions",
               "method", "previous_slot", "forecast_sha256", "representations", "authorization")
HOLDINGS_FIELDS = ("model", "signal", "security_id", "held_shares")
HEX256 = re.compile(r"[0-9a-f]{64}\Z")
NATURAL = re.compile(r"(?:0|[1-9][0-9]*)\Z")
_QUOTES = {}
_TOKEN = object()


class Stop(ValueError):
    """Остановка с известным ключом и действием"""

    def __init__(self, reason, *, key=None, action=""):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _sha(raw):
    return hashlib.sha256(raw).hexdigest()


def _checked(raw, expected, label, *, key=None):
    if (not isinstance(raw, bytes) or not isinstance(expected, str)
            or not HEX256.fullmatch(expected) or _sha(raw) != expected):
        raise Stop(label + ": SHA mismatch or missing trusted SHA", key=key, action="verify_" + label)


def _table(raw, fields, label):
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        if tuple(reader.fieldnames or ()) != tuple(fields):
            raise Stop(label + ": invalid header", action="read_" + label)
        rows = list(reader)
        if any(None in row or any(not isinstance(value, str) for value in row.values()) for row in rows):
            raise Stop(label + ": malformed row", action="read_" + label)
        return rows
    except (UnicodeError, csv.Error) as error:
        raise Stop(label + ": malformed CSV", action="read_" + label) from error


def _day_prices(raw, signal, day):
    """Выделить одну дату из проверенного снимка, не передавая соседние цены"""
    try:
        reader = csv.DictReader(io.StringIO(raw.decode("utf-8-sig"), newline=""), strict=True)
        fields = reader.fieldnames or []
        if (not fields or fields[0] != "signal" or "date" not in fields
                or len(fields) != len(set(fields))):
            raise Stop("prices: invalid header", key={"signal": signal, "date": day}, action="select_day")
        buffer = io.StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=fields, lineterminator="\n")
        writer.writeheader()
        for row in reader:
            if None in row or any(not isinstance(value, str) for value in row.values()):
                raise Stop("prices: malformed row", key={"signal": signal, "date": day}, action="select_day")
            if row["signal"] == signal and row["date"] == day:
                writer.writerow(row)
        return buffer.getvalue().encode("utf-8")
    except (UnicodeError, csv.Error) as error:
        raise Stop("prices: malformed CSV", key={"signal": signal, "date": day}, action="select_day") from error


def _day(value, *, key=None, action="verify_date"):
    try:
        if not isinstance(value, str) or date.fromisoformat(value).isoformat() != value:
            raise ValueError("noncanonical date")
        return date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise Stop("invalid date", key=key, action=action) from error


def _key(row):
    return {name: row[name] for name in ("path", "model", "signal", "execution", "security_id", "date")
            if isinstance(row, dict) and row.get(name)}


def _wrap(error, *, key=None, action):
    context = dict(key or {})
    context.update(getattr(error, "key", {}))
    return Stop(getattr(error, "reason", str(error)), key=context,
                action=getattr(error, "action", "") or action)


def _quote(root):
    root = Path(root).resolve()
    try:
        raw = (root / QUOTE_PATH).read_bytes()
    except OSError as error:
        raise Stop("R28 quote module unavailable", action="verify_quote_module") from error
    _checked(raw, QUOTE_SHA256, "quote_module")
    name = str(root)
    if name not in _QUOTES:
        module = types.ModuleType("r29_pinned_r28_terra_a")
        exec(compile(raw, QUOTE_PATH, "exec"), module.__dict__)
        _QUOTES[name] = module
    return _QUOTES[name]


def holdings_commitment(path, model, signal, complete, holdings_sha256):
    """Вычислить проверяемый формат фиксации полного состояния без утверждения доверия"""
    if (path not in ("nominal", "zero") or model not in ("H", "B", "M")
            or complete != "1" or not isinstance(holdings_sha256, str)
            or not HEX256.fullmatch(holdings_sha256)):
        raise Stop("invalid holdings commitment fields", key={"path": path, "model": model, "signal": signal},
                   action="verify_holdings_commitment")
    _day(signal, key={"path": path, "model": model}, action="verify_holdings_commitment")
    payload = json.dumps([path, model, signal, complete, holdings_sha256],
                         ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return _sha(payload)


def packet_commitment(path, model, signal, execution, orders_sha256, packets_sha256):
    """Вычислить привязку пакета к пути без утверждения независимого происхождения"""
    key = dict(path=path, model=model, signal=signal, execution=execution)
    if (path not in ("nominal", "zero") or model not in ("H", "B", "M")
            or not isinstance(orders_sha256, str) or not HEX256.fullmatch(orders_sha256)
            or not isinstance(packets_sha256, str) or not HEX256.fullmatch(packets_sha256)):
        raise Stop("invalid packet commitment fields", key=key, action="verify_packet_commitment")
    first = _day(signal, key=key, action="verify_packet_commitment")
    second = _day(execution, key=key, action="verify_packet_commitment")
    if not (date(2019, 12, 31) <= first < second <= date(2020, 12, 30)):
        raise Stop("packet dates outside development period", key=key, action="verify_packet_commitment")
    payload = json.dumps([path, model, signal, execution, orders_sha256, packets_sha256],
                         ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return _sha(payload)


class Prepared:
    """Один закрепленный пакет, принадлежащий конкретному экземпляру доступа"""

    __slots__ = ("_owner", "_slot", "_packet", "commitment_sha256", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("prepared packet is immutable", action="prepare")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("prepared packet is immutable", action="prepare")
        object.__delattr__(self, name)

    def __init__(self, token, owner, slot, packet, commitment_sha256):
        if token is not _TOKEN:
            raise Stop("packet was not prepared", action="prepare")
        self._owner = owner
        self._slot = tuple(slot[name] for name in SLOT_FIELDS)
        self._packet = packet
        self.commitment_sha256 = commitment_sha256
        self._sealed = True


class Access:
    """Привязать независимые хеши пути, расписания и календаря к одной книге"""

    __slots__ = ("_root", "_dataset", "_trusted_dataset", "_slots", "_sessions", "_session_bytes",
                 "_sessions_sha", "_conditions_bytes", "_conditions_sha", "_marks", "_quote", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("access is immutable", action="verify_access")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("access is immutable", action="verify_access")
        object.__delattr__(self, name)

    def __init__(self, root, dataset, trusted_dataset_commitment, slots_bytes, trusted_slots_sha,
                 sessions_bytes, trusted_sessions_sha, conditions_bytes, trusted_conditions_sha):
        self._root = Path(root).resolve()
        self._dataset = dataset
        self._trusted_dataset = trusted_dataset_commitment
        self._check_dataset()
        _checked(slots_bytes, trusted_slots_sha, "slots")
        slots = _table(slots_bytes, SLOT_FIELDS, "slots")
        index = {}
        seen_keys = set()
        for row in slots:
            key = _key(row)
            slot_id = row["slot"]
            identity = (row["path"], row["model"], row["signal"])
            if (not NATURAL.fullmatch(slot_id) or slot_id == "0" or slot_id in index
                    or identity in seen_keys or row["path"] not in ("nominal", "zero")
                    or row["model"] not in ("H", "B", "M") or row["authorization"] != "NOT_GRANTED"):
                raise Stop("invalid or duplicate schedule slot", key=key, action="verify_slots")
            signal = _day(row["signal"], key=key, action="verify_slots")
            execution = _day(row["execution"], key=key, action="verify_slots")
            end = _day(row["end"], key=key, action="verify_slots")
            if not (date(2019, 12, 31) <= signal < execution <= end <= date(2020, 12, 30)):
                raise Stop("slot outside development period", key=key, action="verify_slots")
            if not NATURAL.fullmatch(row["sessions"]) or row["sessions"] == "0":
                raise Stop("invalid session count", key=key, action="verify_slots")
            index[slot_id] = tuple(row[name] for name in SLOT_FIELDS)
            seen_keys.add(identity)
        self._slots = MappingProxyType(index)
        _checked(sessions_bytes, trusted_sessions_sha, "sessions")
        calendar = _table(sessions_bytes, ("signal", "date"), "sessions")
        dates = {}
        for row in calendar:
            signal, day = row["signal"], row["date"]
            key = _key(row)
            first = _day(signal, key=key, action="verify_sessions")
            second = _day(day, key=key, action="verify_sessions")
            if not (date(2019, 12, 31) <= first < second <= date(2020, 12, 30)):
                raise Stop("calendar outside development period", key=key, action="verify_sessions")
            dates.setdefault(signal, []).append(day)
        for signal, days in dates.items():
            if sorted(days) != days or len(set(days)) != len(days):
                raise Stop("calendar has duplicate or unordered sessions", key={"signal": signal}, action="verify_sessions")
        self._sessions = MappingProxyType({signal: tuple(days) for signal, days in dates.items()})
        self._session_bytes, self._sessions_sha = sessions_bytes, trusted_sessions_sha
        _checked(conditions_bytes, trusted_conditions_sha, "conditions")
        self._conditions_bytes, self._conditions_sha = conditions_bytes, trusted_conditions_sha
        marks = self._mark_index()
        self._marks = MappingProxyType(marks)
        self._quote = _quote(self._root)
        self._sealed = True

    def _check_dataset(self, *, closes=False):
        try:
            current = _sha(_PRICES_PATH.read_bytes())
        except OSError as error:
            raise Stop("R29 prices module unavailable", action="verify_prices_module") from error
        if current != _PRICES_SOURCE_SHA256:
            raise Stop("R29 prices module changed after import", action="verify_prices_module")
        if not isinstance(self._dataset, prices.Dataset):
            raise Stop("dataset was not built by access.prices", action="verify_dataset")
        receipt = self._dataset.receipt
        try:
            fixed = (receipt["schema"] == prices.SCHEMA and receipt["path"] == self._dataset.path
                     and receipt["path"] in ("nominal", "zero") and receipt["adjustment_bps"] == "0"
                     and receipt["multiplier"] == "1" and receipt["marks_source_sha256"] == prices.MARKS_SHA256
                     and receipt["closes_source_sha256"] == prices.CLOSES_SHA256)
            digest = prices.commitment(receipt)
        except (ValueError, KeyError, TypeError) as error:
            raise _wrap(error, action="verify_dataset") from error
        if (not fixed or not isinstance(self._trusted_dataset, str)
                or not HEX256.fullmatch(self._trusted_dataset) or digest != self._trusted_dataset
                or receipt.get("commitment_sha256") != self._trusted_dataset):
            raise Stop("dataset path or independent commitment mismatch", action="verify_dataset")
        _checked(self._dataset.marks_bytes, receipt["marks_sha256"], "dataset_marks")
        if closes:
            _checked(self._dataset.closes_bytes, receipt["closes_sha256"], "dataset_closes")
        return receipt

    def _mark_index(self):
        try:
            reader = csv.DictReader(io.StringIO(self._dataset.marks_bytes.decode("utf-8-sig"), newline=""), strict=True)
            fields = reader.fieldnames or []
            if len(fields) != len(set(fields)) or not set(prices.MARK_FIELDS).issubset(fields):
                raise Stop("marks: invalid header", action="verify_marks")
            index = {}
            for row in reader:
                key = (row.get("signal"), row.get("security_id"))
                if (None in row or any(not isinstance(value, str) for value in row.values())
                        or any(not value or value != value.strip() for value in key) or key in index):
                    raise Stop("marks: incomplete or duplicate key", key=_key(row), action="verify_marks")
                index[key] = MappingProxyType(row)
            return index
        except (UnicodeError, csv.Error) as error:
            raise Stop("marks: malformed CSV", action="verify_marks") from error

    def _slot(self, slot):
        try:
            self._check_dataset()
        except ValueError as error:
            raise _wrap(error, key=_key(slot), action="verify_dataset") from error
        if not isinstance(slot, dict) or set(slot) != set(SLOT_FIELDS):
            raise Stop("slot does not have exact fields", key=_key(slot), action="verify_slot")
        if any(not isinstance(slot[name], str) for name in SLOT_FIELDS):
            raise Stop("slot has non-string field", key=_key(slot), action="verify_slot")
        expected = self._slots.get(slot["slot"])
        if expected is None or tuple(slot[name] for name in SLOT_FIELDS) != expected:
            raise Stop("slot differs from pinned schedule", key=_key(slot), action="verify_slot")
        if slot["path"] != self._dataset.path:
            raise Stop("slot and dataset paths differ", key=_key(slot), action="verify_slot")
        days = self._sessions.get(slot["signal"], ())
        if (not days or days[0] != slot["execution"] or days[-1] != slot["end"]
                or len(days) != int(slot["sessions"])):
            raise Stop("slot and calendar differ", key=_key(slot), action="verify_slot_calendar")
        return dict(zip(SLOT_FIELDS, expected))

    def mark(self, slot, security_id):
        """Дать доступную сигнальную отметку до проверки будущей заявки"""
        slot = self._slot(slot)
        key = _key(slot)
        if not isinstance(security_id, str) or not security_id or security_id != security_id.strip():
            raise Stop("invalid security key", key=key, action="signal_mark")
        key["security_id"] = security_id
        row = self._marks.get((slot["signal"], security_id))
        answer = dict(key, authorization="NOT_GRANTED", status="UNKNOWN", mark_usd="", reason="SOURCE_MARK_MISSING")
        if row is None:
            return answer
        if row["next_session"] != slot["execution"] or row.get("source_next_session", "") != slot["execution"]:
            raise Stop("mark and slot calendars differ", key=key, action="signal_mark")
        for name in ("active", "signal_at_utc", "next_session", "source_next_session", "admission",
                     "nominal_mark_admitted", "mark_status"):
            answer[name] = row.get(name, "")
        if row["nominal_mark_admitted"] == "1":
            answer.update(status="CONDITIONAL", mark_usd=row["mark_usd"], reason="CONDITIONAL_NOMINAL_MARK")
        else:
            answer["reason"] = row["mark_status"] or "SOURCE_MARK_NOT_ADMITTED"
        return answer

    def prepare(self, slot, orders_bytes, trusted_orders_sha, packets_bytes, trusted_packets_sha,
                trusted_packet_commitment):
        """Проверить все подачи до открытия цен последующих сессий"""
        slot = self._slot(slot)
        key = _key(slot)
        _checked(orders_bytes, trusted_orders_sha, "orders", key=key)
        _checked(packets_bytes, trusted_packets_sha, "packets", key=key)
        actual = packet_commitment(slot["path"], slot["model"], slot["signal"], slot["execution"],
                                   trusted_orders_sha, trusted_packets_sha)
        if (not isinstance(trusted_packet_commitment, str)
                or not HEX256.fullmatch(trusted_packet_commitment) or actual != trusted_packet_commitment):
            raise Stop("independent packet commitment mismatch", key=key, action="verify_packet_commitment")
        try:
            packet = self._quote.bridge(self._root).prepare(
                self._root, orders_bytes, trusted_orders_sha, packets_bytes, trusted_packets_sha, legacy=False)
        except ValueError as error:
            raise _wrap(error, key=_key(slot), action="prepare") from error
        packets = packet.packets
        required = (slot["model"], slot["signal"], slot["execution"])
        if len(packets) != 1 or tuple(packets[0][name] for name in ("model", "signal", "execution")) != required:
            raise Stop("exactly one matching packet required", key=_key(slot), action="prepare")
        if any(tuple(row[name] for name in ("model", "signal", "execution")) != required for row in packet.orders):
            raise Stop("orders mix books or signals", key=_key(slot), action="prepare")
        return Prepared(_TOKEN, self, slot, packet, trusted_packet_commitment)

    def open_day(self, prepared, day):
        """Открыть только одну сессию после фиксации полного пакета"""
        if not isinstance(prepared, Prepared) or prepared._owner is not self:
            raise Stop("prepared packet belongs to another access", action="open_day")
        slot = self._slot(dict(zip(SLOT_FIELDS, prepared._slot)))
        key = dict(_key(slot), date=day)
        expected = packet_commitment(slot["path"], slot["model"], slot["signal"], slot["execution"],
                                     prepared._packet.orders_sha256, prepared._packet.manifest_sha256)
        if prepared.commitment_sha256 != expected:
            raise Stop("prepared packet commitment differs", key=key, action="verify_packet_commitment")
        _day(day, key=key, action="open_day")
        if day not in self._sessions[slot["signal"]]:
            raise Stop("day outside selected window", key=key, action="open_day")
        try:
            self._check_dataset(closes=True)
            # Срез выводится только после проверки полного исходного хеша и пакета
            selected_prices = _day_prices(self._dataset.closes_bytes, slot["signal"], day)
            window = self._quote.open_window(self._root, prepared._packet, slot["signal"],
                                             self._session_bytes, self._sessions_sha,
                                             selected_prices, _sha(selected_prices),
                                             self._conditions_bytes, self._conditions_sha)
        except ValueError as error:
            raise _wrap(error, key=key, action="open_day") from error
        return Day(_TOKEN, self, prepared, slot, day, window)


class Day:
    """Котировки одной даты и базовый условный исход только в первую сессию"""

    __slots__ = ("_access", "_prepared", "_slot", "_day", "_window", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("day access is immutable", action="open_day")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("day access is immutable", action="open_day")
        object.__delattr__(self, name)

    def __init__(self, token, access, prepared, slot, day, window):
        if token is not _TOKEN:
            raise Stop("day was not opened", action="open_day")
        self._access, self._prepared = access, prepared
        self._slot, self._day, self._window = tuple(slot[name] for name in SLOT_FIELDS), day, window
        self._sealed = True

    def _context(self):
        return self._access._slot(dict(zip(SLOT_FIELDS, self._slot)))

    def quote(self, security_id):
        """Базовая котировка R28 без условного разрешения или новой сделки"""
        slot = self._context()
        key = dict(_key(slot), date=self._day)
        if not isinstance(security_id, str) or not security_id or security_id != security_id.strip():
            raise Stop("invalid security key", key=key, action="quote_price")
        try:
            result = self._window.quote(self._day, security_id)
        except ValueError as error:
            raise _wrap(error, key=key, action="quote_price") from error
        result.update(path=slot["path"], model=slot["model"], authorization="NOT_GRANTED", scope="SOURCE_ONLY")
        return result

    def fills(self, holdings_bytes, trusted_holdings_sha256, trusted_holdings_commitment):
        """Условный исход сохраненных подач по отдельно закрепленному составу"""
        slot = self._context()
        key = dict(_key(slot), date=self._day)
        if self._day != slot["execution"]:
            raise Stop("fills only on first session", key=key, action="execute_order")
        _checked(holdings_bytes, trusted_holdings_sha256, "holdings", key=key)
        actual = holdings_commitment(slot["path"], slot["model"], slot["signal"], "1", trusted_holdings_sha256)
        if (not isinstance(trusted_holdings_commitment, str)
                or not HEX256.fullmatch(trusted_holdings_commitment) or actual != trusted_holdings_commitment):
            raise Stop("independent holdings commitment mismatch", key=key, action="verify_holdings_commitment")
        try:
            rows = _table(holdings_bytes, HOLDINGS_FIELDS, "holdings")
        except ValueError as error:
            raise _wrap(error, key=key, action="verify_holdings") from error
        indexed = {}
        for row in rows:
            security_id = row["security_id"]
            item_key = dict(key, security_id=security_id)
            if (row["model"] != slot["model"] or row["signal"] != slot["signal"]
                    or not security_id or security_id != security_id.strip() or security_id in indexed
                    or (row["held_shares"] and not NATURAL.fullmatch(row["held_shares"]))):
                raise Stop("holdings key, quantity or uniqueness invalid", key=item_key, action="verify_holdings")
            mark = self._access.mark(slot, security_id)
            indexed[security_id] = dict(row, mark_usd=mark["mark_usd"])
        marks = []
        seen = set()
        for order in self._prepared._packet.orders:
            security_id = order["security_id"]
            if security_id not in seen:
                marks.append(self._access.mark(slot, security_id))
                seen.add(security_id)
        try:
            result = self._window.fills(list(indexed.values()), marks, inventory_complete=True, mark_verified=False)
        except ValueError as error:
            raise _wrap(error, key=key, action="execute_order") from error
        for row in result:
            row.update(path=slot["path"], authorization="NOT_GRANTED", scope="FIXED_PACKET_CONDITIONAL")
        return result

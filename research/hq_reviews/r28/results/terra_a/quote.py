"""Дневная котировка R27 и отдельная условная переоценка R28

Вызывающая сторона подтверждает источник позиции и синтетическое происхождение
свидетельства отдельным доверенным хешем, сам хеш не доказывает первоисточник
"""

import hashlib
import json
import re
import types
from fractions import Fraction
from pathlib import Path


BRIDGE_PATH = "research/hq_reviews/r27/results/terra_a/bridge.py"
CONDITIONAL_PATH = "research/hq_reviews/r27/results/terra_a/conditional.py"
BRIDGE_SHA = "a914b7094e8ef9c9edba600dba5c70641edfbd15c72a523a1ca65d9fb8a83c2f"
CONDITIONAL_SHA = "60a481f480764c6615ae5f21515b2219750a75bec41ec8759aa8af1bc78dedb1"
HISTORICAL_PRICE_SHA = "5d125888cf9cb727b0d84f33106d3b5416eae9c406d614465da19479f87c657d"
HISTORICAL_CONDITIONS_SHA = "650b0cfc9d6a4dacbe08ea37fd2012bf1a9b2a6754ffbe508e0101f46f9d2672"
SCOPE_FIELDS = ("model", "signal", "date", "security_id", "scope", "origin", "proof")
HEX256 = re.compile(r"[0-9a-f]{64}\Z")
_MODULES = {}
_TOKEN = object()


class Stop(ValueError):
    """Остановка с известным ключом и зависимым действием"""

    def __init__(self, reason, *, key=None, action=""):
        super().__init__(str(reason))
        self.reason = str(reason)
        self.key = dict(key or {})
        self.action = action


def _checked(raw, expected, label, *, key=None):
    if (not isinstance(raw, bytes) or not isinstance(expected, str)
            or not HEX256.fullmatch(expected)
            or hashlib.sha256(raw).hexdigest() != expected):
        raise Stop(label + " SHA mismatch or missing trusted SHA", key=key,
                   action="verify_" + label + "_sha")
    return raw


def _load(root):
    root = Path(root).resolve()
    sources = []
    for relative, expected in ((BRIDGE_PATH, BRIDGE_SHA), (CONDITIONAL_PATH, CONDITIONAL_SHA)):
        try:
            raw = (root / relative).read_bytes()
        except OSError as error:
            raise Stop("R27 module unavailable: " + relative, action="verify_module") from error
        _checked(raw, expected, "R27_module")
        sources.append((relative, raw))
    name = str(root)
    if name not in _MODULES:
        loaded = []
        for i, (relative, raw) in enumerate(sources):
            module = types.ModuleType("r28_pinned_r27_" + str(i))
            exec(compile(raw, str(root / relative), "exec"), module.__dict__)
            loaded.append(module)
        _MODULES[name] = tuple(loaded)
    return _MODULES[name]


def bridge(root):
    """Вернуть общий проверенный экземпляр R27 bridge для prepare и open_window"""
    return _load(root)[0]


def conditional(root):
    """Вернуть закрепленный R27 conditional, повторно сверяя SHA файла"""
    return _load(root)[1]


def _whole(value):
    if isinstance(value, (bool, float)) or value is None or value == "":
        raise ValueError("missing or inexact quantity")
    number = Fraction(value)
    if number.denominator != 1:
        raise ValueError("noninteger quantity")
    return number.numerator


def scope_digest(root, evidence):
    """SHA записи области и полного digest R27, доверие задается отдельно"""
    module = conditional(root)
    if not isinstance(evidence, dict) or set(evidence) != set(SCOPE_FIELDS):
        raise ValueError("invalid scope evidence fields")
    for name in SCOPE_FIELDS[:-1]:
        value = evidence[name]
        if not isinstance(value, str) or not value or value != value.strip():
            raise ValueError("invalid scope evidence value")
    proof_hash = module.proof_digest(evidence["proof"])
    payload = [evidence[name] for name in SCOPE_FIELDS[:-1]] + [proof_hash]
    encoded = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode("ascii")
    return hashlib.sha256(encoded).hexdigest()


class QuoteWindow:
    """Одна проверенная книга R27 и отдельный синтетический вариант оценки"""

    __slots__ = ("_root", "_window", "_models", "_price_bytes", "_prices_sha",
                 "_conditions_bytes", "_conditions_sha", "signal", "_sealed")

    def __setattr__(self, name, value):
        if getattr(self, "_sealed", False):
            raise Stop("quote window is immutable", action="open_window")
        object.__setattr__(self, name, value)

    def __delattr__(self, name):
        if getattr(self, "_sealed", False):
            raise Stop("quote window is immutable", action="open_window")
        object.__delattr__(self, name)

    def __init__(self, token, root, window, models, price_bytes, prices_sha,
                 conditions_bytes, conditions_sha):
        if token is not _TOKEN:
            raise Stop("quote window was not verified", action="open_window")
        self._root = Path(root).resolve()
        self._window = window
        self._models = frozenset(models)
        self._price_bytes = price_bytes
        self._prices_sha = prices_sha
        self._conditions_bytes = conditions_bytes
        self._conditions_sha = conditions_sha
        self.signal = window.signal
        self._sealed = True

    def quote(self, day, security_id):
        """Обычная котировка R27 без разрешения на условную цену"""
        return self._window.quote(day, security_id)

    def fills(self, holdings_rows, marks_rows, *, inventory_complete=False, mark_verified=False):
        """Исполнение использует только неизмененный базовый путь R27"""
        return self._window.fills(holdings_rows, marks_rows,
                                  inventory_complete=inventory_complete,
                                  mark_verified=mark_verified)

    def valuation(self, model, day, security_id, *, held_after, pending_order,
                  action="VALUATION", position_verified=False, allow_conditional=False,
                  evidence=None, trusted_evidence_sha256=()):
        """Отдельно оценить зависимость от цены и синтетического разрешения"""
        key = dict(model=model, signal=self.signal, date=day, security_id=security_id)
        if not isinstance(model, str) or not model or model != model.strip():
            raise Stop("invalid model key", key=key, action="valuation")
        if not isinstance(security_id, str) or not security_id or security_id != security_id.strip():
            raise Stop("invalid security key", key=key, action="valuation")
        if model not in self._models:
            raise Stop("model absent from verified packet", key=key, action="valuation")
        if not isinstance(action, str) or not action or action != action.strip():
            raise Stop("invalid requested action", key=key, action="valuation")
        if type(position_verified) is not bool or type(allow_conditional) is not bool:
            raise Stop("position and conditional flags must be bool", key=key, action="valuation")
        try:
            held = None if held_after is None else _whole(held_after)
            pending = None if pending_order is None else _whole(pending_order)
            if held is not None and held < 0:
                raise ValueError("negative position")
        except (ValueError, TypeError, ZeroDivisionError, OverflowError) as error:
            raise Stop("invalid position or pending order", key=key, action="valuation") from error
        try:
            base = self.quote(day, security_id)
        except ValueError as error:
            detail = dict(key)
            detail.update(getattr(error, "key", {}))
            raise Stop(getattr(error, "reason", str(error)), key=detail,
                       action=getattr(error, "action", "quote_price")) from error
        result = dict(key, base_status=base["status"], base_price_usd=base["value_usd"],
                      base_reason=base["reason"], base_source_status=base["source_status"],
                      status="UNKNOWN", value_usd=None, action=action, scope="",
                      source="", reason="", rights_status="NOT_ASSESSED",
                      source_price_sha256=self._prices_sha,
                      conditions_sha256=self._conditions_sha, evidence_sha256="")
        if action != "VALUATION":
            return dict(result, status="NOT_PERMITTED", reason="CONDITIONAL_ONLY_FOR_VALUATION")
        if not position_verified or held is None:
            return dict(result, reason="POSITION_NOT_VERIFIED")
        if pending is None or pending != 0:
            return dict(result, reason="PENDING_OUTCOME_UNKNOWN")
        if held == 0:
            return dict(result, status="NOT_REQUIRED", reason="ZERO_POSITION_NO_PENDING_ORDER")
        if base["status"] == "STOP":
            return dict(result, status="STOP", reason=base["reason"])
        if base["status"] == "OK":
            return dict(result, status="OK", value_usd=base["value_usd"],
                        source="R27_BASE_QUOTE", reason="BASE_PRICE_ADMITTED")
        if base["status"] != "UNKNOWN":
            raise Stop("invalid base quote status", key=key, action="valuation")
        if not allow_conditional:
            return dict(result, reason="CONDITIONAL_OPT_IN_REQUIRED")
        if self._prices_sha == HISTORICAL_PRICE_SHA or self._conditions_sha == HISTORICAL_CONDITIONS_SHA:
            return dict(result, reason="HISTORICAL_AUTHORIZATION_ABSENT")
        if isinstance(trusted_evidence_sha256, (str, bytes)):
            raise Stop("trusted evidence must be a separate collection", key=key, action="valuation")
        try:
            trusted = frozenset(trusted_evidence_sha256)
        except TypeError as error:
            raise Stop("invalid trusted evidence collection", key=key, action="valuation") from error
        if any(not isinstance(value, str) or not HEX256.fullmatch(value) for value in trusted):
            raise Stop("invalid trusted evidence SHA", key=key, action="valuation")
        try:
            evidence = dict(evidence)
            evidence["proof"] = dict(evidence["proof"])
            digest = scope_digest(self._root, evidence)
        except (KeyError, ValueError, TypeError, ZeroDivisionError, OverflowError):
            return dict(result, reason="SCOPE_EVIDENCE_INVALID_OR_MISSING")
        if digest not in trusted:
            return dict(result, reason="SCOPE_EVIDENCE_NOT_TRUSTED")
        expected = dict(key, scope="VALUATION_ONLY", origin="SYNTHETIC")
        if any(evidence[name] != value for name, value in expected.items()):
            return dict(result, reason="SCOPE_EVIDENCE_KEY_OR_ACTION_MISMATCH")
        module = conditional(self._root)
        book = module.ConditionalBook(self._price_bytes, self._prices_sha,
                                      self._conditions_bytes, self._conditions_sha)
        proof = evidence["proof"]
        try:
            outcome = book.assess(self.signal, day, security_id, proof=proof,
                                  trusted_proof_sha256=(module.proof_digest(proof),))
        except ValueError as error:
            raise Stop(str(error), key=key, action="valuation_condition") from error
        if outcome["base_status"] != "UNKNOWN":
            raise Stop("conditional book changed base status", key=key, action="valuation_condition")
        if outcome["conditional_status"] != "CONDITIONAL_ONLY":
            return dict(result, reason=outcome["reason"])
        if outcome["conditional_candidate_usd"] is None:
            raise Stop("conditional candidate missing", key=key, action="valuation_condition")
        return dict(result, status="CONDITIONAL_ONLY", value_usd=outcome["conditional_candidate_usd"],
                    scope="VALUATION_ONLY", source="SYNTHETIC_ATTESTED_RAW_CLOSE",
                    reason=outcome["reason"], evidence_sha256=digest)


def open_window(root, packet, signal, session_bytes, trusted_sessions_sha,
                price_bytes, trusted_prices_sha, conditions_bytes, trusted_conditions_sha):
    """Открыть окно R27 и закрепить те же файлы для отдельной переоценки"""
    module_bridge, _ = _load(root)
    key = {"signal": signal}
    if not isinstance(packet, module_bridge.VerifiedPacket):
        raise Stop("window requires packet from pinned R27 bridge", key=key, action="open_window")
    # Опись принята раньше, источники остаются теми же неизменяемыми bytes
    _checked(conditions_bytes, trusted_conditions_sha, "conditions", key=key)
    window = module_bridge.open_window(packet, signal, session_bytes, trusted_sessions_sha,
                                       price_bytes, trusted_prices_sha)
    models = {row["model"] for row in packet.packets if row["signal"] == signal}
    return QuoteWindow(_TOKEN, root, window, models, price_bytes, trusted_prices_sha,
                       conditions_bytes, trusted_conditions_sha)

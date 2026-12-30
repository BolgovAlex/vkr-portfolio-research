"""Переход старого выпуска в требования перед условной подачей"""

from collections.abc import Mapping
from datetime import date, datetime
from fractions import Fraction


LAST_DAY = date(2021, 12, 31)
PATCH_FIELDS = ("case_id", "field", "old", "new", "unit", "status", "evidence_id", "known_at", "scope")
DATE_FIELDS = {"economic_from", "inactive_from", "last_trade_date"}
NUMBER_FIELDS = {"cash", "ratio", "gap_close_usd"}
TEXT_FIELDS = {"old_cusip", "successor_cusip", "fraction_rule", "gap_price_kind"}
CLAIMS = ("cash_claim", "whole_claim", "fraction_claim", "special_claim")
ZERO = Fraction(0)
TERM_KEYS = {"event_id", "issue", "effective", "gap", "cash", "successor", "ratio", "special", "record"}
BOUND_KEYS = {"event_id", "issue", "gap_start", "effective", "economic_from", "inactive_from", "confirmed_last_trade"}


def _missing(value):
    return value is None or value in ("", "UNKNOWN")


def _day(value, field):
    if _missing(value):
        return None
    try:
        day = date.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError(f"{field}: ожидается дата YYYY-MM-DD") from error
    if day.isoformat() != value or day > LAST_DAY:
        raise ValueError(f"{field}: дата вне формата или допуска")
    return day


def _timestamp(value):
    try:
        instant = datetime.fromisoformat(value)
    except (TypeError, ValueError) as error:
        raise ValueError("Ожидается точное время ISO 8601 с часовым поясом") from error
    if instant.utcoffset() is None:
        raise ValueError("Часовой пояс обязателен для привязки к открытию")
    return instant


def _fraction(value, field):
    if _missing(value):
        return None
    if type(value) is not int and not isinstance(value, (Fraction, str)):
        raise ValueError(f"{field}: ожидается точная сумма или отношение")
    try:
        result = Fraction(value)
    except (ValueError, ZeroDivisionError) as error:
        raise ValueError(f"{field}: неверная дробь") from error
    if result < 0:
        raise ValueError(f"{field}: ожидается неотрицательное значение")
    return result


def _quantity(value, field):
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{field}: ожидается неотрицательное целое либо None")
    return value


def _text(value, field):
    if _missing(value):
        return None
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field}: ожидается непустая строка")
    return value


def _value(field, value):
    if field in DATE_FIELDS:
        return _day(value, field)
    if field in NUMBER_FIELDS:
        return _fraction(value, field)
    if field in TEXT_FIELDS:
        return _text(value, field)
    raise ValueError(f"Недопущенное поле конверсии {field}")


def _event_patches(event_id, patches):
    decisions = {}
    for raw in patches or ():
        if not isinstance(raw, Mapping) or _text(raw.get("case_id"), "case_id") is None:
            raise ValueError("В патче отсутствует ключ случая")
        if raw.get("case_id") != event_id:
            continue
        if not all(name in raw for name in PATCH_FIELDS):
            raise ValueError(f"{event_id}: неполная запись патча")
        patch = {name: raw[name] for name in PATCH_FIELDS}
        field, status = patch["field"], patch["status"]
        if field not in DATE_FIELDS | NUMBER_FIELDS | TEXT_FIELDS:
            raise ValueError(f"{event_id}: недопущенное поле {field}")
        if status not in ("DOCUMENTED", "UNKNOWN", "CONFLICT"):
            raise ValueError(f"{event_id}: недопущенный статус патча")
        if patch["scope"] not in ("RETROSPECTIVE", "KNOWN_BY_SIGNAL"):
            raise ValueError(f"{event_id}: недопущенная фаза применения патча")
        if not _missing(patch["known_at"]):
            _timestamp(patch["known_at"])
        if status == "DOCUMENTED":
            unit = _text(patch["unit"], "unit")
            if unit is None or _text(patch["evidence_id"], "evidence_id") is None:
                raise ValueError(f"{event_id}: документированному полю нужны единица и свидетельство")
            unit = unit.lower().replace("u.s. dollars", "usd").replace("us dollars", "usd")
            if field in ("cash", "gap_close_usd") and (
                "usd" not in unit or any(word in unit for word in ("cent", "micro", "successor", "lot", "new"))
            ):
                raise ValueError(f"{event_id}: {field} требует USD на старую акцию")
            if field == "ratio" and any(word in unit for word in ("usd", "cent", "micro")):
                raise ValueError(f"{event_id}: ratio требует акции преемника на старую акцию")
            if _value(field, patch["new"]) is None:
                raise ValueError(f"{event_id}: документированное значение {field} неизвестно")
        elif patch["new"] != "UNKNOWN":
            raise ValueError(f"{event_id}: у {status} новое значение должно быть UNKNOWN")
        if field in decisions and decisions[field] != patch:
            raise ValueError(f"{event_id}: конфликт двух патчей поля {field}")
        decisions[field] = patch
    return decisions


def _base(term, bounds):
    if (not isinstance(term, Mapping) or not TERM_KEYS <= term.keys()
            or not isinstance(bounds, Mapping) or not BOUND_KEYS <= bounds.keys()):
        raise ValueError("В условиях или границах GAP отсутствует обязательное поле")
    event_id = _text(term["event_id"], "event_id")
    issue = _text(term["issue"], "issue")
    effective = _day(term["effective"], "effective")
    gap = _day(term["gap"], "gap")
    if (issue is None or effective is None or gap is None or gap < effective
            or event_id != f"GAP|{issue}|{effective}|CONVERSION"
            or (bounds["event_id"], bounds["issue"], bounds["effective"], bounds["gap_start"])
            != (event_id, issue, term["effective"], term["gap"])):
        raise ValueError("Условия и границы не относятся к одной конверсии GAP")
    return dict(
        event_id=event_id, issue=issue, effective=effective, gap=gap,
        economic_from=_day(bounds["economic_from"], "economic_from"),
        inactive_from=_day(bounds["inactive_from"], "inactive_from"),
        last_trade_date=_day(bounds["confirmed_last_trade"], "confirmed_last_trade"),
        successor=_text(term["successor"], "successor"), cash=_fraction(term["cash"], "cash"),
        ratio=_fraction(term["ratio"], "ratio"), special=_fraction(term["special"], "special"),
        record=_day(term["record"], "record"),
        **dict.fromkeys(TEXT_FIELDS), gap_close_usd=None,
    )


def _resolved(base, decisions):
    result = dict(base)
    for field, patch in sorted(decisions.items()):
        if patch["status"] != "DOCUMENTED":
            continue
        current = base[field]
        if _value(field, patch["old"]) != current:
            raise ValueError(f"{base['event_id']}: патч {field} расходится с прежним значением")
        new = _value(field, patch["new"])
        if field == "economic_from" and current is not None and new > current:
            raise ValueError(f"{base['event_id']}: патч {field} отодвигает доказанную границу")
        result[field] = new
    economic, inactive, last_trade = (result[k] for k in ("economic_from", "inactive_from", "last_trade_date"))
    if (economic is not None and economic < result["effective"]
            or last_trade is not None and any(d is not None and last_trade >= d for d in (economic, inactive))):
        raise ValueError(f"{base['event_id']}: несовместимые даты конверсии и торгов")
    return result


def resolve_terms(term, bounds, patches):
    """Вернуть исходные условия с проверенными полями для ретроспективного учета"""
    base = _base(term, bounds)
    return _resolved(base, _event_patches(base["event_id"], patches))


def patches_known_by(patches, opening):
    """Пропустить только документированные патчи с доказанным временем до открытия"""
    cutoff = _timestamp(opening)
    return [
        patch for patch in patches or ()
        if patch["status"] == "DOCUMENTED" and patch["scope"] == "KNOWN_BY_SIGNAL"
        and not _missing(patch["known_at"]) and _timestamp(patch["known_at"]) < cutoff
    ]


def _multiply(rate, quantity):
    if rate == 0 or quantity == 0:
        return ZERO
    if rate is None or quantity is None:
        return None
    return rate * quantity


def _effect(facts, day, quantity, record_quantity):
    opening = _day(day, "day")
    if opening is None:
        raise ValueError("Дата открытия обязательна")
    quantity = _quantity(quantity, "quantity")
    record_quantity = _quantity(record_quantity, "record_quantity")
    economic, inactive = facts["economic_from"], facts["inactive_from"]
    if economic is not None and opening >= economic:
        state = "REPLACED"
    elif opening < facts["effective"]:
        state = "BEFORE"
    else:
        state = "PENDING"
    blocked = state != "BEFORE" or quantity == 0 or (inactive is not None and opening >= inactive)
    old_available = 0 if blocked else None
    cash, stock = (_multiply(facts[field], quantity) for field in ("cash", "ratio"))
    record, rate = facts["record"], facts["special"]
    if (rate == 0 or record_quantity == 0 or (rate is None and record is None)
            or (record is not None and opening <= record)):
        special = ZERO
    elif record is None:
        special = None
    else:
        special = _multiply(rate, record_quantity)
    if state == "BEFORE":
        cash = stock = special = ZERO
    elif state == "PENDING":
        cash, stock, special = (ZERO if value == 0 else None for value in (cash, stock, special))
    whole = int(stock) if stock is not None else None
    return dict(
        state=state, old_available=old_available, cash_claim=cash, whole_claim=whole,
        fraction_claim=None if whole is None else stock - whole, special_claim=special,
        successor_available_delta=0, free_cash_delta=ZERO,
    )


def convert(term, bounds, day, quantity, record_quantity, patches):
    """Рассчитать состояние выпуска и требования без проводки поставки или выплаты"""
    return _effect(resolve_terms(term, bounds, patches), day, quantity, record_quantity)


def apply_conversion(account, term, bounds, day, record_quantity, patches):
    """Снять старый остаток один раз и сохранить требования по ключу конверсии"""
    base = _base(term, bounds)
    event_id, issue = base["event_id"], base["issue"]
    positions = dict(account["positions"])
    available = dict(account.get("available", {}))
    journal = dict(account.get("conversions", {}))
    prior = journal.get(event_id, {})
    record_quantity = _quantity(record_quantity, "record_quantity")
    if prior and prior["base"] != base:
        raise ValueError(f"{event_id}: повторная запись изменила исходные условия")
    if any(entry["issue"] == issue and key != event_id for key, entry in journal.items()):
        raise ValueError(f"{event_id}: выпуск уже связан с другой конверсией")
    opening = _day(day, "day")
    if opening is None or (prior and opening < prior["last_opening"]):
        raise ValueError(f"{event_id}: дата открытия нарушает порядок журнала")
    proven = {patch["field"]: dict(patch) for patch in prior.get("patches", ())}
    for field, patch in _event_patches(event_id, patches).items():
        if field in proven and patch["status"] != "UNKNOWN" and proven[field] != patch:
            raise ValueError(f"{event_id}: патч {field} конфликтует с журналом")
        if patch["status"] == "DOCUMENTED":
            proven[field] = patch
    facts = _resolved(base, proven)
    posted = prior.get("posted_on")
    if posted is not None and issue in positions:
        raise ValueError(f"{event_id}: старый остаток повторно появился после снятия")
    quantity = positions.get(issue) if posted is None else prior["source_quantity"]
    recorded = prior.get("record_quantity")
    if recorded is not None:
        if record_quantity is not None and recorded != record_quantity:
            raise ValueError(f"{event_id}: конфликт количества на дату фиксации")
        record_quantity = recorded
    effect = _effect(facts, day, quantity, record_quantity)
    state = effect["state"]
    available[issue] = effect["old_available"]
    if state == "REPLACED" and posted is None:
        positions.pop(issue, None)
        posted = opening
    elif posted is not None and state != "REPLACED":
        raise ValueError(f"{event_id}: смена состояния после снятия старого выпуска")
    journal[event_id] = dict(
        issue=issue, successor=facts["successor"], old_cusip=facts["old_cusip"],
        successor_cusip=facts["successor_cusip"], fraction_rule=facts["fraction_rule"],
        base=base, state=state, last_opening=opening, posted_on=posted, source_quantity=quantity,
        record_quantity=record_quantity,
        claims={key: effect[key] for key in CLAIMS} if posted is not None else None,
        patches=tuple(proven[key] for key in sorted(proven)),
    )
    return dict(account, positions=positions, available=available, conversions=journal), effect

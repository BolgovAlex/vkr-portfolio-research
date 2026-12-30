"""Три конверсии R120, только ретроспективный расчет права обычного держателя"""

from fractions import Fraction as F

UNKNOWN = "UNKNOWN"
AIG = "HOLDER_NEAREST_0.001_X_AIG_NYSE_COMPOSITE_MEAN_5_PRIOR_CLOSES"
COOPER = "COOPER_AGENT_NET_SALE_PRO_RATA_BY_FRACTION"
UNITS = {
    "economic_from": "SESSION_OPEN",
    "old_cusip": "CUSIP",
    "successor_cusip": "CUSIP",
    "cash": "USD_PER_OLD_SHARE",
    "ratio": "SUCCESSOR_SHARES_PER_OLD_SHARE",
    "fraction_rule": "CASH_IN_LIEU_RULE",
}


def case_id(event):
    return f"GAP|{event['issue']}|{event['effective']}|CONVERSION"


def unique(rows, keys):
    result = {}
    for row in rows:
        if not isinstance(row, dict) or any(not row.get(k) for k in keys):
            raise ValueError(f"Неполный ключ {keys}")
        key = tuple(row[k] for k in keys)
        if key in result:
            raise ValueError(f"Повторный ключ {key}")
        result[key] = row
    return result


def compile_case(event, term, bound):
    """Сверить утвержденные факты с двумя строками описи, не менять источник"""
    key = case_id(event)
    for row, field in ((term, "gap"), (bound, "gap_start")):
        if (row.get("event_id") != key or row.get("issue") != event["issue"]
                or row.get(field) != event["effective"] or row.get("effective") != event["effective"]):
            raise ValueError("Подмена выпуска, события или даты")
    if (term.get("successor") != event["successor"] or term.get("special") != ""
            or term.get("record") != "" or bound.get("economic_from") != event["first_proven"]
            or bound.get("gap_start_state") != "CONVERSION_CUTOFF_UNRESOLVED_AT_GAP"):
        raise ValueError("Другая граница, преемник или специальная выплата")
    for field in ("cash", "ratio"):
        if term.get(field) in ("", None, UNKNOWN):
            raise ValueError("Нет исходного условия в закрепленной строке")
        if F(term[field]) != F(event[field]):
            raise ValueError("Конфликт документированной ставки с закрепленной строкой")
    # economic_from подтверждает имеющуюся границу и не датирует час конверсии
    patches = []
    for field, unit in UNITS.items():
        if field in ("successor_cusip", "fraction_rule") and not event["successor"]:
            continue
        if field == "economic_from":
            old, new = bound[field], event["first_proven"]
        else:
            old, new = term.get(field, UNKNOWN), event[field]
        group = "ID" if field.endswith("cusip") else "TERMS"
        patches.append(dict(case_id=key, field=field, old=old, new=new, unit=unit,
                            status="DOCUMENTED", evidence_id=f"R120_{event['issue']}_{group}",
                            known_at=UNKNOWN, scope="RETROSPECTIVE"))
    return patches


def checked_terms(event, term, bound, patches):
    expected = unique(compile_case(event, term, bound), ("case_id", "field"))
    supplied = unique(patches, ("case_id", "field"))
    if expected != supplied:
        raise ValueError("Несовместимые значения, основание, время или область применения")
    return {field: row["new"] for (_, field), row in supplied.items()}


def split(terms, quantity):
    """Суммарная допустимая позиция одного держателя, до удержаний и поставки"""
    if quantity is None:
        return None
    if type(quantity) is not int or quantity < 0:
        raise ValueError("Нужно целое неотрицательное количество")
    stock = quantity*F(terms["ratio"])
    return quantity*F(terms["cash"]), int(stock), stock-int(stock)


def fraction_usd(terms, quantity, *, previous_five=None, agent_pool=None):
    """Точное брутто-требование вместо дроби после подтверждения расчетных входов"""
    if previous_five is not None and agent_pool is not None:
        raise ValueError("Смешаны основания выплаты")
    parts = split(terms, quantity)
    if parts is None:
        return None
    fraction = parts[2]
    if not fraction:
        return F(0)
    rule = terms.get("fraction_rule")
    if rule == AIG and terms.get("successor_cusip") == "026874107":
        if agent_pool is not None or (1000*fraction) % 1:
            raise ValueError("Неверная база дроби AIG")
        # Для целой позиции при 579/1000 округление до тысячной ничего не меняет
        if previous_five is None:
            return None
        values = exact_inputs(previous_five, 5)
        if values is None:
            return None
        if min(values) <= 0:
            raise ValueError("Нужны положительные цены закрытия AIG")
        return fraction*sum(values)/5
    if rule == COOPER and terms.get("successor_cusip") == "G29183103":
        if previous_five is not None:
            raise ValueError("Среднее закрытий неприменим к Cooper")
        if agent_pool is None:
            return None
        values = exact_inputs(agent_pool, 2)
        if values is None:
            return None
        proceeds, mass = values
        if proceeds < 0 or mass < fraction:
            raise ValueError("Выручка или сумма дробных прав неверна")
        return proceeds*fraction/mass
    raise ValueError("Неизвестный преемник или правило")


def exact_inputs(items, length):
    if not isinstance(items, (tuple, list)) or len(items) != length:
        raise ValueError("Неверное число расчетных входов")
    if any(v in (None, "", UNKNOWN) for v in items):
        return None
    if any(type(v) not in (str, int, F) for v in items):
        raise ValueError("Нет точного числа")
    return [F(v) for v in items]


def opening(terms, effective, day, quantity):
    """Снимок права, не команда проведения или пополнения счета"""
    if day not in (effective, terms["economic_from"]):
        raise ValueError("Вне проверяемых открытий")
    parts = split(terms, quantity)
    pending = day == effective
    base = dict(day=day, quantity=quantity, old_cusip=terms["old_cusip"],
                successor_cusip=terms.get("successor_cusip", "NOT_APPLICABLE"),
                state="PENDING" if pending else "REPLACED",
                old_order_allowed="NO", free_cash_delta=0, successor_available_delta=0)
    if parts is None or pending:
        return dict(**base, cash_claim=None, whole_claim=None, fraction_claim=None,
                    fraction_usd=None, total_cash_claim=None)
    cash, whole, fraction = parts
    amount = fraction_usd(terms, quantity)
    return dict(**base, cash_claim=cash, whole_claim=whole, fraction_claim=fraction,
                fraction_usd=amount, total_cash_claim=None if amount is None else cash+amount)

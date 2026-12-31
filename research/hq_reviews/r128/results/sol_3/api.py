"""Права на одну акцию, принадлежавшую позиции после входного закрытия S04"""

from collections import defaultdict
from datetime import date
from fractions import Fraction


END = "2021-12-31"
UNKNOWN = "UNKNOWN"
OUTSIDE = "AFTER_WINDOW"
SOURCES = ("base", "correction", "overlay", "split", "distribution")
SUPPORTED_CASH = {"cash_amount_and_payable_supported", "primary_cash_and_cta_supported_price_basis"}
SUPPORTED_SPLIT = "quantity_split_with_document"
DISTRIBUTION_NOTICE = "primary_distribution_outside_simple_cash_ledger"


def _day(value, where):
    try:
        if date.fromisoformat(value).isoformat() == value and value <= END:
            return value
    except (TypeError, ValueError):
        pass
    raise ValueError(f"{where}: INVALID_DATE")


def _number(value, *, positive=False):
    if value is None or value == "" or value == UNKNOWN or type(value) is bool:
        return None
    try:
        number = Fraction(str(value))
    except (ValueError, ZeroDivisionError, OverflowError):
        return None
    if number < 0 or (positive and number == 0):
        return None
    return number


def _month(value):
    return int(value[:4]) * 12 + int(value[5:7])


def _nominal(old, new, security_id, day, rows):
    paths, entries, seen = {}, {}, set()
    for row in rows:
        if not isinstance(row, dict) or row.get("security_id") != security_id:
            raise ValueError("nominal: INVALID_SECURITY")
        d = _day(row.get("date"), "nominal/date")
        a, kind = row.get("anchor"), row.get("kind")
        if (a not in (old, new) or not a < d <= day or a == new and d != day
                or kind not in ("entry", "path")):
            raise ValueError(f"nominal/{d}: OUTSIDE_REQUEST")
        key = a, d, kind
        if key in seen or kind == "entry" and a in entries:
            raise ValueError(f"nominal/{d}: DUPLICATE_OBSERVATION")
        seen.add(key)
        if kind == "entry":
            entries[a] = row
        elif a == old:
            for flag in ("basis_failure", "cash_failure"):
                if row.get(flag) is not None and type(row[flag]) is not bool:
                    raise ValueError(f"nominal/{d}/{flag}: EXPECTED_BOOL_OR_NONE")
            paths[d] = row
    if old in entries and paths and min(paths) < entries[old]["date"]:
        raise ValueError("nominal: PATH_BEFORE_ENTRY")
    return paths, entries


def _known_symbol(row):
    symbol = row.get("source_symbol")
    return isinstance(symbol, str) and symbol not in ("", UNKNOWN)


def _action_index(old, day, actions):
    tables = {source: {} for source in SOURCES}
    owners = defaultdict(set)
    for row in actions:
        if not isinstance(row, dict) or row.get("source") not in SOURCES:
            raise ValueError("actions: UNSUPPORTED_SOURCE")
        source = row["source"]
        d = _day(row.get("day"), f"{source}/day")
        if not old < d <= day:
            raise ValueError(f"{source}/{d}: OUTSIDE_REQUEST")
        if source in ("base", "correction"):
            a = _day(row.get("signal_date"), f"{source}/{d}/signal")
            sid, kind, symbol = row.get("security_id"), row.get("event_type"), row.get("source_symbol")
            if (a >= d or row.get("date") != d or kind not in ("dividends", "splits")
                    or symbol is not None and not isinstance(symbol, str)):
                raise ValueError(f"{source}/{d}: INVALID_EVENT_HEADER")
            key = a, sid, d, kind
        elif source == "split":
            sid, kind = row.get("source_symbol"), row.get("event_type")
            if row.get("event_date") != d or kind != "splits":
                raise ValueError(f"split/{d}: INVALID_SPLIT_HEADER")
            key = sid, d, kind
        else:
            sid = row.get("security_id")
            named_day = "date" if source == "overlay" else "effective_date"
            if row.get(named_day) != d:
                raise ValueError(f"{source}/{d}: INCONSISTENT_EVENT_DAY")
            key = sid, d
        if not isinstance(sid, str) or not sid:
            raise ValueError(f"{source}/{d}: INVALID_KEY")
        if source == "base" and _known_symbol(row):
            owners[d, symbol, kind].add(sid)
        if key in tables[source]:
            raise ValueError(f"{source}/{d}: DUPLICATE_PRIMARY_KEY")
        tables[source][key] = row
    return tables, owners


def _planned(row, name):
    if row.get(f"{name}_outside") or row.get("event_status") == "payment_outside_development":
        return OUTSIDE
    raw = row.get(name)
    if raw in (None, "", UNKNOWN):
        return None
    d = _day(raw, f"{row['source']}/payable")
    if d < row["day"]:
        raise ValueError(f"{row['source']}/payable: BEFORE_EVENT")
    return d


def _signature(row):
    return (
        row["source_symbol"], row.get("event_status"),
        _number(row.get("cash_usd")), _number(row.get("split_ratio"), positive=True),
        _planned(row, "payable_on"), row.get("basis_failure"), row.get("cash_failure"),
    )


def _agreement(values):
    facts = {v for v in values if v is not None}
    return (next(iter(facts)) if len(facts) == 1 else None), len(facts) > 1


def _cash(row):
    label = row.get("event_status")
    if label not in SUPPORTED_CASH and label != "payment_outside_development":
        return None, None
    return _number(row.get("cash_usd")), _planned(row, "payable_on")


def _observations(old, new, sid, d, kind, tables, joint):
    key = sid, d, kind
    first = tables["base"].get((old, *key))
    rival = tables["base"].get((new, *key)) if joint else None
    raw = [r for r in (first, rival) if r is not None]
    overlap = "SINGLE"
    if rival is not None:
        if first is None:
            overlap = "NEW_ONLY"
        else:
            common = _known_symbol(first) and _known_symbol(rival) and _signature(first) == _signature(rival)
            overlap = "SAME_EVENT" if common else "CONFLICT"
    edits = []
    bad_link = False
    for a in ((old, new) if joint else (old,)):
        edit = tables["correction"].get((a, *key))
        if edit is None:
            continue
        base = tables["base"].get((a, *key))
        linked = base is not None and _known_symbol(base) and edit.get("source_symbol") == base["source_symbol"]
        if not linked:
            bad_link = True
        edits.append((edit, linked))
    usable = [edit for edit, ok in edits if ok]
    return first, raw, overlap, usable, bad_link, [*raw, *(row for row, _ in edits)]


def _dividend(old, new, sid, d, tables, joint):
    base, raw, overlap, edits, conflict, versions = _observations(old, new, sid, d, "dividends", tables, joint)
    overlay = tables["overlay"].get((sid, d))
    if overlay is not None:
        versions.append(overlay)
    if base is None or not _known_symbol(base) or overlap == "CONFLICT" or conflict:
        why = "ANCHOR_EVENT_CONFLICT" if overlap == "CONFLICT" else "UNPROVED_DIVIDEND_LINK"
        return dict(day=d, kind="dividend", rate=None, term=None, ratio=None, overlap=overlap,
                    evidence=(), versions=versions, link_issue=why, problem=why, cash=True, anchored=False)

    # Поправка с точным ключом версионирует исходное условие
    raw_terms = [_cash(row) for row in raw]
    edited_terms = [_cash(row) for row in edits]
    amounts = [amount for amount, _ in edited_terms if amount is not None] or [a for a, _ in raw_terms]
    dues = [due for _, due in edited_terms if due is not None] or [due for _, due in raw_terms]
    evidence = {row["source"] for row in [*raw, *edits]}
    overlay_mismatch = overlay is not None and overlay.get("symbol") != base["source_symbol"]
    if overlay is not None and not overlay_mismatch:
        evidence.add("overlay")
        amounts.append(_number(overlay.get("amount_usd")))
        dues.append(_planned(overlay, "pay_date"))
    rate, rate_conflict = _agreement(amounts)
    payable, due_conflict = _agreement(dues)
    issue = ("CONFLICTING_CASH_TERMS" if rate_conflict or due_conflict
             else "OVERLAY_SYMBOL_MISMATCH" if overlay_mismatch else None)
    if overlay_mismatch:
        # Свой исходный факт остается в версиях, спорные условия не применяются
        rate, payable = None, None
    return dict(day=d, kind="dividend", rate=rate, term=payable, ratio=None,
                overlap=overlap, evidence=tuple(sorted(evidence)), versions=versions,
                link_issue=issue, problem=issue, cash=True, anchored=True)


def _split(old, new, sid, d, tables, owners, joint):
    base, raw, overlap, edits, conflict, versions = _observations(old, new, sid, d, "splits", tables, joint)
    kind = "distribution_notice" if base and base.get("event_status") == DISTRIBUTION_NOTICE else "split"
    evidence = ()
    ratio, problem = None, None
    cert = (tables["split"].get((base["source_symbol"], d, "splits"))
            if base is not None and _known_symbol(base) and kind == "split" else None)
    if cert is not None:
        versions.append(cert)
    if base is None or not _known_symbol(base) or overlap == "CONFLICT" or conflict:
        problem = "UNPROVED_SPLIT_LINK"
    elif kind == "distribution_notice":
        problem = "UNRECONCILED_DISTRIBUTION_NOTICE"
    else:
        reads = edits or raw
        facts = [_number(row.get("split_ratio"), positive=True) for row in reads
                 if row.get("event_status") == SUPPORTED_SPLIT]
        evidence = tuple(sorted({row["source"] for row in reads}))
        if cert is not None:
            if owners[d, base["source_symbol"], "splits"] != {sid}:
                problem = "AMBIGUOUS_SPLIT_SYMBOL"
            else:
                authoritative = _number(cert.get("amount_or_ratio"), positive=True)
                if authoritative is None:
                    problem = "INVALID_SPLIT_TERMS"
                else:
                    facts.append(authoritative)
                    evidence = (*evidence, "split")
        value, disagrees = _agreement(facts)
        if disagrees:
            problem = "CONFLICTING_SPLIT_TERMS"
        if problem is None:
            ratio = value
        if ratio is None and problem is None:
            problem = "UNKNOWN_SPLIT_RATIO"
    return dict(day=d, kind=kind, rate=None, term=None, ratio=ratio, overlap=overlap,
                evidence=evidence, versions=versions, link_issue=problem, problem=problem, cash=False)


def _event_candidates(old, new, sid, day, tables, owners, entries):
    joint = new in entries and entries[new]["date"] == day
    wanted = defaultdict(set)
    for source in ("base", "correction"):
        for (a, who, d, kind) in tables[source]:
            if who == sid and (a == old or joint and a == new and d == day):
                wanted[d].add(kind)
    for who, d in tables["overlay"]:
        if who == sid:
            wanted[d].add("dividends")
    for who, d in tables["distribution"]:
        if who == sid:
            wanted[d].add("distribution")
    result = {}
    for d, kinds in sorted(wanted.items()):
        current = []
        if "dividends" in kinds:
            current.append(_dividend(old, new, sid, d, tables, joint and d == day))
        if "splits" in kinds:
            current.append(_split(old, new, sid, d, tables, owners, joint and d == day))
        if "distribution" in kinds:
            row = tables["distribution"][sid, d]
            ratio = _number(row.get("successor_distribution_ratio"), positive=True)
            valid = ratio is not None and isinstance(row.get("new_security"), str) and bool(row["new_security"])
            current.append(dict(
                day=d, kind="distribution", rate=None, term=None, ratio=ratio if valid else None,
                overlap="SINGLE", evidence=("distribution",), versions=[row],
                link_issue=None if valid else "UNPROVED_STOCK_DISTRIBUTION",
                problem=None if valid else "UNPROVED_STOCK_DISTRIBUTION", cash=False,
                successor=row["new_security"] if valid else None,
            ))
        result[d] = current
    return result


def _entitlement(event, ownership, quantity, order_unknown, horizon):
    d, kind, ratio = event["day"], event["kind"], event["ratio"]
    rate, term, issue = event["rate"], event["term"], event["problem"]
    dated = term not in (None, OUTSIDE)
    amount, stock = None, None
    eligibility = ownership == "OLD_HOLDER"
    if ownership == "ENTRY_EXCLUDED":
        reason = "ENTRY_BUYER_HAS_NO_RIGHT"
    elif not eligibility:
        reason = "OLD_HOLDING_UNPROVED"
    elif event["cash"]:
        if rate is not None and quantity is not None and not order_unknown:
            amount = rate * quantity
        if order_unknown:
            reason = "SAME_DAY_ORDER_UNKNOWN"
        elif issue is not None:
            reason = issue
        elif rate is None:
            reason = "UNKNOWN_CASH_AMOUNT"
        elif quantity is None:
            reason = "UNKNOWN_ENTITLED_QUANTITY"
        elif term == OUTSIDE:
            reason = "PAYMENT_OUTSIDE_WINDOW"
        else:
            reason = "CASH_TERMS_CONFIRMED" if dated else "UNKNOWN_PAYMENT_DATE"
    elif kind == "split":
        reason = "SPLIT_CONFIRMED" if ratio is not None else (issue or "UNKNOWN_SPLIT_RATIO")
    elif kind == "distribution":
        if quantity is not None and not order_unknown and ratio is not None:
            stock = quantity * ratio
        reason = ("STOCK_DISTRIBUTION_RECORDED" if stock is not None else
                  "SAME_DAY_ORDER_UNKNOWN" if order_unknown else (issue or "UNKNOWN_ENTITLED_QUANTITY"))
    else:
        reason = issue or "UNRECONCILED_DISTRIBUTION_NOTICE"
    if not eligibility or not event["cash"]:
        due_status = "NOT_APPLICABLE"
    elif term == OUTSIDE:
        due_status = OUTSIDE
    elif not dated:
        due_status = UNKNOWN
    else:
        due_status = "PLAN_DUE_UNVERIFIED" if term <= horizon else "PLANNED_AFTER_BRIDGE"
    return dict(
        day=d, kind=kind, amount_usd=amount, payable_on=term if eligibility and dated else None,
        reason=reason, ownership=ownership, amount_per_event_share=rate if eligibility else None,
        payable_status=due_status, share_ratio=ratio, stock_entitlement=stock,
        stock_successor=event.get("successor"),
        terms_known=eligibility and event["cash"] and rate is not None and dated,
        occurrence=event["overlap"], evidence=event["evidence"], link_issue=event["link_issue"],
        versions=[dict(row) for row in event["versions"]], receipt=UNKNOWN, spendable=UNKNOWN,
    )


def rights(old, new, security_id, day, rows, actions, *, expected_days=None):
    """Выводит права отдельно от номинала, перемещения акций и кассы"""
    old, new, day = (_day(value, label) for value, label in ((old, "old"), (new, "new"), (day, "day")))
    if _month(new) != _month(old) + 1 or not (new == day == END or _month(day) == _month(new) + 1):
        raise ValueError("rights: INVALID_MONTH_PAIR")
    if not isinstance(security_id, str) or not security_id or not isinstance(rows, list) or not isinstance(actions, list):
        raise ValueError("rights: EXPECTED_KEY_AND_LISTS")
    expected = set()
    if expected_days is not None:
        if not isinstance(expected_days, (list, tuple)):
            raise ValueError("expected_days: EXPECTED_SESSION_LIST")
        calendar = [_day(d, "expected_days") for d in expected_days]
        expected = set(calendar)
        if not calendar or calendar[0] <= old or calendar[-1] != day or calendar != sorted(expected):
            raise ValueError("expected_days: INVALID_SESSION_WINDOW")
    paths, entries = _nominal(old, new, security_id, day, rows)
    tables, owners = _action_index(old, day, actions)
    candidates = _event_candidates(old, new, security_id, day, tables, owners, entries)
    entry = entries[old]["date"] if old in entries else None
    quantity, previous_factor = None, None
    first_basis_gap = None
    events, basis_linked, basis_repaired, cash_linked, cash_repairs, cash_unresolved = [], [], [], [], [], []
    for d in sorted(expected | set(paths) | set(candidates) | {day} | ({entry} if entry else set())):
        obs = paths.get(d)
        if d in expected and obs is None:
            quantity = None
        current = candidates.get(d, ())
        ownership = ("ENTRY_EXCLUDED" if d == entry else "OLD_HOLDER"
                     if entry is not None and entry < d else "UNKNOWN")
        units = [e for e in current if e["kind"] in ("split", "distribution_notice")]
        distributions = [e for e in current if e["kind"] == "distribution"]
        quotes_flag = obs is not None and obs.get("basis_failure") is True
        factor = _number(obs.get("factor"), positive=True) if obs is not None else None
        ambiguous_order = len(units) > 1 or bool(units) and bool(distributions)
        basis_documented = len(units) == 1 and units[0]["ratio"] is not None and not ambiguous_order
        for e in current:
            order_unknown = quotes_flag or bool(units) or (e["cash"] and bool(distributions))
            events.append(_entitlement(e, ownership, quantity, order_unknown, day))
        if entry is None or d < entry:
            continue

        blocked = ((quotes_flag or units) and not basis_documented
                   or obs is None or obs.get("basis_failure") is None
                   or factor is None and not basis_documented)
        moved_without_terms = (previous_factor is not None and factor is not None
                               and factor != previous_factor and not basis_documented)
        if quotes_flag and units and units[0]["link_issue"] != "UNPROVED_SPLIT_LINK":
            basis_linked.append(d)
        if quotes_flag and basis_documented and (quantity is not None or d == entry):
            basis_repaired.append(d)
        if blocked or moved_without_terms:
            quantity = None
            first_basis_gap = first_basis_gap or d
        elif d == entry:
            quantity = Fraction(1)
        elif quantity is not None and basis_documented:
            quantity *= units[0]["ratio"]
        if factor is not None:
            previous_factor = factor

        if entry < d:
            dividends = [e for e in current if e["cash"]]
            raw_flag = obs.get("cash_failure") if obs is not None else None
            raw_issue = raw_flag is True
            unknown_flag = obs is not None and raw_flag is None and (expected_days is None or d in expected)
            if raw_issue and dividends and dividends[0]["anchored"]:
                cash_linked.append(d)
            full = bool(dividends) and all(e["rate"] is not None and e["term"] not in (None, OUTSIDE) for e in dividends)
            if raw_issue and full:
                cash_repairs.append(d)
            if (raw_issue or unknown_flag or dividends) and not full:
                cash_unresolved.append(d)

    basis = "OK" if quantity is not None else UNKNOWN
    reason = ("NO_OLD_ENTRY" if entry is None else "BASIS_UNRESOLVED" if basis == UNKNOWN
              else "CASH_TERMS_UNRESOLVED" if cash_unresolved else "OK")
    return dict(
        events=events, basis=basis, spendable=UNKNOWN, reason=reason,
        old_quantity=quantity, entry_day=entry, first_basis_gap=first_basis_gap,
        basis_flag_linked=basis_linked, basis_flag_repaired=basis_repaired,
        cash_flag_linked=cash_linked, cash_terms_repaired=cash_repairs,
        cash_terms_unresolved=cash_unresolved if entry is not None else None,
        carried=[(e["day"], e["kind"]) for e in events
                 if e["amount_usd"] is not None or e["stock_entitlement"] is not None],
        pending_claims=[
            dict(day=e["day"], kind=e["kind"], amount_usd=e["amount_usd"],
                 payable_on=e["payable_on"], reason=e["reason"], receipt=UNKNOWN)
            for e in events if e["ownership"] == "OLD_HOLDER" and e["kind"] in ("dividend", "distribution")
        ],
        actual_receipt=UNKNOWN,
    )

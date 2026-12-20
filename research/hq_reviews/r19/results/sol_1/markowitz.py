"""Проверка опубликованных вариантов целых количеств Марковица из N3"""

from __future__ import annotations

from collections import defaultdict
import csv
from decimal import Context, Decimal as D, ROUND_HALF_EVEN, localcontext
from fractions import Fraction as F
import json
from pathlib import Path


N3 = "research/mop_dynamic_policy/markowitz_kkt_n3/results/lots.csv"
M2 = "S09_M2/boundary.json"
VARIANTS = tuple((method, representation)
                 for method in ("separate", "once")
                 for representation in ("exact", "binary64"))
ARCHIVE = ("ticker", "held", "effective_lot_mark_usd", "archive_weight",
           "archive_target_lots", "archive_raw_signed", "archive_submission", "archive_limit")
JANUARY = "2020-01-31"
JANUARY_IDS = {"CUSIP.713448108", "CUSIP.760759100", "CUSIP.92343V104"}
ORDER_CONTEXT = Context(prec=40, rounding=ROUND_HALF_EVEN)


def require(ok, message):
    if not ok:
        raise ValueError(message)


def whole(value):
    count = F(value)
    require(count.denominator == 1, f"Дробное количество N3: {value}")
    return count.numerator


def groups_from(root):
    groups = defaultdict(dict)
    with (root / N3).open(encoding="utf-8", newline="") as file:
        for row in csv.DictReader(file):
            signal = row["signal"]
            require("2019-12-31" <= signal <= "2020-11-30", f"Сигнал за пределами R19: {signal}")
            key = ("M", signal, row["security_id"])
            variant = (row["interpolation"], row["current_representation"])
            require(variant in VARIANTS and variant not in groups[key],
                    f"Лишний или повторный вариант N3: {key} {variant}")
            groups[key][variant] = row
    return groups


def navs_from(groups, common_nav):
    """Точное равенство на изломе раскрывает NAV только для удостоверенного HOLD"""

    navs = {JANUARY: common_nav}
    require(common_nav > 0, "Некорректный общий январский NAV M2")
    for key, group in groups.items():
        for variant, row in group.items():
            if (variant[1] != "exact" or row["status"] != "CERTIFIED" or
                    row["classification"] != "hold_interior"):
                continue
            weight, held, mark = F(row["exact_target_fraction"]), whole(row["held"]), F(row["effective_lot_mark_usd"])
            require(weight > 0 and held > 0 and mark > 0 and F(row["hold_slack"]) > 0,
                    f"Некорректное свидетельство строгого удержания N3: {key} {variant}")
            implied = held * mark / weight
            require(implied == navs.setdefault(key[1], implied),
                    f"Разный NAV при одном сигнале N3: {key} {variant}")
    return navs


def decimal_count(nav, mark, weight):
    with localcontext(ORDER_CONTEXT):
        nav_decimal = D(nav.numerator) / D(nav.denominator)
        mark_decimal = D(mark.numerator) / D(mark.denominator)
        return int(nav_decimal * D(weight) / mark_decimal)


def check_limit(price, sent, limit):
    if not sent:
        return limit is None
    if sent < 0:
        value = price * 95
        cents = -(-value.numerator // value.denominator)
    else:
        value = price * 105
        cents = value.numerator // value.denominator
    return limit == F(cents, 100)


def money_shares(weight, nav, mark):
    if weight == 0:
        return F(0)
    return weight * nav / mark if nav is not None else None


def normalize(group, key, nav):
    base = next(iter(group.values()))
    require(all(row[k] == base[k] for row in group.values() for k in ARCHIVE),
            f"Разные архивные поля между вариантами N3: {key}")
    held = whole(base["held"])
    mark = F(base["effective_lot_mark_usd"])
    archive_weight = F(base["archive_weight"])
    archive_target = whole(base["archive_target_lots"])
    archive_raw = whole(base["archive_raw_signed"])
    archive_sent = whole(base["archive_submission"])
    archive_limit = F(base["archive_limit"]) if base["archive_limit"] else None
    require(held >= 0 and mark > 0 and archive_weight >= 0 and archive_target >= 0,
            f"Недопустимая архивная позиция N3: {key}")
    require(archive_target - held == archive_raw, f"Архивная цель и сырое изменение расходятся N3: {key}")
    require((archive_raw <= 0 and archive_sent == archive_raw) or
            (archive_raw > 0 and 0 <= archive_sent <= archive_raw),
            f"Архивная подача не следует из сырого количества N3: {key}")
    require(check_limit(mark, archive_sent, archive_limit), f"Архивный лимит N3: {key}")
    if nav is not None:
        require(decimal_count(nav, mark, base["archive_weight"]) == archive_target,
                f"Архивный целый лот при Decimal(40) расходится N3: {key}")

    lots = dict.fromkeys(VARIANTS)
    nearest = dict.fromkeys(VARIANTS)
    weights = dict.fromkeys(VARIANTS)
    shares = dict.fromkeys(VARIANTS)
    classifications, holds, exact_orders = [], [], []
    for variant, row in group.items():
        if row["status"] != "CERTIFIED":
            continue
        description = (key, variant)
        weight = F(row["exact_target_fraction"])
        lot = whole(row["exact_target_lots"])
        text_lot = whole(row["nearest_target_lots"])
        raw = whole(row["exact_raw_signed"])
        sent = whole(row["exact_submission"])
        limit = F(row["exact_limit"]) if row["exact_limit"] else None
        text_raw = whole(row["nearest_raw_signed"])
        text_sent = whole(row["nearest_submission"])
        text_limit = F(row["nearest_limit"]) if row["nearest_limit"] else None
        require(0 <= weight <= 1 and lot >= 0 and text_lot >= 0,
                f"Недопустимая сертифицированная цель N3: {description}")
        require(raw == lot - held and text_raw == text_lot - held,
                f"Сырой лот и изменение позиции расходятся N3: {description}")
        require(((raw <= 0 and sent == raw) or (raw > 0 and 0 <= sent <= raw)) and
                ((text_raw <= 0 and text_sent == text_raw) or (text_raw > 0 and 0 <= text_sent <= text_raw)),
                f"Подача не следует из сертифицированного количества N3: {description}")
        require(check_limit(mark, sent, limit) and check_limit(mark, text_sent, text_limit),
                f"Сертифицированный лимит N3: {description}")
        require(D(row["nearest_binary64_weight"]) == D(str(float(weight))),
                f"Десятичная запись ближайшего binary64 расходится N3: {description}")
        amount = money_shares(weight, nav, mark)
        if amount is not None:
            require(lot <= amount < lot + 1, f"Точная цель вне полуоткрытой ячейки N3: {description}")
        if nav is not None:
            require(decimal_count(nav, mark, row["nearest_binary64_weight"]) == text_lot,
                    f"Ближайший binary64 через Decimal(40) расходится N3: {description}")

        classification = row["classification"]
        require(classification in {"hold_interior", "hold_boundary", "buy", "sell", "zero", "exit"},
                f"Неизвестный класс сертификата N3: {description}")
        if classification in {"zero", "exit"}:
            require(weight == lot == text_lot == 0, f"Нулевая цель или выход не равен нулю N3: {description}")
        if classification == "exit":
            require(held > 0 and raw == sent == -held, f"Не подтвержден полный выход N3: {description}")
        if classification == "hold_interior":
            require(nav is not None and held > 0 and row["face_label"] == "hold",
                    f"Не подтверждено исходное состояние строгого удержания N3: {description}")
            physical = held * mark / nav
            current = physical if variant[1] == "exact" else F(float(physical))
            margin = F(row["hold_slack"])
            require(weight == current and margin > 0,
                    f"Потерян излом или положительный запас удержания N3: {description}")
            holds.append(margin)
        if variant[1] == "exact":
            exact_orders.append((raw, sent, limit))
        lots[variant], nearest[variant], weights[variant], shares[variant] = lot, text_lot, weight, amount
        classifications.append("HOLD" if classification == "hold_interior" else classification.upper())

    classified = set(classifications)
    labels = "|".join(sorted(classified)) or "UNKNOWN"
    certified = all(lot is not None for lot in lots.values())
    proven_hold = certified and len(holds) == len(VARIANTS)
    common_lot = next(iter(lots.values())) if certified and len(set(lots.values())) == 1 else None
    rule = "HOLD" if proven_hold else "CELL" if common_lot is not None else "UNKNOWN"
    quantity = held if proven_hold else common_lot
    control_raw = control_sent = control_limit = None
    if quantity is None:
        reason = "Нет полной четверки сертификатов N3" if not certified else "Разные целые вне доказанного HOLD"
    elif len(exact_orders) != 2 or len(set(exact_orders)) != 1:
        reason = "Целая цель доказана, но точные подачи по интерполяциям расходятся"
    else:
        control_raw, control_sent, control_limit = exact_orders[0]
        require(control_raw == quantity - held, f"Контрольный сырой лот не следует из правила N3: {key}")
        reason = "Четыре строгих равенства текущей доле" if proven_hold else "Один целый лот во всех четырех вариантах"

    values = tuple(shares.values())
    return {
        "ticker": base["ticker"], "held": held, "mark": mark, "archive_weight": archive_weight,
        "archive_target": archive_target, "archive_raw": archive_raw, "archive_sent": archive_sent,
        "archive_limit": archive_limit, "lots": lots, "nominal_text": nearest,
        "classification": labels, "proven_hold": proven_hold,
        "proof_status": "CERTIFIED" if certified else "UNKNOWN", "source_rule": rule,
        "source_quantity": quantity, "shares_lower": min(values) if all(v is not None for v in values) else None,
        "shares_upper": max(values) if all(v is not None for v in values) else None,
        "archived_shares": money_shares(archive_weight, nav, mark),
        "margin_min": min(holds) if proven_hold else None,
        "control_raw": control_raw, "control_sent": control_sent, "control_limit": control_limit,
        "near_r15": None, "reason": reason, "shares_by_case": shares, "nav_exact": nav, "weights": weights,
        "nav_reason": None if nav is not None else "В разрешенных входах нет подтверждения NAV для сигнала",
        "proof_rows": len(group),
    }


def load(root: Path):
    root = Path(root)
    groups = groups_from(root)
    boundary = json.loads((root / M2).read_bytes())
    navs = navs_from(groups, F(boundary["common_NAV_USD"]))
    return {key: normalize(group, key, navs.get(key[1])) for key, group in sorted(groups.items())}


def january(root: Path, evidence):
    """Сверка первого измененного пакета M2 без чтения исполнений"""

    boundary = json.loads((Path(root) / M2).read_bytes())
    require(boundary["changes"]["submitted"]["first"] == JANUARY, "Изменился сигнал сравнения M2")
    common_nav = F(boundary["common_NAV_USD"])
    cases = boundary["integer_boundaries"]
    require(len(cases) == len(JANUARY_IDS) and {r["security_id"] for r in cases} == JANUARY_IDS,
            "Изменились три расходящиеся строки M2")
    out = []
    for case in cases:
        key = ("M", JANUARY, case["security_id"])
        row = evidence[key]
        held, mark = row["held"], row["mark"]
        require(row["proven_hold"] and row["source_quantity"] == held and row["nav_exact"] == common_nav and
                held == whole(case["prior_units"]), f"Январская общая позиция M2/N3: {key}")
        distances = [F(case[version]["distance_USD"]) for version in ("archived", "observed")]
        quantities = [whole(case[version]["order_shares"]) for version in ("archived", "observed")]
        require(common_nav * row["archive_weight"] - held * mark == distances[0],
                f"Архивное расстояние до границы M2/N3: {key}")
        require(row["archive_raw"] == row["archive_sent"] == quantities[0] and quantities[0] != quantities[1],
                f"Архивный сырой лот или подача M2/N3: {key}")
        for distance, qty in zip(distances, quantities, strict=True):
            ratio = held + distance / mark
            require(qty == ratio.numerator // ratio.denominator - held,
                    f"Сторона целой границы M2 расходится: {key}")
        out.append({
            "model": key[0], "signal": key[1], "security_id": key[2], "ticker": row["ticker"],
            "held": held, "mark_usd": mark, "common_nav_usd": common_nav,
            "archive_distance_usd": distances[0], "m2_distance_usd": distances[1],
            "archive_raw": quantities[0], "archive_sent": row["archive_sent"],
            "m2_sent": quantities[1], "control_target": row["source_quantity"],
            "control_raw": row["control_raw"], "control_sent": row["control_sent"],
        })
    return out

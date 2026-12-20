"""Read the pinned M4 Kelly quantity evidence after its SHA-256 gate"""

import csv
from collections import defaultdict
from datetime import date
from fractions import Fraction as F
from math import ceil, floor
from pathlib import Path


LOTS = Path("S09_M4/lots.csv")
CASES = {
    ("separate", "exact"): "sep_exact_lots",
    ("separate", "binary64"): "sep_binary_lots",
    ("once", "exact"): "once_exact_lots",
    ("once", "binary64"): "once_binary_lots",
}
COLUMNS = (
    "model", "signal", "security_id", "ticker", "held", "price", "face", "classification",
    "near_r15", "exact_delta", "binary_ratio_delta", "binary_text_delta", "archive_raw",
    "archive_sent", "rule", "quantity", "control_raw", "control_sent", "archive_limit",
    "control_limit", "reason", "margin_min", "shares_lower", "shares_upper", "archived_shares",
    *CASES.values(),
)


def need(ok, key, reason):
    if not ok:
        raise ValueError(f"{LOTS.as_posix()} {key}: {reason}")


def optional_whole(value):
    return int(value) if value else None


def optional_fraction(value):
    return F(value) if value else None


def check_order(key, label, held, mark, raw, sent, limit):
    need(raw >= -held, key, f"{label} продажа больше позиции")
    need(sent == raw if raw <= 0 else 0 <= sent <= raw, key, f"{label} направление или величина подачи")
    if sent == 0:
        rounded = None
    elif sent < 0:
        rounded = F(ceil(95 * mark), 100)
    else:
        rounded = F(floor(105 * mark), 100)
    need(limit == rounded, key, f"{label} центовый лимит")


def proof_problem(row, held, lots, lower, upper, margin, quantity):
    if row["rule"] not in ("HOLD", "CELL"):
        return row["reason"] or "нет принятого правила в M4"
    if any(value is None for value in (*lots.values(), lower, upper, quantity)):
        return "неполная четверка целых или границы M4"
    if not 0 <= lower <= upper or any(
        not floor(lower) <= value <= floor(upper) for value in lots.values()
    ):
        return "четверка целых расходится с границами M4"
    if row["rule"] == "CELL":
        if row["classification"] == "HOLD":
            return "сертификат удержания не согласован с правилом ячейки"
        if set(lots.values()) != {quantity} or not quantity <= lower <= upper < quantity + 1:
            return "интервал не укладывается в одну полуоткрытую ячейку"
        classification = row["classification"]
        if classification in ("ZERO", "EXIT", "LIQUIDATE"):
            if quantity != 0 or lower != 0 or (held == 0) != (classification == "ZERO"):
                return "нулевая цель или исходная позиция расходится с классификацией M4"
        elif classification not in ("BUY", "SELL"):
            return "не подтвержден класс целевой координаты M4"
        return ""
    ratio = optional_whole(row["binary_ratio_delta"])
    if (
        row["classification"] != "HOLD" or row["face"] != "hold" or held <= 0
        or quantity != held or not lower <= held <= upper or optional_whole(row["exact_delta"]) != 0
        or margin is None or margin <= 0 or ratio is None
        or any(lots[interpolation, "exact"] != held
               or lots[interpolation, "binary64"] != held + ratio
               for interpolation in ("separate", "once"))
    ):
        return "четыре представления не подтверждают удержание с положительным запасом"
    return ""


def normalize(row):
    """Preserve archived orders and certify the half-open cell or the hold equality"""
    key = row["model"], row["signal"], row["security_id"]
    need(key[0] in ("H", "B") and key[2], key, "неверный ключ книги")
    need(date.fromisoformat(key[1]).isoformat() == key[1], key, "неверная дата")
    held, mark = int(row["held"]), F(row["price"])
    need(held >= 0 and mark > 0, key, "неверное исходное состояние")
    archive_raw, archive_sent = int(row["archive_raw"]), int(row["archive_sent"])
    archive_limit = optional_fraction(row["archive_limit"])
    check_order(key, "архив", held, mark, archive_raw, archive_sent, archive_limit)
    archived_shares = F(row["archived_shares"])
    archive_target = held + archive_raw
    need(archive_target >= 0 and floor(archived_shares) == archive_target, key,
         "архивная дробь не дает сохраненное целое")

    lots = {case: optional_whole(row[column]) for case, column in CASES.items()}
    lower, upper, margin = (optional_fraction(row[k])
                            for k in ("shares_lower", "shares_upper", "margin_min"))
    quantity, control_raw, control_sent = (optional_whole(row[k])
                                          for k in ("quantity", "control_raw", "control_sent"))
    control_limit = optional_fraction(row["control_limit"])
    problem = proof_problem(row, held, lots, lower, upper, margin, quantity)
    if not problem:
        need(control_raw == quantity - held and control_sent is not None, key,
             "расхождение с контрольной подачей M4")
        check_order(key, "контроль", held, mark, control_raw, control_sent, control_limit)

    hold = not problem and row["rule"] == "HOLD"
    text_delta = optional_whole(row["binary_text_delta"]) if hold else None
    text_lots = held + text_delta if text_delta is not None else None
    need(text_lots is None or text_lots >= 0, key, "неверное целое из десятичной записи")
    need(row["near_r15"] in ("", "0", "1"), key, "неверный флаг R15")
    return key, {
        "ticker": row["ticker"],
        "held": held,
        "mark": mark,
        "archive_target": archive_target,
        "archive_raw": archive_raw,
        "archive_sent": archive_sent,
        "archive_limit": archive_limit,
        "lots": lots,
        # Для HOLD округляется одна и та же текущая доля в обеих интерполяциях
        "nominal_text": dict.fromkeys(CASES, text_lots),
        "shares_by_case": {case: F(held) if hold and case[1] == "exact" else None for case in CASES},
        "classification": row["classification"],
        "proven_hold": hold,
        "proof_status": "UNKNOWN" if problem else "CERTIFIED",
        "source_rule": row["rule"],
        "source_quantity": quantity,
        "shares_lower": lower,
        "shares_upper": upper,
        "archived_shares": archived_shares,
        "margin_min": margin,
        "control_raw": control_raw,
        "control_sent": control_sent,
        "control_limit": control_limit,
        "near_r15": bool(int(row["near_r15"])) if row["near_r15"] else None,
        "reason": problem,
    }


def load(root: Path):
    result, signals = {}, defaultdict(set)
    with (root / LOTS).open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        need(tuple(reader.fieldnames or ()) == COLUMNS, (), "изменился состав колонок")
        for row in reader:
            need(None not in row and None not in row.values(), reader.line_num, "поврежденная строка CSV")
            key, record = normalize(row)
            need(key not in result, key, "повтор ключа")
            result[key] = record
            signals[key[0]].add(key[1])
    need(len(result) == 440, (), f"440 ключей ожидалось, получено {len(result)}")
    need(set(signals) == {"H", "B"} and signals["H"] == signals["B"] and len(signals["H"]) == 12,
         (), "ожидались 12 общих сигналов H и B")
    need((min(signals["H"]), max(signals["H"])) == ("2019-12-31", "2020-11-30"),
         (), "изменились границы сигналов H и B")
    return result

"""Вход дневного счета из сохраненных проводок или подтверждаемых условий"""

import importlib.util
import sys
from collections import defaultdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("r120_income", HERE.parent / "r120/results/sol_2/api.py")
ledger = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = ledger
spec.loader.exec_module(ledger)


def posting(model, day, earned, paid, rights, uncertain, unpaid):
    return {
        "model": model,
        "date": day,
        "known_earned_micro": int(earned),
        "known_paid_micro": int(paid),
        "known_rights_micro": int(rights),
        "rights_unknown": uncertain,
        "cash_unknown": unpaid,
    }


def recorded(calendar, entries):
    """Только сумма записи в дату ее появления. Проценты и даты из нее не выводятся"""
    due = defaultdict(list)
    for r in entries:
        due[r["model"], r["date"]].append(r)
    out = []
    claims = {}
    for m, t in sorted((d["model"], d["date"]) for d in calendar):
        earned = paid = 0
        for r in sorted(due.pop((m, t), []), key=lambda v: v["kind"]):
            key = m, r["issue"], r["origin"]
            n = int(r["amount_micro"])
            if r["kind"] == "earned" and r["origin"] == t and key not in claims:
                claims[key] = n
                earned += n
            elif r["kind"] == "paid" and claims.pop(key, None) == n:
                paid += n
            else:
                raise ValueError(f"STOP Неизвестная или повторная запись {key}")
        out.append(
            posting(m, t, earned, paid, sum(v for k, v in claims.items() if k[0] == m), False, False)
        )
    if due:
        raise ValueError("STOP Проводка за пределами календаря")
    return out


def documented(calendar, accruals, settlements, patches):
    """Положительные суммы без независимой ставки не попадают в известную часть"""
    daily, keys, verified = ledger.ledger_with_audit(accruals, settlements, calendar, patches)
    earned = defaultdict(int)
    for k in keys:
        v = k["accrued_micro"]
        if v is not None:
            earned[k["model"], k["origin"]] += v
    cash_unknown = defaultdict(bool)
    result = []
    for d, known in zip(daily, verified, strict=True):
        m, t = d["model"], d["date"]
        cash_unknown[m] |= d["paid_micro"] is None
        result.append(
            posting(
                m,
                t,
                earned[m, t],
                known["known_paid_micro"],
                known["known_rights_micro"],
                bool(d["unknown_open"]),
                cash_unknown[m],
            )
        )
    return result, keys

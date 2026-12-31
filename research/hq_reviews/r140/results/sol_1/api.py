"""Документальные границы квот S01"""

import re
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from catalog import S01, SCOPE, attempt_rows, charge_rows, other_evidence, require
from sources import Sources


def quota(cap, used_min, used_max, demand):
    """Остаток, гарантированный подтвержденной верхней границей расхода"""
    if not (cap >= 0 and used_min >= 0 and demand > 0 and (used_max is None or used_max >= used_min)):
        raise ValueError("Невозможные границы расхода")
    remaining = (max(0, cap - used_max) if used_max is not None
                 else 0 if used_min >= cap else None)
    if used_min + demand > cap:
        fits = False
    elif used_max is not None and used_max + demand <= cap:
        fits = True
    else:
        fits = None
    return dict(cap=cap, used_min=used_min, used_max=used_max, remaining=remaining, fits_three=fits)


def audit(root):
    src = Sources(root)
    budget_line, passport = src.find(S01, "| Выбор и бюджет |")
    limits = re.search(r"До (\d+) разработочных конфигураций.*До шести вариантов", budget_line)
    require(limits is not None and "включая ошибки" in budget_line, "Паспорт не подтверждает обе квоты")
    scope_note = src.find(SCOPE, "Это предварительная опись")[1]
    caps, needed = dict(policies=int(limits[1]), rebalance=6), dict(policies=3, rebalance=1)
    attempts, units, other = attempt_rows(src), charge_rows(src), other_evidence(src)
    balances, within_register = {}, {}
    for kind in caps:
        identified = [r for r in units if r["quota"] == kind]
        count = sum(r["classification"] == "CONFIRMED" for r in identified)
        balances[kind] = quota(caps[kind], count, None, needed[kind])
        within_register[kind] = dict(
            conditional_used_max=len(identified), disputed=len(identified) - count,
            remaining_at_most=max(0, caps[kind] - count), required=needed[kind],
        )
    return dict(
        scope=dict(records=len(attempts), authorized_documents=len(src.hashes),
                   evidence_documents=len(src.content), global_register_complete=False,
                   passport=passport, prior_inventory=scope_note),
        status="STOP" if any(q["fits_three"] is False for q in balances.values()) else "UNKNOWN",
        budget=balances,
        within_register=within_register,
        attempts=attempts,
        units=units,
        other_evidence=other,
    )


def budget(root):
    """Две квоты для трех новых полных политик и одного общего правила"""
    return audit(root)["budget"]

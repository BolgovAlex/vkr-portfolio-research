"""Свидетельства разных спецификаций и границы расхода S01"""

from collections import Counter
import hashlib
import json
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
ROLES = ("astra", "sol_1", "sol_2", "sol_3", "sol_4")
LEVELS = {"IN", "MAYBE", "OUT"}
STATES = {"RUN", "ERROR", "REPEAT", "FIXED", "TEST", "LOCAL", "PLAN", "UNKNOWN"}
FIELDS = {
    "method": "kelly markowitz path_log path_mean adaptive_kelly scaled_kelly scaled_markowitz equal cash".split(),
    "forecast": "historical boosting recent_mean".split(),
    "universe": "low_volatility identifier broad".split(),
    "shares": "whole fractional".split(),
    "rule": "monthly quarterly weekly_guard daily_guard band_02 band_05 utility_0 utility_5bp utility_10bp".split(),
}
NUMERIC = ("gamma", "fee_bp", "lookback_months")
AXES = tuple(FIELDS) + NUMERIC
LIMIT = {"policies": 24, "rules": 6}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sources(role, root=None):
    """Только закрепленные публичные документы этой роли"""
    require(role in ROLES, "Роль")
    base = Path(root) if root is not None else HERE.parents[2]
    items = json.loads((HERE / "catalog.json").read_text())
    docs = {}
    for item in items:
        if item["role"] not in (role, "common"):
            continue
        name = item["path"]
        require(
            not Path(name).is_absolute()
            and ".." not in Path(name).parts
            and name not in docs,
            "Путь",
        )
        data = (base / name).read_bytes()
        require(hashlib.sha256(data).hexdigest() == item["sha256"], "Версия документа")
        docs[name] = data.decode("utf-8")
    return docs


def validate(rows, known):
    """Каждая заявленная единица имеет источник и однозначную трактовку повторов"""
    seen = set()
    units = {}
    starts = set()
    for r in rows:
        require(
            set(r) == {"event", "unit", "status", "scope", "spec", "refs", "why"},
            "Поля",
        )
        eid, unit = r["event"], r["unit"]
        require(
            all(re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,119}", s) for s in (eid, unit)),
            "Идентификатор",
        )
        require(eid not in seen, "Повтор события")
        seen.add(eid)
        state, level, spec = r["status"], r["scope"], r["spec"]
        require(state in STATES and level in LEVELS, "Статус")
        require(
            level == "OUT" or state in {"RUN", "ERROR", "REPEAT", "UNKNOWN"},
            "Граница опыта",
        )
        require(level != "IN" or state != "UNKNOWN", "Старт")
        require(isinstance(spec, dict) and set(spec) <= set(AXES), "Признаки")
        for field, v in spec.items():
            if field in FIELDS:
                require(v in FIELDS[field], "Справочник")
            else:
                require(
                    type(v) is int and v >= (0 if field == "fee_bp" else 1),
                    "Числовой признак",
                )
        require(
            "gamma" not in spec or spec.get("method") == "markowitz",
            "Параметр контроля",
        )
        require(
            isinstance(r["why"], str)
            and r["why"].strip()
            and isinstance(r["refs"], list)
            and r["refs"]
            and set(r["refs"]) <= set(known),
            "Доказательство",
        )
        if level == "OUT":
            continue
        require(
            units.setdefault(unit, (level, spec)) == (level, spec), "Конфликт повтора"
        )
        if state != "REPEAT":
            require(unit not in starts, "Второй старт одной единицы")
            starts.add(unit)
    require(seen and starts == set(units), "Нет исходной попытки")
    return units


def different(left, right, axes):
    return any(s in left and s in right and left[s] != right[s] for s in axes)


def witness(proven, axes):
    """Сохраняем один свидетель на проекцию, объединяем только явно различные"""
    unique = {}
    for key, spec in sorted(proven.items()):
        proj = tuple((s, spec[s]) for s in axes if s in spec)
        unique.setdefault(proj, key)
    candidates = list(unique.values())
    ranked = sorted(
        candidates,
        key=lambda i: (
            -sum(different(proven[i], proven[j], axes) for j in candidates),
            i,
        ),
    )
    best = []
    for order in (ranked, candidates, list(reversed(ranked))):
        selected = []
        for i in order:
            if all(different(proven[i], proven[j], axes) for j in selected):
                selected.append(i)
        if len(selected) > len(best):
            best = selected
    return sorted(best)


def budget(parts):
    """Объединить по ролям. Одинаковые буквы в разных сериях не доказывают тождество"""
    units = {}
    tally = Counter()
    for role, rows in parts.items():
        require(role in ROLES, "Серия")
        allowed = {
            item["path"]
            for item in json.loads((HERE / "catalog.json").read_text())
            if item["role"] in (role, "common")
        }
        for key, pair in validate(rows, allowed).items():
            units[role + "/" + key] = pair
        tally.update(r["status"] for r in rows)
    proven = {k: s for k, (level, s) in units.items() if level == "IN"}
    answer = dict(
        events=sum(tally.values()),
        status=dict(sorted(tally.items())),
        certain_units=len(proven),
        possible_units=len(units) - len(proven),
    )
    for label, axes in (("policies", AXES), ("rules", ("rule",))):
        keys = witness(proven, axes)
        if label == "policies":
            upper = len(units)
        else:
            # Только календарные правила без дополнительного триггера даны полностью
            rules = [s.get("rule") for _, s in units.values()]
            plain = {"monthly", "quarterly"}
            upper = len(plain.intersection(rules)) + sum(
                rule not in plain for rule in rules
            )
        lower = len(keys)
        require(lower <= upper, "Несогласованные границы")
        cap = LIMIT[label]
        answer[label] = dict(
            lower=lower,
            listed_upper=upper,
            global_upper=None,
            witness=keys,
            at_most_free=max(0, cap - lower),
            status="CONFLICT" if lower > cap else "FULL" if lower == cap else "UNKNOWN",
        )
    return answer

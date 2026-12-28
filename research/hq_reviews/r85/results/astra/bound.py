"""Верхние границы Келли на одном датированном прогнозе США, без данных счета."""

from fractions import Fraction as Q
from hashlib import sha256
from importlib import import_module, util
import json
from pathlib import Path
import sys

F = Q(3, 10_000)
FLOOR = 1 - Q(14, 5) * F
K = F / (1 - Q(4, 5) * F)
CAPITAL = K / (1 - K / 10)
VARIANTS = ("BOX", "TOTAL")
MODES = ("separate", "once")
METHOD = {"H": "history", "B": "boosted_market"}
FIELDS = "year signal model security_id variant ordinal separate_sha256 once_sha256 upper_separate upper_once upper status".split()
EXTRA = "capital mean_separate correction_separate mean_once correction_once reason".split()


def _dependencies():
    """Только проверка прогнозов R66 и привязка кодов к датам R83."""
    reviews = Path(__file__).resolve().parents[3]
    package = reviews / "r66/results/astra/kelly"
    seals = reviews / "r83/results/astra/seals.py"
    pins = {
        package / "__init__.py": "6670189b59b4a3ce2394b99f9d4904d55f1f8d58de5eecd4abfe98767ba59a71",
        package / "common.py": "1e5e961ca8142fe1ad8c19654fd594fe909512ecfd299f0950e13f5b39319909",
        package / "scenarios.py": "9f4c395120d3b50ffb7eacc265baa96d8b05062127eeffcc61ff5f8fee2a4a23",
        package / "task.py": "80375ff77bbb4f6e457b734d3f8dbd982f1e1b588bf5254712ec365bf52024aa",
        seals: "71c347ec0c65fe9da99deab0c59d6de4b8dfcdc41e7f2d942182a8bd946e13a5",
    }
    for path, digest in pins.items():
        if path.resolve() != path or sha256(path.read_bytes()).hexdigest() != digest:
            raise ImportError(path.name)
    name = "_r85_astra_" + str(id(pins))
    spec = util.spec_from_file_location(name, package / "__init__.py")
    if spec is None or spec.loader is None:
        raise ImportError("R66")
    pkg = util.module_from_spec(spec)
    sys.modules[name] = pkg
    spec.loader.exec_module(pkg)
    check = import_module(name + ".task").forecast
    spec = util.spec_from_file_location(name + "_seals", seals)
    if spec is None or spec.loader is None:
        raise ImportError("R83")
    data = util.module_from_spec(spec)
    spec.loader.exec_module(data)
    return check, data.SEALED


_forecast, _seals = _dependencies()


def ceiling(x, places=40):
    """Точное деление с округлением вверх, в том числе для x < 0."""
    scale = 10 ** places
    n = -((-x.numerator * scale) // x.denominator)
    if n == 0 and x < 0:
        return str(x)  # очень малый строгий предел сохраняется дробью
    return f"{'-' if n < 0 else ''}{abs(n) // scale}.{abs(n) % scale:0{places}d}"


def support(values, variant):
    """Величина 10 S на общем целочисленном масштабе строки."""
    if variant == "BOX":
        return sum(sorted((v for v in values if v > 0), reverse=True)[:8])
    if variant == "TOTAL":
        return 8 * max(0, max(values))
    raise ValueError("variant")


def estimate(matrix, variant):
    """Двоичные дроби приводятся к целым с общим знаменателем внутри строки."""
    if len(matrix) != 60 or any(len(row) != 16 for row in matrix):
        raise ValueError("60 x 16")
    sums, means = [Q(0)] * 16, [Q(0)] * 16
    floor = Q(1)
    for row in matrix:
        ratios = [r.as_integer_ratio() for r in row]
        scale = max(d for _, d in ratios)
        raw = [n * (scale // d) for n, d in ratios]
        base = 10 * scale
        # Для области логарифма нужны все 16 столбцов, в том числе удаляемый
        minimum = base - support([-v for v in raw], variant)
        if minimum <= 0:
            return None
        floor = min(floor, FLOOR * Q(minimum, base))
        for i, ri in enumerate(raw):
            others = raw[:i] + raw[i+1:]
            if ri >= 0:
                denominator = base - support([-v for v in others], variant)
            else:
                denominator = base + support(others, variant)
            sums[i] += Q(10 * ri, denominator)
            means[i] += Q(ri, scale)
    return {
        "floor": floor,
        "columns": [(mean / 60, (value - mean) / 60, CAPITAL + value / 60)
                    for mean, value in zip(means, sums)],
    }


def _stop(key, reason):
    return {"status": "STOP", "issues": [{"key": key, "reason": reason}]}


def _snapshot(query):
    if type(query) is not dict or set(query) != {
        "year", "signal", "date", "model", "schedule", "active", "snapshot"
    }:
        raise ValueError("one dated query")
    model, signal = query["model"], query["signal"]
    snapshot, ids = query["snapshot"], query["active"]
    if query["date"] != signal or model not in METHOD or query["year"] not in ("2019", "2021"):
        raise ValueError("date or model")
    if type(snapshot) is not dict or set(snapshot) != {"forecast", "matrix_sha256"}:
        raise ValueError("one method")
    doc = snapshot["forecast"]
    if type(ids) is not list or ids != doc["ids"] or len(ids) != 16 or len(set(ids)) != 16:
        raise ValueError("ordered active keys")
    matrices = _forecast((model, signal), doc, snapshot["matrix_sha256"])
    # Хеш чисел не выявляет синхронное переименование кодов в двух списках
    encoded = json.dumps(query, sort_keys=True, ensure_ascii=False,
                         allow_nan=False, separators=(",", ":")).encode("utf-8")
    if sha256(encoded).hexdigest() not in _seals:
        raise ValueError("unbound window or snapshot")
    return matrices


def analyze(query):
    """Формат входа R83 Astra, строго одна дата и один метод."""
    key = "query"
    try:
        if type(query) is dict:
            key = "/".join(str(query.get(k, "?")) for k in ("year", "signal", "model"))
        matrices = _snapshot(query)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError,
            ArithmeticError, RecursionError) as err:
        detail = getattr(err, "body", None)
        if detail is not None:
            return _stop("/".join([key, *map(str, detail["key"][2:])]), detail["reason"])
        return _stop(key, str(err) or "invalid forecast")
    return _bounds(query, matrices)


def _bounds(query, matrices):
    common = {k: query[k] for k in ("year", "signal", "model")}
    hashes = {m + "_sha256": matrices[m]["sha256"] for m in MODES}
    rows, checks = [], []
    for variant in VARIANTS:
        results = {m: estimate(matrices[m]["rows"], variant) for m in MODES}
        checks.append(dict(common, variant=variant, **hashes, **{
            "floor_" + m: str(r["floor"]) if r else "UNKNOWN" for m, r in results.items()
        }))
        for i, code in enumerate(query["active"]):
            row = dict(common, security_id=code, variant=variant, ordinal=i+1,
                       **hashes, capital=ceiling(CAPITAL))
            uppers = []
            for m, result in results.items():
                if result is None:
                    for part in ("mean_", "correction_", "upper_"):
                        row[part + m] = "UNKNOWN"
                    continue
                mean, correction, upper = result["columns"][i]
                row["mean_" + m] = ceiling(mean)
                row["correction_" + m] = ceiling(correction)
                row["upper_" + m] = ceiling(upper)
                uppers.append(upper)
            if len(uppers) != 2:
                row.update(upper="UNKNOWN", status="UNKNOWN", reason="LOG_DOMAIN_UNPROVED")
            else:
                upper = max(uppers)
                row.update(upper=ceiling(upper), status="STRICT" if upper < 0 else "UNKNOWN",
                           reason="NEGATIVE_BOTH" if upper < 0 else "NONNEGATIVE_BOUND")
            rows.append(row)
    rows.sort(key=lambda r: (r["security_id"], r["variant"]))
    return {"status": "OK", "rows": rows, "checks": checks}

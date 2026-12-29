"""Первая дата R93. Проверка вдоль оси и по всем невыбранным координатам"""

import json
import struct
from fractions import Fraction as Q
from hashlib import sha256
from pathlib import Path

FEE = Q(3, 10_000)
CAP = 1 / (10 + FEE)
BRANCHES = {f"{m}/{p}" for m in ("separate", "once") for p in ("exact", "binary64")}


def need(condition, *context):
    if not condition:
        raise ValueError(context)


def value(q, level, rounding):
    """Формат binary64 общей сетки R66, полная матрица сверяется по байтам"""
    a, b, c = q
    knots = (0.0, 0.05, 0.5, 0.95, 1.0)
    curve = (max(-1.0, a - (b - a) / 6), a, b, c, c + (c - b) / 6)
    if level in knots:
        return curve[knots.index(level)]
    j = next(j for j in range(4) if knots[j] < level < knots[j + 1])
    slope = (curve[j + 1] - curve[j]) / (knots[j + 1] - knots[j])
    shift = level - knots[j]
    if rounding == "separate":
        return curve[j] + slope * shift
    return float(Q(curve[j]) + Q(slope) * Q(shift))


def optimum(rows, idx, model):
    """На первом сигнале оборот равен сумме всех неотрицательных весов"""
    column = [r[idx] for r in rows]
    mean = sum(column) / 60
    variance = sum((v - mean) ** 2 for v in column) / 60
    need(len(rows) == 60 and variance > 0 and min(column) < 0 < max(column), model, "moments")
    x = (mean - FEE) / (3 * variance) if model == "M" else CAP
    capital = 1 - FEE * x
    gains = [capital + x * v for v in column]
    need(0 < x <= capital / 10 and x < 4 * capital / 5 and min(gains) >= Q(1, 10**9), model, "domain")
    slope = sum((v - FEE) / g for v, g in zip(column, gains, strict=True)) / 60
    inactive = []
    for j in range(16):
        if j == idx:
            continue
        other = [r[j] for r in rows]
        if model == "M":
            cov = sum((v - mean) * w for v, w in zip(column, other, strict=True)) / 60
            inactive.append(sum(other) / 60 - FEE - 3 * cov * x)
        else:
            # При исключении бумаги с отрицательной доходностью растут все G и запас по потолкам
            inactive.append(max(other))
    need(max(inactive) < 0, model, "exclusion")
    if model == "M":
        need(x < capital / 10 and mean - FEE - 3 * variance * x == 0, model, "interior")
    else:
        need(x == capital / 10 and slope > 0, model, "cap")
    return x, capital, mean, variance, min(gains), slope, max(inactive)


def check_first(case, model, day, initial, answer, tables):
    year = case["year"]
    month = case["signals"][day]
    need(day == min(case["signals"]) and not initial["stock"], year, day, "start")
    ids = month["active"]
    idx = 3 if model == "B" else 15
    method = "boosted_market" if model == "B" else "history"
    sid = ids[idx]
    price = month["marks_cents"][sid]
    law = month["forecasts"][method]
    expected = [[-0.06, -0.05, -0.04]] * 16
    expected[idx] = [-0.0989, 0.0011, 0.1011]
    need(law == expected and len(ids) == len(set(ids)) == 16, year, day, method)
    pins = json.loads((Path(__file__).resolve().parents[1] / "shared/bindings.json").read_bytes())
    proof = answer["proof"]
    need(proof.keys() == BRANCHES and answer["targets"].keys() == set(ids), year, day, "shapes")
    for mode in ("separate", "once"):
        data = [
            [value(q, u, mode) for q, u in zip(law, ranks, strict=True)]
            for ranks in case["template"]["ranks"]
        ]
        raw = struct.pack("<960d", *(v for row in data for v in row))
        need(
            sha256(raw).hexdigest() == pins[f"{year}/{day}/{model}"]["matrix_sha256"][mode], year, day, mode
        )
        rows = [list(map(Q, row)) for row in data]
        x, capital, mu, var, gross, slope, other = optimum(rows, idx, model)
        continuous = x * initial["nav_micro"] / (price * 10000)
        lots = int(continuous)
        for rep in ("exact", "binary64"):
            name = f"{mode}/{rep}"
            need(Q(proof[name]["capital"]) == capital, year, model, name, "capital")
            tables["first"].append(
                dict(
                    year=year,
                    model=model,
                    signal=day,
                    security_id=sid,
                    mode=name,
                    price_cents=price,
                    mean_bp=float(10000 * mu),
                    variance=float(var),
                    min_gross=float(gross),
                    kelly_axis_slope=float(slope) if model != "M" else "",
                    max_inactive_return=float(other) if model != "M" else "",
                    max_inactive_gradient=float(other) if model == "M" else "",
                    weight_exact=str(x),
                    capital_exact=str(capital),
                    shares_continuous=float(continuous),
                    shares=lots,
                )
            )
        for code in ids:
            row = answer["targets"][code]
            need(
                row["rule"] == "CELL"
                and type(row["shares"]) is int
                and row["shares"] == (lots if code == sid else 0),
                model,
                day,
                code,
                mode,
            )
    for code in ids:
        qty = answer["targets"][code]["shares"]
        tables["lots"].append(
            dict(
                year=year,
                model=model,
                signal=day,
                security_id=code,
                held=0,
                target=qty,
                desired=qty,
                forced=0,
            )
        )
    return {code: answer["targets"][code]["shares"] for code in ids}

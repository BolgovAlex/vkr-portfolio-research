"""Достаточная граница Марковица для одного датированного снимка истории"""

from fractions import Fraction as F
from hashlib import sha256
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any


ROOT = Path(__file__).resolve().parents[5]
REVIEW_DIR = Path("research/hq_reviews")
FEED_PATH = REVIEW_DIR / "r83/results/sol_1/feed.py"
FEED_SHA256 = "6bde66cb333e1abc2d2d1cfb514d11abb9c92e355b33e622386a64062766005e"
YEARS = ("2019", "2021")
MODEL = "M"
MODES = ("separate", "once")
VARIANTS = ("BOX", "TOTAL")
ROWS, NAMES = 60, 16
FEE, GAMMA = F(3, 10_000), 3
CAP, TOTAL = F(1, 10), F(4, 5)
C_MAX = F(2)
A_MIN = 1 - (C_MAX + TOTAL) * FEE
K = FEE / (1 - TOTAL * FEE)
SCENARIO_FLOOR = F(1, 10**9)
ZERO = F(0)
UNKNOWN = "UNKNOWN"


def load_feed():
    path = ROOT / FEED_PATH
    if sha256(path.read_bytes()).hexdigest() != FEED_SHA256:
        raise ImportError("не совпала версия выдачи history R83")
    spec = spec_from_file_location("_r85_sol1_feed_r83", path)
    if spec is None or spec.loader is None:
        raise ImportError("не удалось загрузить выдачу history R83")
    module = module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


feed = load_feed()


def literal(value):
    return f"{value.numerator}/{value.denominator}"


def supports(values):
    """Два предела скалярного произведения при исключении каждого столбца"""
    ranked = sorted(((value, j) for j, value in enumerate(values) if value > 0), reverse=True)
    by_variant = {"BOX": [], "TOTAL": []}
    for i in range(len(values)):
        available = [value for value, j in ranked if j != i][:8]
        by_variant["BOX"].append(CAP * sum(available, ZERO))
        by_variant["TOTAL"].append(TOTAL * available[0] if available else ZERO)
    return by_variant


def covariance_support(row, column):
    positive = sorted((-value for j, value in enumerate(row) if j != column and value < 0), reverse=True)
    return {
        "BOX": CAP * sum(positive[:8], ZERO),
        "TOTAL": TOTAL * positive[0] if positive else ZERO,
    }


def moments(rows):
    if len(rows) != ROWS or any(len(row) != NAMES for row in rows):
        raise ValueError("ожидается матрица из 60 строк по 16 столбцов")
    columns = list(zip(*rows, strict=True))
    mean = [sum(column, ZERO) / ROWS for column in columns]
    covariance = [[ZERO] * NAMES for _ in range(NAMES)]
    for i, left in enumerate(columns):
        for j in range(i + 1):
            joint = sum((x * y for x, y in zip(left, columns[j], strict=True)), ZERO) / ROWS
            covariance[i][j] = covariance[j][i] = joint - mean[i] * mean[j]
    return mean, covariance


def gross_lower(min_return):
    """Нижняя граница для обоих портфелей по всем столбцам строки"""
    return A_MIN * (1 + TOTAL * min(ZERO, min_return))


def strict_status(upper_separate, upper_once):
    if upper_separate is None or upper_once is None:
        return UNKNOWN
    return "STRICT" if max(upper_separate, upper_once) < 0 else UNKNOWN


def decompose(binary64_rows):
    """Точное среднее, маржинальный ковариационный член и вклад капитала"""
    rows = [tuple(F(value) for value in row) for row in binary64_rows]
    mean, covariance = moments(rows)
    min_return = min(map(min, rows))
    floor = gross_lower(min_return)
    admissible = floor >= SCENARIO_FLOOR
    mean_pro, mean_con = supports(mean), supports([-value for value in mean])
    second_moment = {variant: [ZERO] * NAMES for variant in VARIANTS}
    for row in rows:
        positive, negative = supports(row), supports([-value for value in row])
        for variant in VARIANTS:
            for i, (high, low) in enumerate(zip(positive[variant], negative[variant], strict=True)):
                second_moment[variant][i] += max(high, low)**2

    result = {variant: [] for variant in VARIANTS}
    for i, cov_row in enumerate(covariance):
        cov = covariance_support(cov_row, i)
        for variant in VARIANTS:
            upper_mean_abs = max(mean_pro[variant][i], mean_con[variant][i])
            variance_upper = second_moment[variant][i] / ROWS
            derivative = 1 + upper_mean_abs + GAMMA * variance_upper
            cov_term, capital_term = GAMMA * cov[variant], K * derivative
            upper = mean[i] + cov_term + capital_term if admissible else None
            result[variant].append(dict(mean=mean[i], covariance_support=cov[variant], covariance_term=cov_term,
                                        own_variance=cov_row[i], abs_mean_bound=upper_mean_abs,
                                        variance_bound=variance_upper, capital_derivative_bound=derivative,
                                        capital_term=capital_term, upper=upper))
    return result, dict(min_return=literal(min_return), gross_lower=literal(floor),
                        floor_proven=int(admissible))


def analyze(query) -> dict[str, Any]:
    """Принять один запрос R83 для M, вернуть точные оценки и контроль матриц"""
    selected = feed.select(query)
    if selected["status"] != "OK":
        return selected
    year, signal, names = selected["year"], selected["signal"], selected["active"]
    payload = selected["payload"]
    _, matrices = feed.scenarios.build(payload["forecast"], signal, names)

    contributions, floors, hashes = {}, {}, {}
    for mode in MODES:
        matrix = matrices[mode]
        hashes[mode] = feed.matrix_hash(matrix)
        contributions[mode], floors[mode] = decompose(matrix)

    rows, components = [], []
    for i, sid in sorted(enumerate(names), key=lambda item: item[1]):
        for variant in VARIANTS:
            key = dict(year=year, signal=signal, model=MODEL, security_id=sid, variant=variant, ordinal=i + 1)
            exact = {}
            for mode in MODES:
                terms = contributions[mode][variant][i]
                exact[mode] = terms["upper"]
                components.append(dict(key, mode=mode,
                                       **{name: literal(value) if value is not None else UNKNOWN
                                          for name, value in terms.items()}))
            separate, once = exact["separate"], exact["once"]
            upper = max(separate, once) if separate is not None and once is not None else None
            rows.append(dict(key, separate_sha256=hashes["separate"], once_sha256=hashes["once"],
                             upper_separate=literal(exact["separate"]) if exact["separate"] is not None else UNKNOWN,
                             upper_once=literal(exact["once"]) if exact["once"] is not None else UNKNOWN,
                             upper=literal(upper) if upper is not None else UNKNOWN,
                             status=strict_status(exact["separate"], exact["once"])))
    return dict(status="OK", bounds=rows, components=components,
                matrices=dict(year=year, signal=signal, model=MODEL, method="history",
                              replaced=query["schedule"]["replaced"], separate_sha256=hashes["separate"],
                              once_sha256=hashes["once"],
                              **{f"{mode}_{field}": value for mode in MODES for field, value in floors[mode].items()}))

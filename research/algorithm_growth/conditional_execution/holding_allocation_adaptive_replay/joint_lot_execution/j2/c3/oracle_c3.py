"""Независимая арифметика C3 из запечатанного окна, без запросов к хранителю."""

import argparse
import hashlib
import itertools
import json
import math
import subprocess
from contextlib import contextmanager, redirect_stdout
from dataclasses import asdict, dataclass
from decimal import Decimal, localcontext
from fractions import Fraction
from io import StringIO
from pathlib import Path
from unittest.mock import patch

import numpy as np
from threadpoolctl import threadpool_limits

RUN = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
NATIVE = "ae6cf656d90b2990c8a684206b9348a5613bb39e574a0a32b2f49429c0f57014"
MANIFEST = "8e35e9dd96a7da7f4bf021bee29f1de5b16c0b5ea699c963a6632ad82cbcd1c7"
FIRST = "8fe94183c53b4d78fb03373c6b9655e6b6f3226ac426d586e15020bcfd0cbf44"
COMMON = "070e5a15fee7ddbb4f5c8511d0c91a6ee2e799e6bf079c89b5b4e4bcfcd9a631"
FILES = {
    "attempt.json",
    "result.json",
    "candidates.jsonl",
    "first-decision.json",
    "common-book.json",
    "second-decision.json",
    "second-admission.json",
    "second-inputs.json",
    "second-window.npy",
}
AREA = Path(
    "research/algorithm_growth/conditional_execution/"
    "holding_allocation_adaptive_replay/joint_lot_execution"
)
DAYS = ["2021-06-30", "2021-07-30"]
VERSION = "j2-candidates-v1"
SOURCE = "p19-mode1-base"
FEE = Fraction(10003, 10000)
SCORE_EPS = 1e-9
VAR_EPS = 1e-15
ROLES = ("J", "F", "S", "M")


class AuditMismatch(ValueError):
    """Расхождение без вывода поименных входов."""


def check(ok, label):
    if not ok:
        raise AuditMismatch(label)


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def encoded(value):
    return (
        json.dumps(value, default=str, sort_keys=True, indent=2, allow_nan=False) + "\n"
    ).encode()


def value_digest(value):
    return hashlib.sha256(encoded(value)).hexdigest()


def read(path):
    with path.open("rb") as stream:
        return json.load(stream)


def pins(args):
    check(digest(args.pin) == args.pin_sha256, "SHA-256 внешнего пина C3")
    document = read(args.pin)
    if "files_sha256" in document:
        observed = document["files_sha256"]
        check(document.get("launch_commit") == RUN, "ревизия запуска во внешнем пине")
        check(document.get("native_sha256") == NATIVE, "native C1 во внешнем пине")
    else:
        observed = {key: value for key, value in document.items() if key in FILES}
    check(set(observed) == FILES, "состав файлов внешнего пина C3")
    check(
        all(isinstance(x, str) and len(x) == 64 for x in observed.values()),
        "значения пина",
    )
    check(
        observed["first-decision.json"] == FIRST
        and observed["common-book.json"] == COMMON,
        "внешний пин первых двух файлов A3",
    )
    check(digest(args.native) == NATIVE, "SHA-256 native C1")
    check(digest(args.repo / AREA / "j2/manifest_c21.json") == MANIFEST, "манифест C21")
    for name in sorted(FILES):
        check(digest(args.frozen / name) == observed[name], f"SHA-256 {name}")
        if "bytes_by_file" in document:
            check(
                (args.frozen / name).stat().st_size == document["bytes_by_file"][name],
                f"размер {name}",
            )
    return observed


def gate_state(args, hashes):
    attempt = read(args.frozen / "attempt.json")
    result = read(args.frozen / "result.json")
    binding = result["handoff"]
    check(
        attempt["id"] == binding["attempt_id"]
        and attempt["code"]["commit"] == binding["code"]["commit"] == RUN
        and attempt["source"] == binding["source"] == result["source"] == SOURCE,
        "код, источник или ID попытки",
    )
    check(
        result["status"] == "awaiting_independent_review"
        and result["requested_tape"] == result["received_tape"] == DAYS,
        "статус и отсечка выдачи",
    )
    packaged = {
        **binding["files_sha256"],
        "attempt.json": binding["attempt_sha256"],
        "candidates.jsonl": binding["candidate_sha256"],
        "result.json": hashes["result.json"],
    }
    check(packaged == hashes, "внешний пин и заморозка")
    return result, binding


@contextmanager
def offline_runtime(repo):
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
        reproduce,
        review,
        run,
    )

    check(Path(run.__file__).resolve().is_relative_to(repo.resolve()), "путь A2")
    for options, value in (
        (("rev-parse", "HEAD"), RUN),
        (("status", "--porcelain", "--untracked-files=no"), ""),
    ):
        command = ("git", "-C", str(repo), *options)
        check(subprocess.check_output(command, text=True).strip() == value, options[0])
    reproduce.check_inputs()
    prefix = run.p19.cash_prefix
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        patch.object(
            run, "archive_feed", side_effect=AssertionError("доступ к хранителю")
        ),
        patch.multiple(
            prefix,
            FIRST=run.FIRST,
            SECOND=run.SECOND,
            END=run.TERMINAL,
            EXECUTIONS=run.EXECUTIONS,
        ),
        patch.multiple(
            run.GATE,
            ORIGIN=run.FIRST,
            independent_assess=prefix.DEVELOPMENT.active_independent_assess,
        ),
    ):
        money.prec = 40
        yield run, review.load_signal


def order_values(rows):
    return tuple((key, Decimal(lots), Decimal(limit)) for key, lots, limit in rows)


def rounded_s(names, native_lots, marks):
    """Максимальный номинал округления вверх и приоритет остатка и имени."""
    floor_q = [3 * quantity // 4 for quantity in native_lots]
    target = 3 * sum(q * p for q, p in zip(native_lots, marks, strict=True)) // 4
    room = target - sum(q * p for q, p in zip(floor_q, marks, strict=True))
    available = sorted(
        (i for i, q in enumerate(native_lots) if (3 * q % 4) and marks[i] <= room),
        key=lambda i: (-(3 * native_lots[i] % 4), names[i]),
    )
    best = {0: 0}
    for pos, index in enumerate(available):
        bit = 1 << (len(available) - 1 - pos)
        additions = {
            price + marks[index]: mask | bit
            for price, mask in best.items()
            if price + marks[index] <= room
        }
        for price, mask in additions.items():
            best[price] = max(mask, best.get(price, 0))
    spent = max(best)
    for pos, index in enumerate(available):
        if best[spent] & (1 << (len(available) - 1 - pos)):
            floor_q[index] += 1
    return tuple(floor_q)


def integral(value):
    number = Fraction(value)
    check(number.denominator == 1, "нецелое число в лотах или ценах")
    return number.numerator


@dataclass(frozen=True)
class Inputs:
    names: tuple
    marks: tuple
    limits: tuple
    native: tuple
    reference: tuple
    caps: tuple
    groups: tuple
    cash: Fraction


def geometry(args, signal, native, reference, decision):
    names, native_lots, limits = zip(
        *sorted((name, integral(q), limit) for name, q, limit in native[1] if q > 0),
        strict=True,
    )
    raw_native = read(args.native)
    check(
        len(names) == len(set(names)) == len(raw_native) == 27
        and list(raw_native)
        == [list(row) for row in zip(names, native_lots, strict=True)],
        "исходные покупки по всем 27 именам",
    )
    marks = tuple(integral(Fraction(signal.prices[name]) * 100) for name in names)
    check(min(marks) > 0, "неположительная цена сигнала")
    lot_map = {name: integral(q) for name, q, _ in reference.orders if q > 0}
    check(lot_map.keys() <= set(names) and len(lot_map) == 22, "поддержка S")
    s = tuple(lot_map.get(name, 0) for name in names)
    check(
        s == rounded_s(names, native_lots, marks), "независимое округление 75 процентов"
    )
    check(
        75135 == sum(q * p for q, p in zip(s, marks, strict=True))
        and Fraction("789.056646")
        == FEE
        * sum(
            (q * Fraction(limit) for q, limit in zip(s, limits, strict=True)),
            Fraction(),
        ),
        "номинал или резерв S",
    )
    check(
        order_values(reference.orders) == order_values(decision["reference"]["orders"])
        and value_digest(asdict(reference)) == value_digest(decision["reference"]),
        "штатный S отличается при офлайн-восстановлении",
    )
    ceiling = max(q * p for q, p in zip(s, marks, strict=True))
    caps = tuple(min(n, ceiling // p) for n, p in zip(native_lots, marks, strict=True))
    order = sorted(
        range(len(names)), key=lambda i: (native_lots[i] * marks[i], names[i])
    )
    small = set(order[: len(names) // 2])
    groups = tuple(
        tuple(i for i in range(len(names)) if (i in small) is flag)
        for flag in (True, False)
    )
    check(all(q <= c for q, c in zip(s, caps, strict=True)), "потолок для S")
    return Inputs(
        names, marks, limits, native_lots, s, caps, groups, Fraction(signal.cash)
    )


def group_rows(prices, limits, lower, upper):
    """Полный продукт с отсечением по суммарному остатку потолков."""
    rest = [0] * (len(prices) + 1)
    for j in range(len(prices) - 1, -1, -1):
        rest[j] = rest[j + 1] + prices[j] * limits[j]
    rows = []

    def visit(j, amount, q):
        if j == len(prices):
            rows.append((amount, q))
            return
        p = prices[j]
        for quantity in range(min(limits[j], (upper - amount) // p) + 1):
            subtotal = amount + quantity * p
            if subtotal + rest[j + 1] >= lower:
                visit(j + 1, subtotal, (*q, quantity))

    visit(0, 0, ())
    return rows


def enumerate_support(data):
    prices, limits, reference = data.marks, data.caps, data.reference
    target = sum(q * p for q, p in zip(reference, prices, strict=True))
    allowance = 2 * target // 100
    budgets, group_shifts, group_trials, rows = [], [], [], []
    for indices in data.groups:
        marks = [prices[i] for i in indices]
        caps = [limits[i] for i in indices]
        center = sum(prices[i] * reference[i] for i in indices)
        lo, hi = max(0, center - allowance), min(target, center + allowance)
        leaves = group_rows(marks, caps, lo, hi)
        trial = 0
        for j, (price, cap) in enumerate(zip(marks, caps, strict=True)):
            prefixes = {lots[:j] for _, lots in leaves}
            for prefix in prefixes:
                trial += 1 + min(
                    cap, (hi - sum(x * p for x, p in zip(prefix, marks))) // price
                )
        budgets.append(center)
        group_trials.append(trial)
        group_shifts.append(
            sum(
                1 + min(cap, target // price)
                for price, cap in zip(marks, caps, strict=True)
            )
        )
        rows.append(leaves)
    sums = [np.array([value for value, _ in group], dtype=np.int64) for group in rows]
    pair_totals = sums[0][:, None] + sums[1][None, :]
    i, j = np.nonzero((target - allowance <= pair_totals) & (pair_totals <= target))
    totals = pair_totals[i, j]
    lots = np.empty((len(totals), len(prices)), dtype=np.min_scalar_type(max(limits)))
    reserves = np.zeros(len(totals), dtype=np.int64)
    distances = np.zeros(len(totals), dtype=np.int64)
    digits = 4 + max(0, *(-limit.as_tuple().exponent for limit in data.limits))
    scale = 10**digits
    price_units = tuple(int(FEE * scale * Fraction(limit)) for limit in data.limits)
    check(
        all(
            Fraction(units, scale) == FEE * Fraction(limit)
            for units, limit in zip(price_units, data.limits, strict=True)
        )
        and sum(p * cap for p, cap in zip(price_units, limits, strict=True)) < 2**63,
        "точная целочисленная шкала резерва",
    )
    for indices, leaves, chosen in zip(data.groups, rows, (i, j), strict=True):
        quantity = np.array([q for _, q in leaves], dtype=lots.dtype).reshape(
            len(leaves), len(indices)
        )
        lots[:, indices] = quantity[chosen]
        reserve_by_group = quantity.astype(np.int64) @ np.asarray(
            [price_units[k] for k in indices], dtype=np.int64
        )
        reserves += reserve_by_group[chosen]
        distance_by_group = np.abs(
            quantity.astype(np.int64)
            - np.asarray([reference[k] for k in indices], dtype=np.int64)
        ) @ np.asarray([prices[k] for k in indices], dtype=np.int64)
        distances += distance_by_group[chosen]
    funded = reserves <= (data.cash * scale).__floor__()
    counters = {
        "target_cents": target,
        "group_budget_cents": budgets,
        "allowance_cents": allowance,
        "support_shifts": sum(group_shifts),
        "group_leaves": [len(group) for group in rows],
        "group_roots": [1, 1],
        "group_shifts": group_shifts,
        "group_trials": group_trials,
        "pair_trials": pair_totals.size,
        "enumerated_vectors": len(lots),
        "canonical_rows": len(lots),
        "nominal_rejected": pair_totals.size - len(lots),
        "work": 2 + sum(group_shifts) + sum(group_trials) + pair_totals.size,
    }
    return totals, lots, reserves, distances, funded, digits, counters


def nearest_controls(totals, lots, reserves, distances, funded):
    # Сортировка по точным T,R, затем по расстоянию и целому вектору в порядке имен
    indices = np.flatnonzero(funded)
    order = indices[
        np.lexsort(
            (
                *lots[indices].T[::-1],
                distances[indices],
                reserves[indices],
                totals[indices],
            )
        )
    ]
    controls = np.full(len(totals), -1, dtype=np.int64)
    if not order.size:
        return controls, 0
    first = np.r_[True, (np.diff(totals[order]) != 0) | (np.diff(reserves[order]) != 0)]
    starts = np.flatnonzero(first)
    controls[order] = np.repeat(order[starts], np.diff(np.r_[starts, len(order)]))
    return controls, len(starts)


def covariance_values(lots, totals, prices, covariance):
    output = np.empty(len(lots))
    mark = np.array(prices, dtype=np.int64)
    for offset in range(0, len(lots), 8192):
        end = min(offset + 8192, len(lots))
        weights = lots[offset:end] * mark / totals[offset:end, None]
        output[offset:end] = np.fromiter(
            (float(row @ covariance @ row) for row in weights),
            dtype=np.float64,
            count=len(weights),
        )
    check(np.isfinite(output).all(), "конечность дисперсий")
    return output


def forecast(context, data):
    # Две независимые выборки блоков, 1 шаг до исполнения и 22 до терминала
    names, history, law = context[:3]
    columns = [names.index(name) for name in data.names]
    law = law[:, columns]
    history = history[:, columns]
    daily = np.diff(np.log(history), axis=0)
    block = daily[np.arange(len(law))[:, None] + np.arange(21)]
    shift = (np.log1p(law) - block.sum(axis=1)) / 21
    first = np.exp(block[:, :1, :].sum(axis=1) + shift)
    marks_exact = [Fraction(price, 100) for price in data.marks]
    thresholds = [
        Fraction(limit) / mark
        for limit, mark in zip(data.limits, marks_exact, strict=True)
    ]
    threshold = np.array(list(map(float, thresholds)))
    distance = np.abs(first - threshold[None, :])
    approximate = first <= threshold[None, :]
    gated = approximate.copy()
    near = np.argwhere(distance <= 1e-12)
    equal = 0
    for row, col in near:
        p0, p1, p21 = (Fraction(float(history[row + step, col])) for step in (0, 1, 21))
        left = (p1 / p0) ** 21 * (1 + Fraction(float(law[row, col]))) * p0 / p21
        right = thresholds[col] ** 21
        gated[row, col] = left <= right
        equal += left == right
    terminal = (1 + law) * first.mean(axis=0)
    net = terminal - first * (1 + float(FEE - 1))
    mark = np.array(list(map(float, marks_exact)))
    views = {}
    for role, mask in (("J", gated), ("F", np.ones_like(gated))):
        views[role] = (
            tuple(float(v) for v in (mask * net).mean(axis=0) * mark),
            tuple(float(v) for v in (mask * first).mean(axis=0) * mark),
            tuple(float(v) for v in 1 - mask.mean(axis=0)),
        )
    boundary = {
        "boundary_tolerance": 1e-12,
        "min_absolute_g1_threshold_distance": float(distance.min()),
        "start_instrument_pairs": int(distance.size),
        "pairs_within_tolerance": len(near),
        "exact_equal_pairs": equal,
        "float_decisions_changed_by_exact_comparison": int(
            np.count_nonzero(gated != approximate)
        ),
    }
    return np.atleast_2d(np.cov(law, rowvar=False, ddof=1)), views, boundary


class DyadicMasks:
    """Явное вычисление нулевой и каждой одноименной отмены на двоичных входах."""

    def __init__(self, coefficients, caps):
        self.floats = tuple(
            tuple(delta * coefficient for delta in range(-cap, cap + 1))
            for coefficient, cap in zip(coefficients, caps, strict=True)
        )
        ratios = tuple(tuple(v.as_integer_ratio() for v in col) for col in self.floats)
        self.scale = max(denominator for col in ratios for _, denominator in col)
        self.units = tuple(
            tuple(
                numerator * (self.scale // denominator)
                for numerator, denominator in col
            )
            for col in ratios
        )
        self.caps = caps

    def scores(self, delta):
        index = tuple(q + cap for q, cap in zip(delta, self.caps, strict=True))
        contributions = tuple(col[j] for col, j in zip(self.floats, index, strict=True))
        exact_terms = tuple(col[j] for col, j in zip(self.units, index, strict=True))
        exact_total = sum(exact_terms)
        unmasked = exact_total / self.scale
        # Маски считаются отдельно на точной двоичной шкале перед округлением сумм
        explicit = tuple((exact_total - term) / self.scale for term in exact_terms)
        minimum = min(unmasked, *explicit)
        cancellation = max(exact_terms)
        cancelled = exact_terms.index(cancellation) if cancellation > 0 else None
        score = unmasked if cancelled is None else unmasked - contributions[cancelled]
        check(
            math.isclose(score, minimum, rel_tol=1e-13, abs_tol=1e-12),
            "явная и вычитательная маски",
        )
        # Одинаковые явные машинные баллы не переопределяют порядок вкладов
        check(
            cancelled is None or explicit[cancelled] == minimum, "индекс худшей маски"
        )
        return score, cancelled, unmasked, explicit, contributions


def diagnose_packages(
    decision,
    data,
    q_by_role,
    controls,
    totals,
    lots,
    reserves,
    distances,
    variances,
    digits,
    packed,
    score_roots,
    views,
    covariance,
):
    def quantities(idx):
        return dict(zip(data.names, lots[idx].tolist(), strict=True))

    variance_deltas = {}
    for role in ROLES:
        i = q_by_role[role]
        m = controls[i]
        check(m >= 0, f"финансируемый контроль пакета {role}")
        report = packed["packages"][role]
        checks = {
            "buy_lots": quantities(i),
            "matched_lots": quantities(m),
            "total_cents": int(totals[i]),
            "reserve_usd": Fraction(int(reserves[i]), 10**digits),
            "distance_to_S_cents": int(distances[i]),
            "variance": variances[i],
            "matched_variance": variances[m],
        }
        for name, value in checks.items():
            observed = Fraction(report[name]) if name == "reserve_usd" else report[name]
            if name in ("variance", "matched_variance"):
                position = i if name == "variance" else m
                weights = np.array(
                    [
                        int(q) * price / int(totals[position])
                        for q, price in zip(lots[position], data.marks, strict=True)
                    ]
                )
                scalar = float(weights @ covariance @ weights)
                batch_ulp = abs(observed - value) / max(
                    math.ulp(observed), math.ulp(value)
                )
                scalar_ulp = abs(observed - scalar) / max(
                    math.ulp(observed), math.ulp(scalar)
                )
                variance_deltas[f"{role}.{name}"] = {
                    "batch_ulp": float(batch_ulp),
                    "scalar_ulp": float(scalar_ulp),
                }
                check(
                    scalar_ulp == 0, f"пакет {role}: {name}, скалярная двоичная формула"
                )
            else:
                check(observed == value, f"пакет {role}: {name}")
        delta = lots[i].astype(np.int64) - lots[m].astype(np.int64)
        for model, tag in (("J", "limit_conditioned"), ("F", "full_execution")):
            score, mask, unmasked, explicit, coefficients = score_roots[model].scores(
                delta.tolist()
            )
            gross = views[model][1]
            value = math.fsum(
                q * g for q, g in zip(lots[i].tolist(), gross, strict=True)
            )
            expected = {
                "expected_buys_usd": value,
                "expected_buys_after_worst_mask_usd": value
                - (0.0 if mask is None else int(lots[i, mask]) * gross[mask]),
                "worst_gap_usd": score,
                "gap_without_cancellation_usd": unmasked,
                "worst_cancelled_id": None if mask is None else data.names[mask],
                "gap_by_cancelled_id_usd": dict(zip(data.names, explicit, strict=True)),
                "gap_contribution_by_id_usd": dict(
                    zip(data.names, coefficients, strict=True)
                ),
            }
            for label, amount in expected.items():
                check(report[tag][label] == amount, f"пакет {role}: {tag}.{label}")
        observed = [row for row in decision["orders"][role] if Fraction(row[1]) > 0]
        expected = tuple(
            (name, Decimal(int(q)), limit)
            for name, q, limit in zip(data.names, lots[i], data.limits, strict=True)
            if q
        )
        check(order_values(observed) == expected, f"выданные покупки {role}")
    return variance_deltas


def decimal_text(units, digits):
    whole, frac = divmod(int(units), 10**digits)
    return str(whole) if frac == 0 else f"{whole}.{frac:0{digits}d}".rstrip("0")


def canonical(path, data, totals, lots, reserves, funded, controls, passed, digits):
    h = hashlib.sha256()
    encoder = json.JSONEncoder(
        ensure_ascii=True, separators=(",", ":"), allow_nan=False
    )

    def compare(stream, wire, label):
        line = (encoder.encode(wire) + "\n").encode("ascii")
        check(stream.readline() == line, label)
        h.update(line)

    with path.open("rb") as stream:
        compare(stream, [VERSION, data.names], "заголовок перечня")
        for offset in range(0, len(lots), 8192):
            end = min(offset + 8192, len(lots))
            values = zip(
                totals[offset:end].tolist(),
                reserves[offset:end].tolist(),
                lots[offset:end].tolist(),
                funded[offset:end].tolist(),
                controls[offset:end].tolist(),
                lots[np.maximum(controls[offset:end], 0)].tolist(),
                passed[offset:end].tolist(),
                strict=True,
            )
            for i, (t, r, q, cash, m, control_lots, eligible) in enumerate(
                values, offset
            ):
                if not cash:
                    stage, control_lots = "cash_rejected", None
                elif m == i:
                    stage = "matched_control"
                elif eligible:
                    stage = "variance_pass"
                else:
                    stage = "variance_rejected"
                compare(
                    stream,
                    [t, decimal_text(r, digits), q, cash, control_lots, stage],
                    f"первое расхождение канона, строка {i + 1}",
                )
        check(stream.read(1) == b"", "лишние строки перечня")
    return h.hexdigest()


def search(context, data, packed, decision, args):
    totals, lots, reserves, distances, funded, digits, counters = enumerate_support(
        data
    )
    for key, value in counters.items():
        check(value == packed[key], f"счетчик {key}")
    reference_row = np.flatnonzero(np.all(lots == data.reference, axis=1))
    check(
        len(reference_row) == 1 and funded[reference_row[0]],
        "единственное финансируемое S",
    )
    s = reference_row[0]
    controls, groups = nearest_controls(totals, lots, reserves, distances, funded)
    covariance, views, boundary = forecast(context, data)
    for key, value in boundary.items():
        check(value == packed["limit_boundary"][key], f"граница P34: {key}")
    for role, tag in (("J", "limit_conditioned"), ("F", "full_execution")):
        check(
            dict(zip(data.names, views[role][2], strict=True))
            == packed["refusal_probability"][tag],
            f"вероятности {role}",
        )
    variances = covariance_values(lots, totals, data.marks, covariance)
    indices = np.arange(len(lots))
    is_control = controls == indices
    passed = (
        funded
        & ~is_control
        & (variances < variances[np.maximum(controls, 0)] - VAR_EPS)
    )
    marg = variances[np.maximum(controls, 0)] - VAR_EPS - variances
    reported = {
        "cash_rejected": int(np.count_nonzero(~funded)),
        "reference_unfunded": 0,
        "paired_buckets": groups,
        "matched_controls": int(np.count_nonzero(is_control)),
        "variance_eligible": int(np.count_nonzero(passed)),
        "variance_rejected": int(np.count_nonzero(funded & ~is_control & ~passed)),
    }
    for key, value in reported.items():
        check(packed[key] == value, f"стадия {key}")
    hexdigest = canonical(
        args.frozen / "candidates.jsonl",
        data,
        totals,
        lots,
        reserves,
        funded,
        controls,
        passed,
        digits,
    )
    check(hexdigest == packed["canonical_sha256"], "независимый SHA перечня")
    eligible = np.flatnonzero(passed)
    roots = {role: DyadicMasks(views[role][0], data.caps) for role in views}
    scores = {role: np.empty(len(eligible)) for role in views}
    for lo in range(0, len(eligible), 8192):
        to = min(lo + 8192, len(eligible))
        take = eligible[lo:to]
        delta = (
            lots[take].astype(np.int64) - lots[controls[take]].astype(np.int64)
        ).tolist()
        for role, oracle in roots.items():
            scores[role][lo:to] = [oracle.scores(d)[0] for d in delta]
    chosen = {"S": s}
    summary, positive, winners = {}, {}, {}
    for role, values in scores.items():
        pass_score = values > SCORE_EPS
        positive[role] = int(np.count_nonzero(pass_score))
        winners[role] = positive[role] > 0
        if not winners[role]:
            chosen[role] = s
            summary[role] = {
                "fallback": True,
                "positive": 0,
                "maximum": None,
                "band": 0,
            }
            continue
        maximum = float(max(values[pass_score]))
        band = pass_score & (maximum - values <= SCORE_EPS)
        finalists = eligible[band]
        i = int(
            min(
                finalists,
                key=lambda ix: (-int(totals[ix]), int(reserves[ix]), tuple(lots[ix])),
            )
        )
        chosen[role] = i
        summary[role] = {
            "fallback": False,
            "positive": positive[role],
            "maximum": maximum,
            "band": len(finalists),
            "selected_score": float(values[np.searchsorted(eligible, i)]),
            "distance_to_threshold": float(np.min(np.abs(values - SCORE_EPS))),
        }
    chosen["M"] = controls[chosen["J"]]
    check(
        packed["winners"] == winners and packed["positive_candidates"] == positive,
        "положительные и флаги возврата",
    )
    status = "selected" if winners["J"] else "no_robust_candidate"
    check(packed["status"] == status and packed["complete"] is True, "статус выбора")
    variance_deltas = diagnose_packages(
        decision,
        data,
        chosen,
        controls,
        totals,
        lots,
        reserves,
        distances,
        variances,
        digits,
        packed,
        roots,
        views,
        covariance,
    )
    return {
        "canonical_sha256": hexdigest,
        "nominal": counters,
        "stages": reported,
        "scores_binary64": summary,
        "exact_selection": "UNKNOWN",
        "package_variance_rounding_ulp": variance_deltas,
        "variance_closest_boundary": float(np.min(np.abs(marg[funded & ~is_control])))
        if np.any(funded & ~is_control)
        else None,
        "explicit_masks": len(eligible) * (1 + len(data.names)) * len(views),
        "order_equality": {
            a + "-" + b: chosen[a] == chosen[b]
            for a, b in itertools.combinations(ROLES, 2)
        },
    }


def independent_admission(archive, signal, reference, decision, expected, hashes):
    saved = decision["orders"]
    check(
        expected["decision_sha256"] == hashes["second-decision.json"]
        and not expected["rejected"],
        "связь решения и допуска",
    )
    sales = order_values(row for row in reference.orders if row[1] < 0)
    by_id, audits = {}, {}
    for role in ROLES:
        raw = saved[role]
        orders = order_values(raw)
        check(
            tuple(row for row in orders if row[1] < 0) == sales,
            f"продажи пакета {role}",
        )
        identity = value_digest(raw)
        check(identity == decision["order_sha256_by_role"][role], f"SHA заявки {role}")
        if identity in by_id:
            continue
        batch, reason = archive.admit(signal, orders, reference)
        check(reason is None and batch is not None, f"допуск пакета {role}")
        check(
            value_digest(asdict(batch)) == value_digest(expected["admitted"][identity]),
            f"полная квитанция допуска {role}",
        )
        by_id[identity] = True
        audits[role] = batch.audit.get("status")
    check(set(by_id) == set(expected["admitted"]), "набор уникальных допусков")
    return {
        "unique_packets": len(by_id),
        "first_role_status": audits,
        "equal_sales": True,
    }


def run_audit(args):
    with redirect_stdout(StringIO()), offline_runtime(args.repo) as (legacy, loader):
        hashes = pins(args)
        receipt, binding = gate_state(args, hashes)
        decision = read(args.frozen / "second-decision.json")
        first = read(args.frozen / "first-decision.json")
        book = read(args.frozen / "common-book.json")
        admission = read(args.frozen / "second-admission.json")
        check(
            first["signal"]["day"] == DAYS[0]
            and Decimal(first["signal"]["cash"]) == 100000,
            "первое решение P23",
        )
        check(decision["signal"]["day"] == DAYS[1], "сигнал июля")
        check(receipt["second"] == decision, "открытое и запечатанное решения")
        check(
            binding["candidate_sha256"] == decision["selection"]["canonical_sha256"],
            "SHA списка в связке",
        )
        check(
            first["package"]["audit"]["status"] == legacy.PASSED, "допуск первого P23"
        )
        archive, signal = loader(args.frozen, decision, book)
        context = archive.design_at(signal.day)
        check(
            archive.scenarios[str(signal.day)] == decision["scenarios"],
            "воспроизведение зерен и закона P19",
        )
        native, reference = archive.standard(signal, first=False)
        inputs = geometry(args, signal, native, reference, decision)
        outcome = search(context, inputs, decision["selection"], decision, args)
        risk = independent_admission(
            archive, signal, reference, decision, admission, hashes
        )
    check(pins(args) == hashes, "входы изменились при проверке")
    return {
        **outcome,
        "admission": risk,
        "run": RUN,
        "source": SOURCE,
        "frozen_pin_sha256": args.pin_sha256,
        "first_decision_matches_a3": True,
        "common_book_matches_a3": True,
        "reference_75_percent_verified": True,
        "no_keeper": True,
    }


def self_test():
    names = tuple("abcd")
    data = Inputs(
        names,
        (100, 100, 100, 100),
        (Decimal("1.05"),) * 4,
        (3, 3, 3, 3),
        (1, 1, 1, 1),
        (2, 2, 2, 2),
        ((0, 2), (1, 3)),
        Fraction("5"),
    )
    check(
        rounded_s(names, (3, 3, 3, 3), data.marks) == (3, 2, 2, 2),
        "округление с равными остатками",
    )
    totals, lots, reserves, distances, funded, _digits, counts = enumerate_support(data)
    check(
        counts["enumerated_vectors"] == 9 and all(funded),
        "синтетический полный перечень",
    )
    controls, groups = nearest_controls(totals, lots, reserves, distances, funded)
    check(
        groups == 1 and np.all(lots[controls] == data.reference),
        "синтетический ближайший контроль",
    )
    masks = DyadicMasks((0.2, 0.1, 0.3, -0.5), data.caps)
    for row in itertools.product(range(-2, 3), repeat=len(names)):
        score, mask, unmasked, explicit, terms = masks.scores(row)
        check(unmasked == math.fsum(terms), "синтетический fsum")
        check(
            explicit
            == tuple(math.fsum(terms[:j] + terms[j + 1 :]) for j in range(len(terms))),
            "синтетические маски",
        )
        check(
            score == (unmasked if mask is None else unmasked - terms[mask]),
            "синтетический балл",
        )
    return {
        "support_rows": len(lots),
        "mask_vectors": 625,
        "mask_forms": 3125,
        "ok": True,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--self-test", action="store_true")
    for name in ("frozen", "native", "repo", "pin"):
        parser.add_argument(f"--{name}", type=Path)
    parser.add_argument("--pin-sha256")
    args = parser.parse_args()
    try:
        result = self_test() if args.self_test else run_audit(args)
    except Exception as error:  # noqa: BLE001
        # Чужие исключения могут содержать реальные идентификаторы
        trace = error.__traceback__
        frame = trace
        while trace is not None:
            if trace.tb_frame.f_code.co_filename == __file__:
                frame = trace
            trace = trace.tb_next
        message = (
            str(error)
            if isinstance(error, AuditMismatch)
            else f"{type(error).__name__} in {frame.tb_frame.f_code.co_name}:{frame.tb_lineno}"
        )
        print(json.dumps({"ok": False, "reason": message}, ensure_ascii=False))
        raise SystemExit(1) from None
    print(
        json.dumps(
            result, ensure_ascii=False, sort_keys=True, default=lambda x: x.item()
        )
    )


if __name__ == "__main__":
    main()

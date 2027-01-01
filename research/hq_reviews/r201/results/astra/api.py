"""Границы видимого исполнения для четырех размеров одного сигнала R201"""

from collections import Counter, defaultdict

from r201 import feed


def _ceil(x, n):
    return -(-x // n)


def _limits(n, total, low, high, cap):
    """Число расстояний до cap включительно в одном блоке с заданной суммой"""
    feed.require(n >= 0 and n * low <= total <= n * high, "несовместимые суммы")
    if n == 0 or cap < low:
        return 0, 0
    if cap >= high:
        return n, n
    least = _ceil(n * (cap + 1) - total, cap + 1 - low)
    most = (n * high - total) // (high - cap)
    return max(0, least), min(n, most)


def _append(runs, n, total):
    """Самая ровная целая раскладка с заданной суммой"""
    if n:
        value, rem = divmod(total, n)
        for u, count in ((value, n - rem), (value + 1, rem)):
            if not count:
                continue
            if runs and runs[-1][0] == u:
                count += runs.pop()[1]
            runs.append([u, count])


def _solve(prefixes, cap, edge):
    """Пары (длина, сумма) -> две согласованные цепочки префиксов"""
    blocks = []
    prev_n = prev_sum = 0
    for n, total in prefixes:
        m, cost = n - prev_n, total - prev_sum
        feed.require(0 <= m <= cost <= m * edge, "невозможное приращение")
        if m:
            blocks.append((m, cost))
        prev_n, prev_sum = n, total

    result = {0: (0, 0, [], [])}
    end = passed_lo = passed_hi = 0
    low = 1
    runs_lo, runs_hi = [], []
    for i, (m, cost) in enumerate(blocks):
        # Левый сосед задает наименьший конец, правый - наибольшее начало
        high = edge
        if i + 1 < len(blocks):
            size, ticks = blocks[i + 1]
            high = ticks // size
        least, most = _limits(m, cost, low, high, cap)
        for k, runs in ((least, runs_lo), (most, runs_hi)):
            cheap = max(k * low, cost - (m - k) * high)
            _append(runs, k, cheap)
            _append(runs, m - k, cost - cheap)
        passed_lo += least
        passed_hi += most
        end += m
        # Предыдущие записи неизменны, при слиянии создается новая пара
        result[end] = passed_lo, passed_hi, runs_lo.copy(), runs_hi.copy()
        low = _ceil(cost, m)
    return result


def _validate(rows):
    feed.require(tuple(c["shares"] for c in rows) == feed.SIZES, "размеры")
    feed.require(len({c["id"] for c in rows}) == len(rows), "повтор ключа")
    same = ("signal_id", "signal_ns", "delay_ms", "symbol", "side", "mid2", "p0", "p10")
    last = rows[-1]
    q = gross = 0
    prev = None
    for c in rows:
        feed.validate(c)
        feed.require(all(c[k] == last[k] for k in same), "разные срезы")
        feed.require(
            all(c[k] == min(c["shares"], last[k]) for k in ("q0", "q10", "q_hi")),
            "невложенные количества",
        )
        # У известной части до p0 тоже должны совпадать суммы общих префиксов
        size = c["q0"] - q
        value = c["d"] * (c["g0"] - gross)
        if size:
            feed.require(
                (prev is None or prev <= value // size)
                and _ceil(value, size) <= c["d"] * c["p0"]
                and c["d"] * value >= size,
                "порядок до нулевого лимита",
            )
            prev = _ceil(value, size)
        else:
            feed.require(not value, "разные суммы одинаковой длины")
        q, gross = c["q0"], c["g0"]


def _outer(c, visible_hi):
    return c["q_hi"] if c["tail"] and visible_hi == c["q10"] else visible_hi


def joint(rows):
    """Одни и те же четыре суммы для всех нижних и всех верхних границ"""
    rows = tuple(rows)
    _validate(rows)
    cap = rows[-1]["cap"]
    edge = rows[-1]["width"] - int(rows[-1]["tail"])
    solved = _solve([(c["n"], c["ticks"]) for c in rows], cap, edge)
    answers = {}
    for c in rows:
        n, q = c["n"], c["q0"]
        least, most, runs_lo, runs_hi = solved[n]
        alone_lo, alone_hi = _limits(n, c["ticks"], 1, c["width"] - int(c["tail"]), cap)
        feed.require(alone_lo <= least <= most <= alone_hi, "границы")
        hi = _outer(c, q + most)
        answers[c["id"]] = {
            "visible_lo": q + least,
            "visible_hi": q + most,
            "outer_hi": hi,
            "full": feed.status(c, q + least, hi),
            "witness_lo": runs_lo,
            "witness_hi": runs_hi,
            "single_lo": q + alone_lo,
            "single_hi": q + alone_hi,
            "single_full": feed.status(c, q + alone_lo, _outer(c, q + alone_hi)),
        }
    return answers


def _counts(records):
    result: dict[str, int | dict[str, int]] = {
        "count": len(records),
        "p0_full": sum(r["p0_full"] for r in records),
    }
    for key in ("single_full", "full"):
        tally = Counter(r[key] for r in records)
        result[key] = {s: tally[s] for s in (feed.PASS, feed.FAIL, feed.UNKNOWN)}
    return result


def _details(records):
    return {
        **_counts(records),
        "higher_lo": sum(r["visible_lo"] > r["single_lo"] for r in records),
        "lower_hi": sum(r["visible_hi"] < r["single_hi"] for r in records),
        "narrowed": sum(_narrowed(r) for r in records),
        "single_exact": sum(r["single_lo"] == r["single_hi"] for r in records),
        "visible_exact": sum(r["visible_lo"] == r["visible_hi"] for r in records),
        "open_tail": sum(r["outer_hi"] > r["visible_hi"] for r in records),
    }


def _narrowed(r):
    return r["visible_lo"] > r["single_lo"] or r["visible_hi"] < r["single_hi"]


def study():
    cases = {}
    tasks = defaultdict(dict)
    by_size, by_delay = defaultdict(list), defaultdict(list)
    groups = narrowed = 0
    edge_only = {"narrowed_vs_single": 0, "changed_full_vs_single": 0, "further_narrowed": 0}
    for _, rows in feed.groups():
        answers = joint(rows)
        groups += 1
        narrowed += any(_narrowed(r) for r in answers.values())
        cases.update(answers)
        for c in rows:
            size, delay = c["shares"], c["delay_ms"]
            r = dict(answers[c["id"]], p0_full=c["q0"] == size)
            # Изолируем общий край большей заявки до учета остальных сумм
            lo, hi = r["single_lo"], r["single_hi"]
            if rows[-1]["tail"] and not c["tail"]:
                low, high = _limits(c["n"], c["ticks"], 1, c["width"] - 1, c["cap"])
                lo, hi = c["q0"] + low, c["q0"] + high
                edge_only["narrowed_vs_single"] += lo > r["single_lo"] or hi < r["single_hi"]
                edge_only["changed_full_vs_single"] += feed.status(c, lo, hi) != r["single_full"]
            edge_only["further_narrowed"] += r["visible_lo"] > lo or r["visible_hi"] < hi
            by_size[str(size)].append(r)
            by_delay[str(delay)].append(r)
            tasks[c["signal_id"], size][delay] = r

    combined = defaultdict(list)
    unknown = {"visible_only": 0, "tail_only": 0, "both": 0}
    for (_, size), values in tasks.items():
        feed.require(set(values) == set(feed.DELAYS), "набор задержек")
        full = feed.all_delays([r["full"] for r in values.values()])
        if full == feed.UNKNOWN:
            sources = {
                "tail_only" if r["visible_hi"] < size else "visible_only"
                for r in values.values() if r["full"] == feed.UNKNOWN
            }
            unknown["both" if len(sources) == 2 else sources.pop()] += 1
        combined[str(size)].append({
            "p0_full": all(r["p0_full"] for r in values.values()),
            "single_full": feed.all_delays([r["single_full"] for r in values.values()]),
            "full": full,
        })
    return {
        "cases": cases,
        "summary": {
            "groups": groups,
            "narrowed_groups": narrowed,
            "shared_edge_only": edge_only,
            "overall": _details([r for group in by_size.values() for r in group]),
            "by_size": {k: _details(v) for k, v in by_size.items()},
            "by_delay_ms": {k: _details(v) for k, v in by_delay.items()},
            "all_delays": {
                "unknown_sources": unknown,
                "overall": _counts([r for group in combined.values() for r in group]),
                "by_size": {k: _counts(v) for k, v in combined.items()},
            },
        },
    }

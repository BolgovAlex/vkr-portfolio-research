"""Доступность истории на сигнале и наблюдения после сигнала считаются отдельно"""

import csv
import importlib.util
import json
import os
import sys
import traceback
from collections import Counter
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("source114", HERE / "source.py")
source = importlib.util.module_from_spec(spec)
spec.loader.exec_module(source)
need = source.need
num = np.count_nonzero
TERMS = ("absent", "positive", "quote", "zero", "blank")
LABELS = ("absent", "numeric", "blank", "letter", "special")
COHORTS = ("all", "p60", "q60", "p72", "q72")


def read(path):
    with path.open(newline="") as f:
        return list(csv.DictReader(f))


def write(path, rows):
    with path.open("x", newline="") as f:
        w = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def integer(x):
    return pc.fill_null(
        pc.cast(x, pa.decimal128(16, 0)).cast(pa.int32()), -999
    ).to_numpy()


def numeric(raw):
    # Отсутствие строки кодируется нулем в сетке, ни один код не заменяет значение
    b = pc.utf8_trim_whitespace(raw)
    blank = pc.fill_null(pc.equal(b, ""), True)
    letters = pc.fill_null(pc.match_substring_regex(b, r"^[.]?[A-Za-z]+$"), False)
    text = pc.if_else(pc.or_(letters, blank), None, b)
    val = pc.cast(text, pa.float64()).to_numpy(zero_copy_only=False)
    finite = np.isfinite(val)
    need(num(finite) == len(text) - text.null_count, "неконечный RET")
    code = np.select(
        [
            blank.to_numpy(zero_copy_only=False),
            letters.to_numpy(zero_copy_only=False),
            val < -1,
        ],
        [2, 3, 4],
        default=1,
    ).astype("u1")
    return code, np.where(code == 1, val, np.nan)


def grid(path, days, ends):
    data = pq.ParquetFile(path)
    keys = sorted(
        set().union(
            *(
                set(b[0].unique().to_pylist())
                for b in data.iter_batches(columns=["key"], batch_size=1 << 20)
            )
        )
    )
    mapping = pa.array(keys, type=pa.int32())
    shape = (len(days), len(keys))
    price = np.zeros(shape, "u1")
    status = np.zeros(shape, "u1")
    ret = np.full(shape, np.nan, "f8")
    market = np.zeros((len(ends), len(keys)), "i1")
    months = np.full(len(days), -1, "i2")
    months[ends] = np.arange(len(ends))
    for b in data.iter_batches(batch_size=1 << 19):
        d = b["day"].to_numpy()
        i = pc.index_in(b["key"], value_set=mapping).to_numpy()
        need(d.min() >= 0 and d.max() < len(days), "индекс")
        need(
            len(np.unique(d.astype("i8") * len(keys) + i)) == len(d)
            and not price[d, i].any(),
            "повтор",
        )
        p = b["prc"].cast(pa.float64()).to_numpy(zero_copy_only=False)
        need(not np.isinf(p).any(), "цена")
        price[d, i] = np.select([p > 0, p < 0, p == 0], [1, 2, 3], default=4)
        status[d, i], ret[d, i] = numeric(b["ret"])
        j = months[d]
        at = j >= 0
        if at.any():
            mask = pa.array(at)
            x = integer(b["kind"].filter(mask))
            y = integer(b["venue"].filter(mask))
            market[j[at], i[at]] = np.select(
                [
                    (x == -999) | (y == -999),
                    ~np.isin(x, [10, 11]) | ~np.isin(y, [1, 2, 3]),
                ],
                [-1, -2],
                default=y,
            )
    need(price.any(axis=1).all() and num(price) == data.metadata.num_rows, "сессии")
    need(np.array_equal(market != 0, price[ends] != 0), "ключи")
    return np.array(keys, dtype="i4"), price, status, ret, market


def chain(p, ret):
    known = np.isfinite(ret)
    positive = p == 1
    marked = (p == 1) | (p == 2)
    strict = known & positive[:-1] & positive[1:]
    extended = known & marked[:-1] & marked[1:]
    valid = extended.all(axis=0)
    gross = np.full(p.shape[1], np.nan)
    gross[valid] = np.prod(1 + ret[:, valid], axis=0)
    need(np.isfinite(gross[valid]).all(), "произведение")
    return strict, extended, gross


def extend(lengths, complete):
    return np.where(complete, lengths + 1, 0).astype("i2")


def before(t, signal, month, prices_to_date, venue, hist):
    need(len(prices_to_date) == 253, "история")
    active = (venue > 0) & (prices_to_date == 1).all(axis=0)
    rows = []
    for v in (1, 2, 3):
        live = active & (venue == v)
        row = dict(month=month, signal=signal, venue=v, full=int(num(live)))
        for k, runs in hist.items():
            for n in (9, 60, 72):
                row[k + str(n)] = int(num(live & (runs >= n))) if t >= n else ""
        rows.append(row)
    cohorts = {"all": active}
    for key in COHORTS[1:]:
        n = int(key[1:])
        if t >= n:
            cohorts[key] = active & (hist[key[0]] >= n)
    return rows, cohorts


def prefix_loss(x):
    # Непрерывная цепочка отсчитывается от сигнала до первого разрыва
    return np.where(x.all(axis=0), 0, len(x) - np.argmax(~x, axis=0))


def gaps(p, status, strict, extended, after, market, hist, t, cohort):
    result = Counter()
    for i in np.flatnonzero(cohort & (p[-1] != 1)):
        a, b = int(prefix_loss(strict[:, i])), int(prefix_loss(extended[:, i]))
        need(a > 0 and b <= a, "разрыв")
        found = np.flatnonzero(status[-a:, i] == 1)
        later = np.flatnonzero(after[:, i] == 1)
        row = (
            TERMS[p[-1, i]],
            "absent"
            if market[i] == 0
            else "unknown"
            if market[i] == -1
            else "out"
            if market[i] < 0
            else "in",
            LABELS[status[-1, i]],
            a,
            b,
            int(found[0]) if len(found) else "none",
            int(num(p[1:, i] == 1)),
            int(later[0]) + 1 if len(later) else "none",
            *[
                int(hist[k[0]][i] >= int(k[1:])) if t >= int(k[1:]) else ""
                for k in COHORTS[1:]
            ],
        )
        result[row] += 1
    return result


def controls(expected, flow, cohort, market, prc, next_full):
    checks = dict(
        full_absent=market == 0,
        full_unknown=market == -1,
        full_excluded=market == -2,
        full_broken=(market > 0) & ~next_full,
        full_kept=next_full,
        full_no_positive=prc != 1,
        full_exit_positive=(market <= 0) & (prc == 1),
    )
    need(
        flow["signal"] == expected["signal"] and flow["end"] == expected["next_signal"],
        "сдвиг дат",
    )
    for field, cut in checks.items():
        need(num(cohort & cut) == int(expected[field]), field)


def prefix_review(prices, returns, ends, signal_venue, t, recorded, live):
    # Физически отделяем 72 месяца в проверяемой точке, без будущих строк
    start, stop = ends[t - 72], ends[t]
    ix = np.flatnonzero(signal_venue > 0)
    p = prices[start : stop + 1, ix].copy()
    r = returns[start + 1 : stop + 1, ix].copy()
    valid = ix[(p[-253:] == 1).all(axis=0)]
    need(np.array_equal(valid, np.flatnonzero(live)), "префикс состава")
    for months in (9, 60, 72):
        delta = ends[t - months] - start
        known = np.isfinite(r[delta:]).all(axis=0)
        lower = p[delta:].min(axis=0)
        upper = p[delta:].max(axis=0)
        for k, last in (("p", 1), ("q", 2)):
            mask = known & (lower > 0) & (upper <= last)
            need(np.array_equal(mask, recorded[k][ix] >= months), "префикс истории")


def summarize(days, ends, keys, prices, status, ret, market, private):
    current = read(HERE.parent / "r108/reference/current.csv")
    changes = read(HERE.parent / "r108/reference/changes.csv")
    need(len(current) == 600 and len(changes) == 599, "эталон")
    histories, flows, reasons, pairs = [], [], [], []
    hist = {k: np.zeros(len(keys), dtype="i2") for k in ("p", "q")}
    snap = {k: np.zeros((600, len(keys)), bool) for k in COHORTS}
    heads = (
        "price",
        "membership",
        "last_ret",
        "p_lag",
        "q_lag",
        "ret_offset",
        "positive_days",
        "next_positive",
        *COHORTS[1:],
    )
    for t, (a, b) in enumerate(zip(ends, ends[1:])):
        month = days[b][:7]
        label = days[a]
        rows, groups = before(t, label, month, prices[a - 252 : a + 1], market[t], hist)
        histories.extend(rows)
        full = groups["all"]
        need(
            label == current[t]["signal"] and num(full) == int(current[t]["full"]),
            "сигнал",
        )
        if t in (300, 599):
            prefix_review(prices, ret, ends, market[t], t, hist, full)

        p = prices[a : b + 1]
        z = status[a + 1 : b + 1]
        strict, extended, gross = chain(p, ret[a + 1 : b + 1])
        pcpl = strict.all(axis=0)
        qcpl = extended.all(axis=0)
        due = prices[b + 1 : b + 22]
        cohorts = market[t + 1]
        common = dict(month=month, signal=label, end=days[b], sessions=b - a)
        if t < 599:
            next_full = (cohorts > 0) & (prices[b - 252 : b + 1] == 1).all(axis=0)
            controls(changes[t], common, full, cohorts, p[-1], next_full)
        for name, mask in groups.items():
            snap[name][t] = mask
            counts = {
                field: int(num(mask & (p[-1] == index)))
                for index, field in enumerate(TERMS)
            }
            flows.append(
                dict(
                    **common,
                    group=name,
                    n=int(num(mask)),
                    **counts,
                    end_ret=int(num(mask & (z[-1] == 1))),
                    strict_month=int(num(mask & pcpl)),
                    quoted_month=int(num(mask & qcpl)),
                    exit_positive=int(num(mask & (cohorts <= 0) & (p[-1] == 1))),
                )
            )
        detail = gaps(p, z, strict, extended, due, cohorts, hist, t, full)
        need(sum(detail.values()) == num(full & (p[-1] != 1)), "покрытие")
        for record, cnt in sorted(detail.items(), key=lambda x: repr(x[0])):
            reasons.append(
                dict(
                    **common,
                    follow=len(due),
                    **dict(zip(heads, record, strict=True)),
                    n=cnt,
                )
            )

        training = common.copy()
        for k, complete in (("p", pcpl), ("q", qcpl)):
            features = full & (hist[k] >= 9)
            teaching = features & complete
            training[k + "_features"] = int(num(features)) if t >= 9 else ""
            training[k + "_label"] = int(num(teaching)) if t >= 9 else ""
            training[k + "_left"] = (
                int(num(teaching & (cohorts <= 0))) if t >= 9 else ""
            )
        pairs.append(training)
        if private is not None:
            present = (p > 0).any(axis=0)
            np.savez(
                private / (month + ".npz"),
                key=keys[present],
                start=a,
                end=b,
                n_sessions=b - a,
                venue=market[t, present],
                full=full[present],
                p_run=hist["p"][present],
                q_run=hist["q"][present],
                strict=pcpl[present],
                quoted=qcpl[present],
                gross=gross[present],
                end_price=p[-1, present],
                end_ret=z[-1, present],
            )
        hist = {"p": extend(hist["p"], pcpl), "q": extend(hist["q"], qcpl)}
    windows = []
    for years in (25, 35, 40, 50):
        for name, seen in snap.items():
            start = 600 - 12 * years
            first = max(start, 0 if name == "all" else int(name[1:]))
            cohort = seen[first:]
            windows.append(
                dict(
                    years=years,
                    group=name,
                    available=len(cohort),
                    first=days[ends[first + 1]][:7],
                    distinct=int(num(cohort.any(axis=0))),
                    observations=int(num(cohort)),
                    minimum=int(cohort.sum(axis=1).min()),
                )
            )
    old = [
        r for r in flows if r["group"] == "all" and "1997-01" <= r["month"] < "2021-12"
    ]
    need(
        len(old) == 299
        and windows[0]["observations"] == 968556
        and sum(r["n"] for r in old) == 965185
        and sum(r["n"] - r["positive"] for r in old) == 6512,
        "окно",
    )
    return dict(
        history=histories, labels=pairs, outcomes=flows, gaps=reasons, windows=windows
    )


def report(daily, output, private=None):
    days, ends = source.sessions()
    keys, p, z, ret, market = grid(daily, days, ends)
    if private is not None:
        need(private.parent == daily.parent, "локальное сохранение")
        private.mkdir(mode=0o700)
    tables = summarize(days, ends, keys, p, z, ret, market, private)
    output.mkdir()
    for name, rows in tables.items():
        write(output / (name + ".csv"), rows)
    info = dict(
        first=days[0],
        last=days[-1],
        days=len(days),
        rows=int(num(p)),
        codes={l: int(num(z == i)) for i, l in enumerate(LABELS) if i},
        physical_prefix=[days[ends[t]] for t in (300, 599)],
    )
    (output / "coverage.json").write_text(json.dumps(info, indent=2) + "\n")
    print("Сессии", len(days), "строки", info["rows"], "месяцы", len(tables["labels"]))


if __name__ == "__main__":
    os.umask(0o077)
    try:
        report(*(Path(v).resolve() for v in sys.argv[1:]))
    except Exception as exc:
        frames = [
            x.lineno
            for x in traceback.extract_tb(exc.__traceback__)
            if x.filename == __file__
        ]
        sys.exit(f"STOP {type(exc).__name__} {frames}")

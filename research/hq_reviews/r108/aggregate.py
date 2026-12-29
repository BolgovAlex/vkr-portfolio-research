"""Обработка закрытого среза R108. В открытом выходе только численности"""

import csv
import sys
import traceback
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.compute as pc
import pyarrow.parquet as pq

HERE = Path(__file__).resolve().parent
s = spec_from_file_location("r108_project", HERE / "project.py")
source = module_from_spec(s)
s.loader.exec_module(source)
need = source.need
number = np.count_nonzero
SIZES = ("SMALL", "MID", "LARGE", "UNKNOWN")


def save(dest, rows):
    with dest.open("x", encoding="utf-8", newline="") as f:
        out = csv.DictWriter(f, fieldnames=rows[0], lineterminator="\n")
        out.writeheader()
        out.writerows(rows)


def build(path, days):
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
    matrix = np.zeros((len(keys), len(days)), dtype="u1")
    for b in data.iter_batches(batch_size=1 << 20):
        d = b["day"].to_numpy()
        i = pc.index_in(b["key"], value_set=mapping).to_numpy()
        status = b["price"].to_numpy()
        need(
            d.min() >= 0
            and d.max() < len(days)
            and status.min() > 0
            and status.max() <= 4,
            "поле дня",
        )
        need(
            len(np.unique(i.astype("int64") * len(days) + d)) == len(d)
            and not matrix[i, d].any(),
            "повтор",
        )
        matrix[i, d] = status
    need(number(matrix) == data.metadata.num_rows, "строки")
    return matrix, mapping


def integers(a):
    return pc.cast(pc.fill_null(pc.cast(a, pa.decimal128(16, 0)), -999), pa.int64())


def classify(row):
    shares = integers(row["shares"])
    prices = pc.cast(row["price"], pa.decimal128(18, 10))
    value = pc.multiply(prices, pc.cast(shares, pa.decimal128(19, 0)))
    bucket = pc.if_else(
        pc.fill_null(pc.and_(pc.greater(prices, 0), pc.greater(shares, 0)), False),
        pc.if_else(
            pc.less(value, 300000), 0, pc.if_else(pc.less(value, 2000000), 1, 2)
        ),
        3,
    )
    return bucket.to_numpy()


def eligible(x, y):
    # 0 нет строки, -1 пустой код, -2 другой тип, -3 иная площадка
    return np.select(
        [(x == -999) | (y == -999), ~np.isin(x, [10, 11]), ~np.isin(y, [1, 2, 3])],
        [-1, -2, -3],
        default=y,
    )


def summarize(idx, signal, values, gaps, fx, tail, known):
    def measure(b):
        return number(idx & b) if known else None

    return dict(
        signal=signal,
        n=number(idx),
        positive=number(idx & (values == 1)),
        negative=number(idx & (values == 2)),
        zero=number(idx & (values == 3)),
        blank=number(idx & (values == 4)),
        full=measure(gaps == 0),
        signed=measure(fx),
        gap1=measure(gaps == 1),
        gap2_5=measure((gaps >= 2) & (gaps <= 5)),
        gap6plus=measure(gaps > 5),
        tail21=measure(tail >= 21),
        tail63=measure(tail >= 63),
        tail126=measure(tail >= 126),
        status="OK" if known else "UNKNOWN",
    )


def snapshot(signal, window, keys, kind, venue, size):
    need(window.shape[1] == 253, "длина")
    universe = len(window)
    obs = window[:, -1]
    need(
        len(keys) == len(np.unique(keys)) == number(obs) and obs[keys].all(),
        "ключи среза",
    )
    code = np.zeros(universe, dtype="i1")
    code[keys] = eligible(kind, venue)
    current = np.flatnonzero(code > 0)
    segment = window[current]
    known = bool(window.any(axis=0).all())
    pos = segment == 1
    gaps = 253 - pos.sum(axis=1)
    signed = (pos | (segment == 2)).all(axis=1)
    tail = np.where(gaps == 0, 253, np.argmax(~pos[:, ::-1], axis=1))
    value = obs[current]
    by_size = np.full(universe, 3)
    by_size[keys] = size
    row = summarize(
        np.ones(len(current), dtype=bool), signal, value, gaps, signed, tail, known
    )
    row.update(
        raw=len(keys),
        missing_code=number(code == -1),
        other_type=number(code == -2),
        other_exchange=number(code == -3),
    )
    for k in (10, 11):
        row["type" + str(k)] = number((kind == k) & (code[keys] > 0))
    groups = []
    for venue in (1, 2, 3):
        q = code[current] == venue
        row["ex" + str(venue)] = number(q)
        for i, label in enumerate(SIZES):
            g = summarize(
                q & (by_size[current] == i), signal, value, gaps, signed, tail, known
            )
            groups.append(dict(exchange=venue, size=label, **g))
    full = np.zeros(universe, dtype=bool)
    if known:
        full[current[gaps == 0]] = True
    return row, groups, code, full


def flow(signal, after, before, now, g, f, on, known):
    prev = before > 0
    cur = now > 0
    keep = prev & cur
    gone = prev & ~cur
    result = dict(
        signal=signal,
        next_signal=after,
        kept=number(keep),
        swap=number(keep & (now != before)),
        absent=number(prev & (now == 0)),
        unknown_code=number(prev & (now == -1)),
        excluded=number(prev & (now < -1)),
        entered=number(cur & ~prev),
        off_positive=number(gone & (on == 1)),
        kept_positive=number(keep & (on == 1)),
    )
    for name, q in [
        ("full_absent", now == 0),
        ("full_unknown", now == -1),
        ("full_excluded", now < -1),
        ("full_broken", cur & ~f),
        ("full_kept", cur & f),
        ("full_no_positive", on != 1),
        ("full_exit_positive", gone & (on == 1)),
    ]:
        result[name] = number(q & g) if known else None
    return result


def history(ends, days, codes, ready, matrix, complete):
    transitions = []
    terminal = []
    spans = []
    for i, t in enumerate(ends):
        here = days[t]
        if i + 1 < len(ends):
            nxt = ends[i + 1]
            transitions.append(
                flow(
                    here,
                    days[nxt],
                    codes[i],
                    codes[i + 1],
                    ready[i],
                    ready[i + 1],
                    matrix[:, nxt],
                    complete[i] and complete[i + 1],
                )
            )
        mask = (codes[i] > 0) & (codes[-1] > 0)
        terminal.append(
            dict(
                signal=here,
                kept=number(mask),
                positive_kept=number(mask & (matrix[:, t] == 1)),
                full_kept=number(mask & ready[i]) if complete[i] else None,
            )
        )
    for y in (25, 35, 40, 50):
        current = codes[-12 * y :] > 0
        all_known = all(complete[-12 * y :])
        full = ready[-12 * y :]
        spans.append(
            dict(
                years=y,
                unique_ids=number(current.any(axis=0)),
                always=number(current.all(axis=0)),
                both_ends=number(current[0] & current[-1]),
                ever_full=number(full.any(axis=0)) if all_known else None,
                always_full=number(full.all(axis=0)) if all_known else None,
            )
        )
    return transitions, terminal, spans


def aggregate(folder, dest):
    need((folder / "complete").read_text().strip() == source.DIGEST, "версия")
    days, ends = source.calendar()
    matrix, mapping = build(folder / "daily.parquet", days)
    data = pq.read_table(folder / "ends.parquet")
    indices = pc.index_in(data["key"], value_set=mapping)
    need(not indices.null_count, "сигналы")
    keys = indices.to_numpy()
    a = integers(data["kind"]).to_numpy()
    b = integers(data["exchange"]).to_numpy()
    size = classify(data)
    levels = data["day"].to_numpy()
    order = np.argsort(levels, kind="stable")
    lo = np.searchsorted(levels[order], ends)
    hi = np.searchsorted(levels[order], ends, side="right")
    need((hi - lo).sum() == len(data) and (hi > lo).all(), "нет среза")
    codes = []
    ready = []
    rows = []
    baskets = []
    for i, t in enumerate(ends):
        ids = order[lo[i] : hi[i]]
        ans, groups, c, f = snapshot(
            days[t], matrix[:, t - 252 : t + 1], keys[ids], a[ids], b[ids], size[ids]
        )
        rows.append(ans)
        baskets.extend(groups)
        codes.append(c)
        ready.append(f)
    known = [r["status"] == "OK" for r in rows]
    changes, terminal, spans = history(
        ends, days, np.stack(codes), np.stack(ready), matrix, known
    )
    counts = dict(
        sessions=len(days),
        rows=number(matrix),
        days_without_rows=number(~matrix.any(axis=0)),
        signals=len(rows),
        on_signals=len(data),
        unknown_windows=known.count(False),
    )
    dest.mkdir()
    for name, group in [
        ("current", rows),
        ("groups", baskets),
        ("changes", changes),
        ("terminal", terminal),
        ("windows", spans),
        ("coverage", [counts]),
    ]:
        save(dest / (name + ".csv"), group)
    print(counts)


if __name__ == "__main__":
    try:
        aggregate(*map(Path, sys.argv[1:]))
    except Exception as exc:
        raise SystemExit(
            f"STOP {type(exc).__name__} "
            + ",".join(
                str(r.lineno)
                for r in traceback.extract_tb(exc.__traceback__)
                if r.filename == __file__
            )
        ) from None

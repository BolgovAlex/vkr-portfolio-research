"""В закрытой копии проверить наличие цен. Выход ограничен агрегатами"""

import hashlib
import importlib.util
import itertools
import json
import sys
from collections import defaultdict, deque
from datetime import date
from pathlib import Path

HERE = Path(__file__).resolve().parent
BASE = HERE.parent / "r103"
ROOT = HERE.parents[2]


def module(path):
    spec = importlib.util.spec_from_file_location(path.stem, path)
    obj = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(obj)
    return obj


old = module(BASE / "prepare.py")
project = module(BASE / "project.py")
need = old.need


def scope():
    groups = old.blocks(BASE / "reference/series.csv.gz")
    certified = old.blocks(BASE / "results/sol_1/output/pool.csv.gz")
    reference = iter(old.rows(HERE.parent / "r105/shared/funnel.csv"))
    history = deque(maxlen=61)
    seen = defaultdict(set)
    months = []
    allowed = set()
    for stamp, block in groups:
        if stamp > "2021-11-30":
            break
        members = {(k, v["spell"]) for k, v in block.items()}
        if stamp >= "1971-12":
            ref = next(reference)
            prices = {(k, block[k]["spell"]) for k in old.pset(block)}
            allowed.update(k for k, _ in prices)
            repeat = {k for k, s in prices if seen.get(k, set()) - {s}}
            continuous = h60 = None
            if len(history) == 61:
                continuous = prices.intersection(*history)
                h60 = {(k, v["spell"]) for k, v in old.take(certified, stamp).items()}
                need(h60 <= continuous, stamp + " H60")
            for key, group in (
                ("members", members),
                ("p", prices),
                ("continuous", continuous),
                ("h60", h60),
            ):
                need(
                    ref[key] == ("" if group is None else str(len(group))),
                    stamp + " " + key,
                )
            need(stamp == ref["signal"], stamp)
            months.append((ref, members, prices, repeat, continuous, h60))
        history.append(members)
        for k, s in members:
            seen[k].add(s)
    need(
        len(months) == 600
        and next(reference, None) is None
        and next(certified, None) is None,
        "calendar",
    )
    return months, sorted(allowed)


def calendar(months):
    days, ends = project.axis()
    axis = {days[d]: i for i, d in enumerate(ends)}
    first = ends[axis[months[0][0]["signal"]] - 61] - 252
    last = ends[axis[months[-1][0]["signal"]]]
    need(first >= 0 and days[last] == "2021-11-30", "window")
    bounds = []
    for ref, *_ in months:
        t = axis[ref["signal"]]
        stops = ends[t - 61 : t - 1] + [ends[t]]
        need(
            len(stops) == 61
            and all(0 < b - a <= 253 for a, b in itertools.pairwise(stops)),
            "overlap",
        )
        start = stops[0] - 252
        need(ref["mask"] == str(int(days[start] >= "1990-01-01")), "mask")
        bounds.append((start - first, stops[-1] - first))
    return days[first : last + 1], bounds


def mask(path, days, keys):
    import numpy as np
    import pyarrow as pa
    import pyarrow.compute as pc
    import pyarrow.dataset as ds

    src = ds.dataset(str(path), format="parquet")
    dates = np.array(days, dtype="datetime64[D]")
    axis = pa.array([date.fromisoformat(d) for d in days], type=pa.date32())
    scope_dates = ds.field("date").cast(pa.date32()).isin(axis)
    batches = {"batch_size": 65536, "use_threads": False, "batch_readahead": 1}
    names = set()
    for b in src.to_batches(filter=scope_dates, columns=["ticker"], **batches):
        names.update(pc.unique(b.column("ticker")).to_pylist())
    names.discard(None)
    by_token = {project.lib.token(n): n for n in names}
    need(
        len(by_token) == len(names) and set(keys) <= by_token.keys(), "ambiguous ticker"
    )
    labels = pa.array([by_token[k] for k in keys], type=pa.large_string())
    selector = scope_dates & ds.field("ticker").cast(pa.large_string()).isin(labels)
    shape = (len(keys), len(days))
    values = np.zeros(shape, dtype=np.int16)
    present = np.zeros(shape, dtype=bool)
    ids = {}
    for b in src.to_batches(
        filter=selector,
        columns=["date", "ticker", "close", "adj_close", "source"],
        **batches,
    ):
        if not len(b):
            continue
        stamps = b.column("date").to_numpy().astype("datetime64[D]")
        i = (
            pc.fill_null(
                pc.index_in(
                    b.column("ticker").cast(pa.large_string()), value_set=labels
                ),
                -1,
            )
            .to_numpy()
            .astype(np.int64)
        )
        j = np.searchsorted(dates, stamps)
        need(
            (i >= 0).all() and (j < len(days)).all() and (dates[j] == stamps).all(),
            "scope",
        )
        need(
            not present[i, j].any() and len(np.unique(i * len(days) + j)) == len(i),
            "duplicate",
        )
        present[i, j] = True
        encoded = pc.dictionary_encode(pc.fill_null(b.column("source"), ""))
        cats = np.array(
            [
                0
                if source in ("", "carried-patch")
                else ids.setdefault(source, len(ids) + 1)
                for source in encoded.dictionary.to_pylist()
            ]
        )
        need(len(ids) < 32767, "sources")
        valid = np.ones(len(b), dtype=bool)
        for key in ("close", "adj_close"):
            x = b.column(key).to_numpy(zero_copy_only=False)
            valid &= np.isfinite(x) & (x > 0)
        values[i, j] = np.where(valid, cats[encoded.indices.to_numpy()], 0)
    lookup = {by_token[k]: i for i, k in enumerate(keys)}
    for ticker, lo, hi in project.lib.excluded():
        if ticker in lookup:
            j = dates.searchsorted(np.datetime64(lo))
            end = dates.searchsorted(np.datetime64(hi), side="right")
            values[lookup[ticker], j:end] = 0
    need(not lookup.keys() & project.lib.CONFLICT, "conflict")
    return values


def summary(months, bounds, keys, values):
    import numpy as np

    lookup = {k: i for i, k in enumerate(keys)}
    output = []
    flow = []
    previous = None
    for (ref, members, prices, repeat, continuous, h60), (lo, end) in zip(
        months, bounds, strict=True
    ):
        stamp = ref["signal"]
        observed = sorted(key for key in members if key[0] in lookup)
        indexes = np.array([lookup[k] for k, _ in observed])
        actual = {
            k
            for k, ok in zip(
                observed,
                (values[indexes, end - 252 : end + 1] > 0).all(axis=1),
                strict=True,
            )
            if ok
        }
        need(prices == actual, stamp + " P")
        ordered = sorted(prices)
        idx = np.array([lookup[k] for k, _ in ordered])
        window = values[idx, lo : end + 1]
        missing = (window == 0).sum(axis=1)
        full = {k for k, n in zip(ordered, missing, strict=True) if n == 0}
        single = {
            k
            for k, n in zip(
                ordered, (window.min(axis=1) == window.max(axis=1)), strict=True
            )
            if n
        }
        need(single <= full, stamp + " source")
        run = project.lib.run_length(window > 0)
        need(
            (run >= 253).all() and int((run == end + 1 - lo).sum()) == len(full), "run"
        )
        result = {
            "signal": stamp,
            "days": end - lo + 1,
            "x60": len(full),
            "single": len(single),
            "one_gap": int((missing == 1).sum()),
            "many_gaps": int((missing > 1).sum()),
            "gap_sessions": int(missing.sum()),
            "tail_min": int(run.min()),
            "tail_sum": int(run.sum()),
        }
        if h60 is None:
            result.update(
                extra="", extra_prior_spell="", extra_one_source="", extra_both=""
            )
        else:
            need(full & continuous == h60, stamp + " equal history")
            new = full - h60
            repeated = {key for key in new if key[0] in repeat}
            result.update(
                extra=len(new),
                extra_prior_spell=len(repeated),
                extra_one_source=len(new & single),
                extra_both=len(repeated & single),
            )
        output.append(result)
        if previous is not None:
            source, prior = previous
            flow.append(
                {
                    "signal": source,
                    "retained": len(prior & full),
                    "exits": len(prior - members),
                    "lost_p": len((prior & members) - prices),
                    "lost_x": len((prior & prices) - full),
                    "arrivals": len(full - prior),
                }
            )
        previous = (stamp, full)
    return output, flow


def verify(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def main(path, dest):
    for line in (HERE / "extraction.sha256").read_text().splitlines():
        sha, name = line.split("  ", 1)
        need(verify(ROOT / name) == sha, name)
    need(verify(path) == json.loads(project.lib.META.read_text())["sha256"], "snapshot")
    months, keys = scope()
    days, bounds = calendar(months)
    values = mask(path, days, keys)
    counts, flows = summary(months, bounds, keys, values)
    for stop in (1, 39, 301, 599):
        cutoff = bounds[stop - 1][1] + 1
        historical = sorted({k for m in months[:stop] for k, _ in m[2]})
        past = set(historical)
        selected = [i for i, k in enumerate(keys) if k in past]
        prefix = summary(
            months[:stop], bounds[:stop], historical, values[selected, :cutoff]
        )
        need(prefix == (counts[:stop], flows[: stop - 1]), "prefix")
    dest.mkdir()
    old.emit(dest / "counts.csv", counts)
    old.emit(dest / "changes.csv", flows)
    print("R106", days[0], days[-1], len(days), len(counts), len(flows))


if __name__ == "__main__":
    main(Path(sys.argv[1]), Path(sys.argv[2]))

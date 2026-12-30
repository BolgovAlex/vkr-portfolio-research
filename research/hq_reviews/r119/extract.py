"""Единственное чтение месячных масок R114 для отдельного допуска R119"""

import csv
import hashlib
import io
import os
import sys
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
HQ = HERE.parent
MONTHS = tuple(f"{1972 + i // 12}-{i % 12 + 1:02d}" for i in range(600))
PRICE = ("absent", "positive", "quote", "zero", "blank")
RET = ("absent", "numeric", "blank", "letter", "special")
FIELDS = ["key", "full", "p_run", "strict", "quoted", "end_price", "end_ret"]


def need(ok, msg):
    if not ok:
        raise ValueError(msg)


def rows(path):
    with path.open(encoding="utf-8", newline="") as f:
        return list(csv.DictReader(f, strict=True))


def verify_public():
    root = HQ.parents[1]
    for line in (HERE / "sources.sha256").read_text().splitlines():
        digest, name = line.split("  ", 1)
        need(hashlib.sha256((root / name).read_bytes()).hexdigest() == digest, "public")


def manifest(body):
    hashes = {}
    for line in body.decode().splitlines():
        digest, name = line.split(None, 1)
        file = Path(name.lstrip("*")).name
        need(
            file not in hashes
            and len(digest) == 64
            and len(bytes.fromhex(digest)) == 32,
            "manifest",
        )
        hashes[file] = digest
    need(sorted(hashes) == [m + ".npz" for m in MONTHS], "calendar manifest")
    return hashes


def pre(key, full, run, t):
    need(
        key.dtype.kind in "iu" and np.all(key > 0) and np.all(key[1:] > key[:-1]), "key"
    )
    need(
        full.dtype.kind == "b"
        and run.dtype.kind in "iu"
        and np.all((run >= 0) & (run <= t)),
        "history",
    )
    return {"key": key[full], "run": run[full]}


def post(key, strict, q, price, ret):
    need(
        strict.dtype.kind == q.dtype.kind == "b"
        and price.dtype.kind in "ui"
        and ret.dtype.kind in "ui",
        "types",
    )
    need(
        np.all((price >= 0) & (price < 5) & (ret >= 0) & (ret < 5))
        and np.array_equal(price == 0, ret == 0),
        "codes",
    )
    need(
        np.all(~strict | (q & (price == 1)))
        and np.all(~q | (((price == 1) | (price == 2)) & (ret == 1))),
        "chain",
    )
    return {"key": key, "strict": strict, "quoted": q, "price": price, "ret": ret}


def sequence(previous, keys, run):
    if previous:
        old, length = previous
        common, ia, ib = np.intersect1d(
            old, keys, assume_unique=True, return_indices=True
        )
        need(
            len(common) == len(old)
            and np.array_equal(length[ia], run[ib])
            and len(ib) == np.count_nonzero(run),
            "carry",
        )
    else:
        need(not run.any(), "start")


def align(first, last):
    j = np.searchsorted(last["key"], first["key"])
    need(
        np.all(j < len(last["key"])) and np.array_equal(last["key"][j], first["key"]),
        "join",
    )
    return {f: last[f][j] for f in ("price", "ret", "strict", "quoted")}


def control(t, first, last, row, label, public):
    x = align(first, last)
    n = len(first["key"])
    need(
        n == int(row["full"])
        and int((~x["strict"]).sum()) == int(row["full_incomplete"])
        and int((x["price"] != 1).sum()) == int(row["full_no_positive"]),
        "full",
    )
    for h in (9, 60):
        use = first["run"] >= h
        if t < h:
            need(
                not use.any() and row["p_features" if h == 9 else "p60"] == "", "short"
            )
        elif h == 9:
            need(
                int(use.sum()) == int(row["p_features"]) == int(label["p_features"])
                and int(x["strict"][use].sum())
                == int(row["p_label"])
                == int(label["p_label"]),
                "p9",
            )
        else:
            need(
                int(use.sum()) == int(row["p60"])
                and int((~x["strict"][use]).sum()) == int(row["p60_incomplete"])
                and int((x["price"][use] != 1).sum()) == int(row["p60_no_positive"]),
                "p60",
            )
    for group, mask in [("all", first["run"] >= 0), ("p60", first["run"] >= 60)]:
        if group == "p60" and t < 60:
            continue
        obs = public[MONTHS[t], group]
        expected = {
            "n": mask.sum(),
            "strict_month": x["strict"][mask].sum(),
            "quoted_month": x["quoted"][mask].sum(),
            "end_ret": (x["ret"][mask] == 1).sum(),
        }
        expected.update(
            zip(PRICE, np.bincount(x["price"][mask], minlength=5), strict=True)
        )
        need(all(int(obs[k]) == v for k, v in expected.items()), "outcomes")


def unpack(data, digest):
    need(hashlib.sha256(data).hexdigest() == digest, "hash")
    with np.load(io.BytesIO(data), allow_pickle=False) as package:
        cols = {f: package[f] for f in FIELDS}
        start, end, sessions = (
            int(package[k].item()) for k in ("start", "end", "n_sessions")
        )
    need(
        all(a.ndim == 1 and a.shape == cols["key"].shape for a in cols.values()),
        "shape",
    )
    return cols, start, end, sessions


def run(folder, listing, dest):
    verify_public()
    records = rows(HQ / "r118/shared/wide.csv")
    labels = rows(HQ / "r114/shared/labels.csv")
    public = {
        (r["month"], r["group"]): r for r in rows(HQ / "r114/shared/outcomes.csv")
    }
    need(
        [r["month"] for r in records] == list(MONTHS) == [r["month"] for r in labels],
        "months",
    )
    body = listing.read_bytes()
    hashes = manifest(body)
    os.umask(0o077)
    dest.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name in ("signals", "outcomes"):
        (dest / name).mkdir()
    prev = None
    stop = None
    for t, m in enumerate(MONTHS):
        row = records[t]
        file = m + ".npz"
        cols, a, b, n = unpack((folder / file).read_bytes(), hashes[file])
        need(
            (t == 0 or a == stop) and b - a == n == int(row["sessions"]) and a >= 252,
            "sessions",
        )
        stop = b
        key, runlen = cols["key"], cols["p_run"]
        sequence(prev, key, runlen)
        first = pre(key, cols["full"], runlen, t)
        np.savez(dest / "signals" / file, **first)
        last = post(
            key, cols["strict"], cols["quoted"], cols["end_price"], cols["end_ret"]
        )
        control(t, first, last, row, labels[t], public)
        np.savez(dest / "outcomes" / file, **last)
        valid = last["strict"]
        prev = (key[valid], runlen[valid] + 1)
    (dest / "complete").write_text(
        hashlib.sha256(body).hexdigest() + "\n", encoding="ascii"
    )
    print("MATCH 600")


if __name__ == "__main__":
    try:
        run(*map(Path, sys.argv[1:]))
    except Exception as e:  # noqa: BLE001 - пути и ключи остаются локальными
        print("STOP", type(e).__name__)
        raise SystemExit(1) from None

"""Один локальный вход для R217 из закрепленных оценок R131. Без повторного исполнения"""

from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN
from hashlib import sha256
from itertools import islice
from pathlib import Path
import json, csv, sys, gzip, argparse, os

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r217 import feed as f
from r217.feed import require


def rows(i):
    with (f.ROOT / f.INPUTS[i]).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def scaled(z):
    return int((z * f.UNIT).to_integral_value(rounding=ROUND_HALF_EVEN))


def panel(src):
    require(
        sha256(src.read_bytes()).hexdigest()
        == (f.ROOT / f.INPUTS[0]).read_text().split()[0],
        "версия решений",
    )
    ends = {r["book"]: r for r in rows(1) if r["scope"] == "STRICT"}
    ref = {r["book"]: r for r in rows(2)}
    months = rows(3)[: f.MONTHS]
    require(
        months[0]["day"] == "1996-12-31"
        and months[-1]["end"] == "2019-06-28"
        and len(months) == f.MONTHS,
        "граница времени",
    )
    require(
        all(
            v["strict"] == "True" and (not i or v["day"] == months[i - 1]["end"])
            for i, v in enumerate(months)
        ),
        "последовательность",
    )
    ready = [int(m["ready"] == "True") for m in months]
    require(
        sum(ready) == 205 and scaled(D("1.005").ln()) == f.DELTA,
        "месяцы выбора или порог",
    )
    nav = {k: [] for k in f.BOOKS}
    turnover = {k: [] for k in f.BOOKS}
    fees = {k: [] for k in f.BOOKS}
    with gzip.open(src, "rb") as stream:
        for j, line in enumerate(islice(stream, f.MONTHS)):
            row = json.loads(line, parse_float=D)
            require(
                row["day"] == months[j]["day"] and set(row["orders"]) == set(f.BOOKS),
                "даты",
            )
            for k, t in row["orders"].items():
                a, c, v = D(t["nav"]), D(t["fee"]), D(t["turnover"])
                require(
                    t["prior"] == "STRICT"
                    and a > 0
                    and v >= 0
                    and 0 <= c < 1
                    and abs(c - v * D("0.0003")) < D("1e-12"),
                    "масштаб",
                )
                nav[k].append(a)
                turnover[k].append(v)
                fees[k].append(c)
    books = {}
    for k in f.BOOKS:
        z = ends[k]
        path = nav[k]
        require(
            len(path) == f.MONTHS
            and path[0] == 100000
            and z["end"] == months[-1]["end"]
            and int(z["months"]) == f.MONTHS,
            "счет",
        )
        require(
            abs(
                sum(a * c for a, c in zip(path, fees[k], strict=True))
                - D(z["fees_usd"])
            )
            < D("0.01")
            and abs(sum(turnover[k]) - D(z["turnover"])) < D("1e-8"),
            "комиссии",
        )
        path.append(D(z["nav_usd"]))
        drag = [-(1 - c).ln() for c in fees[k]]
        data = books[k] = {key: [] for key in ("loss", "log", "turn", "drag", "dd")}
        for i in range(f.WINDOWS):
            end = i + f.WIDTH
            growth = path[end] / path[i]
            p = path[i : end + 1]
            peak = p[0]
            dd = D(0)
            for x in p:
                peak = max(peak, x)
                dd = max(dd, 1 - x / peak)
            for key, x in (
                ("loss", 1 - growth),
                ("log", growth.ln()),
                ("turn", sum(turnover[k][i:end])),
                ("drag", sum(drag[i:end])),
                ("dd", dd),
            ):
                data[key].append(scaled(x))
        loss = sorted(data["loss"], reverse=True)
        es_pct = D(100) * (20 * sum(loss[:12]) + 19 * loss[12]) / (259 * f.UNIT)
        require(
            abs(es_pct - D(ref[k]["es_percent"])) <= D("0.00000051")
            and sum(x > f.LIMIT for x in loss) == int(ref[k]["above_25"]),
            "контроль R141",
        )
    return dict(
        id="STRICT",
        books=books,
        ready=[sum(ready[i : i + f.WIDTH]) for i in range(f.WINDOWS)],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--write", action="store_true")
    args = parser.parse_args()
    require(not args.write or args.source, "нет исходного архива")
    if args.source:
        with localcontext() as ctx:
            ctx.prec = 55
            raw = (
                json.dumps(panel(args.source), sort_keys=True, separators=(",", ":"))
                + "\n"
            ).encode()
        if args.write:
            out = Path(os.environ["R217_DATA"]).resolve()
            require(
                not out.is_relative_to(f.ROOT) and not out.exists(),
                "отдельный новый файл",
            )
            with os.fdopen(
                os.open(out, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb"
            ) as fd:
                fd.write(raw)
            stamp = dict(
                sha256=sha256(raw).hexdigest(), series=4, windows=f.WINDOWS, sets=f.N
            )
            require(
                not (f.HERE / "shared/identity.json").exists()
                or json.loads((f.HERE / "shared/identity.json").read_bytes()) == stamp,
                "иная версия",
            )
            (f.HERE / "shared/identity.json").write_text(
                json.dumps(stamp, indent=2) + "\n"
            )
        require(json.loads(raw) == f.cases()[0], "байты входа")
    c = f.cases()[0]
    require(
        set(c["books"]) == set(f.BOOKS) and len(c["ready"]) == f.WINDOWS, "покрытие"
    )
    print("MATCH R217 270 months, 259 windows, 4 accounts,", f.N, "sets")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError):
        raise SystemExit("STOP недоступен вход R217") from None

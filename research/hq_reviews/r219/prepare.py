"""Сверка уже сохраненных оценок. Выход для расчета содержит только ранги и календарь"""

from decimal import Decimal as D, localcontext, ROUND_HALF_EVEN
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from itertools import islice
import argparse, csv, json, os, gzip, sys

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from r219 import feed as f
from r219.feed import require


def public(i):
    with (f.ROOT / f.INPUTS[i]).open(encoding="utf-8", newline="") as src:
        return list(csv.DictReader(src))


def micro(value):
    return int((D(value) * 1_000_000).to_integral_value(rounding=ROUND_HALF_EVEN))


def calendar():
    months = public(2)[: f.MONTHS]
    require(
        len(months) == f.MONTHS
        and months[0]["day"] == "1996-12-31"
        and months[-1]["end"] == "2019-06-28",
        "границы",
    )
    require(
        all(
            v["strict"] == "True"
            and v["ready"] in ("True", "False")
            and (not i or v["day"] == months[i - 1]["end"])
            for i, v in enumerate(months)
        ),
        "последовательность",
    )
    ready = tuple(int(v["ready"] == "True") for v in months)
    require(sum(ready) == 205, "условия выбора")
    days = [v["day"] for v in months] + [months[-1]["end"]]
    require(len(set(days)) == len(days) and days == sorted(days), "даты")
    ends = {v["book"]: v for v in public(1) if v["scope"] == "STRICT"}
    points = [v for v in public(3) if v["window"] == "STRICT"]
    marks = {(v["book"], v["date"]): D(v["nav_usd"]) for v in points}
    require(
        set(ends) == set(f.BOOKS)
        and len(marks) == len(points)
        and set(marks) == {(k, days[j]) for k in f.BOOKS for j in f.MARKS},
        "годовые срезы",
    )
    return days, ready, ends, marks


def panel(source):
    require(
        sha256(source.read_bytes()).hexdigest()
        == (f.ROOT / f.INPUTS[0]).read_text().split()[0],
        "версия решений",
    )
    days, ready, ends, marks = calendar()
    books = {k: [] for k in f.BOOKS}
    with gzip.open(source, "rb") as stream:
        for i, line in enumerate(islice(stream, f.MONTHS)):
            row = json.loads(line, parse_float=D)
            require(
                row["day"] == days[i] and set(row["orders"]) == set(f.BOOKS),
                "даты и счета",
            )
            for k, t in row["orders"].items():
                a, c, v = D(t["nav"]), D(t["fee"]), D(t["turnover"])
                require(
                    t["prior"] == "STRICT"
                    and a > 0
                    and v >= 0
                    and 0 <= c < 1
                    and abs(c - v * D("0.0003")) < D("1e-12"),
                    "комиссия",
                )
                books[k].append((a, c))
    net, gross = {}, {}
    for k, data in books.items():
        end = ends[k]
        require(
            len(data) == f.MONTHS
            and data[0][0] == 100000
            and int(end["months"]) == f.MONTHS
            and end["end"] == days[-1],
            "версия пути",
        )
        require(
            abs(sum(a * c for a, c in data) - D(end["fees_usd"])) < D("0.01"), "расходы"
        )
        path = [a for a, _ in data] + [D(end["nav_usd"])]
        require(
            all(abs(path[j] - marks[k, days[j]]) < D("0.01") for j in f.MARKS),
            "отметки R215",
        )
        net[k] = list(map(micro, path))
        require(min(net[k]) > 0, "нулевой знаменатель")
        factor = D(1)
        gross[k] = [net[k][0]]
        for (_, fee), end_value in zip(data, path[1:], strict=True):
            factor *= 1 - fee
            gross[k].append(micro(end_value / factor))
    relative = {}
    for pair in f.PAIRS:
        l, r = pair.split("-")
        relative[pair] = f.ranks(
            [Fraction(x, y) for x, y in zip(net[l], net[r], strict=True)]
        )
    result = dict(
        id="STRICT",
        months=f.MONTHS,
        marks=f.MARKS,
        ready=ready,
        relative=relative,
        net={k: f.ranks(v) for k, v in net.items()},
        gross={k: f.ranks(v) for k, v in gross.items()},
    )
    f.validate(result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--full", action="store_true")
    args = parser.parse_args()
    require(bool(args.source) == args.write, "нужны --source и --write вместе")
    if args.write:
        dest = Path(os.environ["R219_DATA"]).resolve()
        require(f.ROOT not in dest.parents and not dest.exists(), "назначение")
        with localcontext() as ctx:
            ctx.prec = 80
            data = json.dumps(
                panel(args.source), sort_keys=True, separators=(",", ":")
            ).encode()
        with open(
            dest, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)
        ) as out:
            out.write(data)
        folder = f.HERE / "shared"
        folder.mkdir(exist_ok=True)
        meta = dict(
            sha256=sha256(data).hexdigest(), steps=f.MONTHS, books=4, public_marks=96
        )
        (folder / "identity.json").write_text(json.dumps(meta, indent=2) + "\n")
    else:
        calendar()
    if args.full or args.write:
        f.cases()
        print("coverage 270 months, 4 accounts, 6 pairs")
    else:
        print("calendar 24 observations per book, 270 steps")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, ValueError, ArithmeticError):
        sys.exit("STOP - проверьте разрешенный вход и календарь R219")

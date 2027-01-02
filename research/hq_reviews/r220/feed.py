"""Открытые сводки принятых опытов США без пересчета политики"""

from pathlib import Path
from hashlib import sha256
from functools import lru_cache
import csv, json
from decimal import Decimal as D

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
FILES = dict(
    paths="r215/acceptance/output/data.json",
    wait="r219/acceptance/output/data.json",
    year="r179/acceptance/output/year.json",
    stress="r210/acceptance/output/pairs.csv",
    budget="r210/acceptance/output/summary.csv",
    forecast="r214/acceptance/output/summary.csv",
)
INPUTS = tuple("research/hq_reviews/" + n for n in FILES.values())
BOOKS = ("H", "B", "M", "E")
PAIRS = ("B-M", "H-M", "B-H", "H-E", "B-E", "M-E")
WHOLE = ("B-M", "H-M", "B-H")
SPECS = {"STRICT": ("2019-06-28", 270, 205, 24), "FLAT": ("2021-12-31", 300, 235, 26)}
START = "1996-12-31"


def require(ok, why):
    if not ok:
        raise ValueError("STOP " + why)


@lru_cache(maxsize=1)
def _load():
    hashes = json.loads((HERE / "shared/identity.json").read_bytes())["sha256"]
    require(set(hashes) == set(INPUTS), "опись")
    inputs = {}
    for key, path in zip(FILES, INPUTS, strict=True):
        raw = (ROOT / path).read_bytes()
        require(sha256(raw).hexdigest() == hashes[path], key)
        if path.endswith(".csv"):
            inputs[key] = list(csv.DictReader(raw.decode("utf-8").splitlines()))
        else:
            inputs[key] = json.loads(raw)
    return inputs


def cases():
    from copy import deepcopy

    paths = _load()["paths"]["cases"]
    return tuple(dict(deepcopy(paths[k]), id=k, fee_bp=3) for k in SPECS)


def reference():
    from copy import deepcopy

    return {k: deepcopy(v) for k, v in _load().items() if k != "paths"}


def validate_path(c):
    end, n, ready, count = SPECS[c["id"]]
    require(
        (
            c["start"],
            c["end"],
            c["months"],
            c["ready"],
            c["cash"],
            c["fee_bp"],
            D(c["open_usd"]),
        )
        == (START, end, n, ready, 65, 3, D(100000)),
        "версия длинного счета",
    )
    require(
        set(c["books"]) == set(BOOKS) and set(c["pairs"]) == set(PAIRS), "состав пути"
    )
    for book in c["books"].values():
        pts = book["points"]
        dates = [z["date"] for z in pts]
        require(
            len(pts) == count
            and dates == sorted(set(dates))
            and dates[0] == START
            and dates[-1] == end,
            "отметки",
        )
        require(
            book["status"] == "OK"
            and D(pts[0]["nav_usd"]) == D(c["open_usd"])
            and D(pts[-1]["nav_usd"]) == D(book["nav_usd"]),
            "капитал",
        )
        require(
            all(D(z["nav_usd"]) > 0 for z in pts)
            and D(book["dd_pct"]) >= D(book["marks_dd_pct"]) - D("1e-8"),
            "просадка",
        )
    for p, r in c["pairs"].items():
        l, k = p.split("-")
        diff = D(c["books"][l]["nav_usd"]) - D(c["books"][k]["nav_usd"])
        require(
            abs(diff - D(r["delta_usd"])) < D("0.01")
            and abs(sum(map(D, r["components"].values())) - diff) < D("0.01"),
            "сумма по паре",
        )


def validate_context(paths, ref):
    strict, flat = paths
    require((strict["id"], flat["id"]) == ("STRICT", "FLAT"), "вложенные сроки")
    for k in BOOKS:
        left = strict["books"][k]["points"]
        right = flat["books"][k]["points"]
        require(
            left[:-1] == right[: len(left) - 1]
            and right[-3]["date"] == "2019-12-31"
            and right[-2]["date"] == "2020-12-31",
            "граница 2020",
        )
    wait, year = ref["wait"], ref["year"]
    require(
        wait["scope"] == "US_DEVELOPMENT_STRICT"
        and wait["months"] == 270
        and wait["forecast"] == "UNKNOWN"
        and set(wait["books"]) == set(BOOKS),
        "срок восстановления",
    )
    require(
        year["start"] == "2019-12-31"
        and year["end"] == "2020-12-30"
        and year["phase"] == "PLAN_CLOSE_3"
        and set(year["pairs"]) == set(WHOLE),
        "год целых акций",
    )
    for k in ("H", "B", "M"):
        b = year["books"][k]
        a = b["account"]
        ex = b["execution"]["all"]
        require(
            D(a["opening"]["nav_usd"]) == 100000
            and a["closing"]["date"] == year["end"]
            and b["plan"]["signals"] == 12
            and ex["submitted"] == ex["filled"] + ex["rejected"],
            "учет заявок",
        )
    for name, keys, n in (
        ("forecast", ("period", "weight", "group"), 27),
        ("stress", ("pair", "bp", "buffer_bp"), 135),
        ("budget", ("book", "bp"), 27),
    ):
        rows = ref[name]
        require(
            len(rows) == len({tuple(z[k] for k in keys) for z in rows}) == n,
            "строки " + name,
        )
    for z in ref["stress"]:
        amount = D(year["pairs"][z["pair"]]["change_usd"])
        require(D(z["delta"]) == amount * 1_000_000, "единица сдвига")
    for z in ref["forecast"]:
        require(
            (int(z["months"]), int(z["active"]))
            == {"STRICT": (270, 205), "ALL": (300, 235), "LATE": (30, 30)}[z["period"]],
            "выборка прогноза",
        )

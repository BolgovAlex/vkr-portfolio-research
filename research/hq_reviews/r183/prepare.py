"""Разовое извлечение из семи открытых выпусков для главы данных"""

from pathlib import Path
import sys
import csv
import io
from fractions import Fraction as Q

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import feed
from feed import require


def source(i, **where):
    with (HERE.parent / feed.INPUTS[i]).open(encoding="utf-8", newline="") as f:
        return [
            r
            for r in csv.DictReader(f, strict=True)
            if all(r[k] == v for k, v in where.items())
        ]


def build():
    wide = source(0)
    require(len(wide) == 600 and wide[0]["month"] == "1972-01", "Выпуск R119")
    frames = (
        [r for r in wide if "1997-01" <= r["month"] <= "2021-12"],
        source(1),
        source(2),
        source(3, mode="ALL"),
        source(4),
        source(5, sample="EARLY", mode="J16", minimum="36"),
        source(6, group="HBM"),
    )
    require(all(len(t) == 300 for t in frames), "Отбор дат")
    before = []
    after = []
    for w, d, y, p, i, j, r in zip(*frames, strict=True):
        day, end = w["signal"], w["end"]
        require(
            day
            == d["day"]
            == y["start"]
            == p["start"]
            == i["signal"]
            == j["signal"]
            == r["day"]
            and end == y["end"] == p["end"] == i["end"] == j["end"] == r["end"]
            and end[:7] == w["month"],
            "Разный календарь",
        )
        require(
            d["members"]
            == i["members"]
            == y["members"]
            == p["members"]
            == p["selected"]
            and d["start"] < d["end"] < day,
            "Граница предыстории",
        )
        require(j["both"] == r["ready"], "Допуск R130 и R181")
        before.append(
            dict(
                day=day,
                broad=w["full"],
                p60=w["p60"],
                members=d["members"],
                entered=d["entered"],
                exited=d["exited"],
                incomplete_entries=d["incomplete_entries_after"],
                core=i["core"],
                full=i["full"],
                candidates=i["candidates"],
                size=j["count"],
                common=j["common"],
                good=j["good"],
                hm=j["hm"],
                ready=j["both"],
                reason=r["reason"],
                strict_in=r["strict_in"],
            )
        )
        n = int(y["members"])
        missing = n - int(y["any"])
        exits = int(p["exit_unknown_all_versions_positions"])
        alpha = Q(p["equity_weight"])
        require(
            p["start_status"] == "OK"
            and alpha == Q(4, 5)
            and n * Q(p["unknown_all_versions"]) == missing * alpha
            and n * Q(p["exit_unknown_all_versions"]) == exits * alpha,
            "Состав и вес",
        )
        after.append(
            dict(
                day=day,
                end=end,
                strict=w["strict"],
                quoted=w["quoted"],
                strict60=w["strict60"],
                quoted60=w["quoted60"],
                exits=y["exits"],
                known=y["any"],
                missing=missing,
                missing_exit=exits,
                strict_out=r["strict_out"],
                covered=r["covered"],
                priced=r["priced"],
                transfer=r["transfer"],
                clear=r["clear"],
            )
        )
    return before, after


def table(rows, fields):
    buf = io.StringIO()
    w = csv.DictWriter(buf, fieldnames=fields, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return buf.getvalue().encode()


if __name__ == "__main__":
    data = build()
    for name, rows, fields in zip(
        ("signals", "outcomes"), data, (feed.SIGNAL, feed.OUTCOME), strict=True
    ):
        path = HERE / "shared" / (name + ".csv")
        content = table(rows, fields)
        if sys.argv[1:] == ["--write"]:
            with path.open("xb") as f:
                f.write(content)
        else:
            require(
                not sys.argv[1:] and content == path.read_bytes(), "Версия календаря"
            )
    print("calendar", feed.VERSION, len(feed.cases()), "пар из семи публикаций")

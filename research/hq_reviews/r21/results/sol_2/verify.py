"""Штатный и физически обрезанный повтор Sol 2 из закрепленного Git."""
import argparse
from collections import Counter
import csv
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
OLD = REPO / "research/hq_reviews/r20/results/sol_2/run.py"
PREFIX_END = "2020-01-31"
FINAL = "2020-02-03"
PRICE_AND_EVENT_DATES = {"calendar.csv": "date", "archive_fills.csv": "execution",
                         "expected_cost.csv": "execution", "all_events.csv": "date", "closes.csv": "date"}
INPUTS = {*PRICE_AND_EVENT_DATES, "marks.csv", "planned_dates.csv"}


def require(ok, message):
    if not ok:
        raise ValueError(message)


def python(module, *args, check=True, **kwargs):
    return subprocess.run([sys.executable, "-I", "-B", module, *args], check=check, **kwargs)


def read(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def compare_input(full, prefix):
    require({p.name for p in full.iterdir()} == {p.name for p in prefix.iterdir()} == INPUTS,
            "Состав двух папок входов")
    omitted = {}
    for name, field in PRICE_AND_EVENT_DATES.items():
        a, b = read(full / name), read(prefix / name)
        require(b == [row for row in a if row[field] <= PREFIX_END], f"Физический срез {name}")
        require(all(row[field] == FINAL for row in a if row[field] > PREFIX_END), f"Окно {name}")
        omitted[name] = len(a) - len(b)
    require(omitted == {"calendar.csv": 1, "archive_fills.csv": 37, "expected_cost.csv": 37,
                        "all_events.csv": 3, "closes.csv": 22}, f"100 исключенных строк: {omitted}")
    require((full / "marks.csv").read_bytes() == (prefix / "marks.csv").read_bytes(), "Оба сигнала известны")
    plans = read(prefix / "planned_dates.csv")
    require(all(row["origin"] <= PREFIX_END for row in plans) and
            any((row["origin"], row["scheduled_date"]) == ("2020-01-09", FINAL) for row in plans),
            "План 03.02 известен в префиксе по ex")
    print("PASS физически убраны 100 строк 03.02: дата, 37 исполнений, 37 комиссий, 3 перевода, 22 отметки Close",
          flush=True)


def compare_results(full, prefix):
    for name in ("state.csv", "holdings.csv", "open_rights.csv", "planned_open_rights.csv"):
        require((full / name).read_bytes() == (prefix / name).read_bytes(), f"Причинность {name}")
    daily = read(full / "expected_daily.csv")
    early = read(prefix / "expected_daily.csv")
    require(len(daily) == 69 and len(early) == 66 and early == [r for r in daily if r["date"] <= PREFIX_END],
            "Префикс 66 точных дневных строк")
    states = Counter(r["model"] for r in read(prefix / "state.csv"))
    rows = Counter((r["model"], r["signal"]) for r in read(prefix / "holdings.csv"))
    require(states == {"H": 2, "B": 2, "M": 2} and sum(rows.values()) == 106 and
            [rows[b, PREFIX_END] for b in ("H", "B", "M")] == [20, 18, 20], "Состояния и выходы")
    rights = read(prefix / "planned_open_rights.csv")
    require(len(rights) == 9 and sum(r["amount_usd"] == "0" for r in rights) == 4, "Девять открытых прав")
    print("PASS неизменны 6 состояний, 106 ключей выпусков, 66 дневных строк и 9 открытых прав", flush=True)


def verify_r20_rejects(prefix, dest):
    old = python(OLD, prefix, dest, check=False, capture_output=True, text=True)
    require(old.returncode != 0 and not (dest / "expected_daily.csv").exists(),
            "Устаревший 23-дневный загрузчик неожиданно принял префикс")
    why = json.loads((dest / "diagnostic.json").read_bytes())
    require(why == {"status": "UNKNOWN", "source": "calendar.csv", "key": {"date": FINAL},
                    "reason": "missing_required_session"}, "Нужен календарный отказ R20")
    print(f"UNKNOWN штатного R20 на 22 датах: {json.dumps(why, ensure_ascii=False)}", flush=True)


def verify_files(root, published):
    relative = lambda path: path.relative_to(root)
    files = sorted(relative(p) for p in root.rglob("*.csv"))
    wanted = sorted(p.relative_to(published) for p in published.rglob("*.csv"))
    require(files == wanted, "Состав файлов выпуска")
    for path in files:
        data = (root / path).read_bytes()
        require(data == (published / path).read_bytes(), f"Побайтный повтор {path}")
        print(f"PASS {path} {sha256(data).hexdigest()}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, help="Сохранить проверенный комплект в новую папку")
    args = parser.parse_args()
    try:
        with tempfile.TemporaryDirectory() as work:
            scratch = Path(work)
            full, prefix = scratch / "full_input", scratch / "prefix_input"
            if args.out:
                output = args.out
                require(not output.exists(), "Нужна новая папка результата")
            else:
                output = scratch / "reproduced"
            python(HERE / "prepare.py", "full", full)
            python(HERE / "prepare.py", "prefix", prefix)
            compare_input(full, prefix)
            python(HERE / "run.py", full, output)
            python(HERE / "run.py", prefix, output / "prefix")
            verify_r20_rejects(prefix, scratch / "r20_prefix")
            # Только после готовых выходов прочитать контрольные таблицы
            for source, dest in ((full, output), (prefix, output / "prefix")):
                python(HERE / "check.py", source, dest, "--proof", dest / "planned_open_rights.csv")
            compare_results(output, output / "prefix")
            if args.out is None:
                verify_files(output, HERE / "output")
    except (OSError, ValueError, KeyError, subprocess.CalledProcessError) as exc:
        print(f"STOP: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

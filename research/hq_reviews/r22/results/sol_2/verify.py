"""Подготовить первую попытку, сверить закрепленный выпуск или повторить его."""
import argparse
import csv
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[4]
HQ = REPO / "research/hq_reviews/r22"
R21 = REPO / "research/hq_reviews/r21"
PRIOR = R21 / "results/sol_2/output"
ASSIGNMENT = "c2643fa66bf20102c2f48ac7d2e881f3252ba2bf"
PREFIX, END = "2020-01-31", "2020-02-03"
ROLE = "sol_2"
DATE_COLUMNS = {"calendar.csv":"date", "packets.csv":"execution", "orders.csv":"execution",
                "fills.csv":"execution", "expected_cost.csv":"execution", "events.csv":"date", "closes.csv":"date"}
NAMES = {*DATE_COLUMNS, "marks.csv", "planned_dates.csv"}


ISOLATED_CLI = r"""
import os
from pathlib import Path
import runpy
import sys

script, input_name, output_name = sys.argv[1:]
input_dir, output_dir = Path(input_name).resolve(), Path(output_name).resolve()
names = set(p.name for p in input_dir.iterdir())
reads = set()

def allowed(event, args):
    if event == "open" and not isinstance(args[0], int):
        path = Path(os.fsdecode(args[0])).resolve()
        read = args[2] & os.O_ACCMODE != os.O_WRONLY
        if not read:
            if not path.is_relative_to(output_dir):
                raise PermissionError("write outside isolated output")
        elif path.parent == input_dir and path.name in names:
            reads.add(path.name)
        elif path.suffix not in (".py", ".pyc"):
            raise PermissionError("data read outside isolated input")
    elif event in ("subprocess.Popen", "os.system", "socket.connect"):
        raise PermissionError("external access during isolated calculation")

sys.argv = [script, input_name, output_name]
sys.addaudithook(allowed)
try:
    runpy.run_path(script, run_name="__main__")
finally:
    print("ISOLATED_READS", ",".join(sorted(reads)), flush=True)
"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def git(*args):
    return subprocess.check_output(["git", "-C", str(REPO), *args])


def numbered(path):
    with path.open(encoding="utf-8", newline="") as stream:
        r = csv.DictReader(stream, strict=True)
        return tuple(r.fieldnames), list(r)


def read(path):
    return numbered(path)[1]


def write(path, fields, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        w = csv.DictWriter(stream, fieldnames=fields, lineterminator="\n")
        w.writeheader()
        w.writerows(rows)


def sha(path):
    return sha256(path.read_bytes()).hexdigest()


def lock_inputs(include_controls=False):
    lock = json.loads((HERE / "inputs.json").read_bytes())
    require(lock["assignment_commit"] == ASSIGNMENT and lock["role"] == ROLE, "Опись назначения")
    for path, pin in {**lock["rules"], **lock["sources"]}.items():
        if path.endswith("/outputs.csv") and not include_controls:
            continue
        spec = f"{ASSIGNMENT}:{path}"
        require((pin["revision"], pin["path"]) == (ASSIGNMENT, path), f"Ревизия и путь {path}")
        require(git("rev-parse", spec).strip().decode() == pin["git_blob"], f"Git blob {path}")
        expected = git("show", spec)
        require(sha256(expected).hexdigest() == pin["sha256"] and (REPO / path).read_bytes() == expected,
                f"SHA-256 {path}")
    kit = {r["file"]:r["sha256"] for r in read(HQ / "kit.csv") if r["role"] == ROLE}
    require(kit == lock["kit"] and set(kit) == {f"{window}/{name}" for window in ("prefix","full") for name in NAMES},
            "18 входов роли в kit")
    return lock


def command(*args):
    return subprocess.run([sys.executable, "-I", "-B", *args], cwd=REPO, capture_output=True, text=True)


def validate_input(frozen, isolated, lock):
    require({p.name for p in isolated.iterdir()} == {p.name for p in frozen.iterdir()} == NAMES,
            "Девять входных файлов каждого окна")
    for mode, directory in (("prefix", isolated), ("full", frozen)):
        for path in directory.iterdir():
            require(sha(path) == lock["kit"][f"{mode}/{path.name}"], f"Вход изменен: {mode}/{path.name}")
    removed = {}
    for name, date_field in DATE_COLUMNS.items():
        whole, part = read(frozen / name), read(isolated / name)
        require(part == [row for row in whole if row[date_field] <= PREFIX], f"Физический срез {name}")
        require(all(row[date_field] == END for row in whole if row[date_field] > PREFIX), f"Границы {name}")
        removed[name] = len(whole) - len(part)
    for name in ("marks.csv", "planned_dates.csv"):
        require((frozen / name).read_bytes() == (isolated / name).read_bytes(), f"Метаданные сигнала {name}")
    return removed


def report(proc, replacements):
    def scrub(text):
        for old, new in replacements:
            text = text.replace(str(old), new)
        return text.strip()
    return dict(code=proc.returncode, stdout=scrub(proc.stdout), stderr=scrub(proc.stderr))


def run_first(destination, *, late_against=None):
    lock = lock_inputs()
    require(not destination.resolve().is_relative_to(REPO), "Первая попытка должна писать вне репозитория")
    destination.mkdir(parents=True)
    records = {"candidate_commit":git("rev-parse","HEAD").decode().strip(), "python":sys.version.split()[0]}
    try:
        with tempfile.TemporaryDirectory() as work, tempfile.TemporaryDirectory() as separate:
            temp, isolation = Path(work), Path(separate)
            kit = temp / "input"
            proc = command(HQ / "prepare.py", ROLE, kit)
            redact = ((REPO,"<repo>"), (temp,"<kit>"), (isolation,"<isolated>"), (destination,"<out>"))
            records["prepare"] = report(proc, redact)
            if proc.returncode == 0:
                isolated = isolation / "prefix"
                shutil.move(kit / "prefix", isolated)
                full = kit / "full"
                records["removed_from_prefix"] = validate_input(full, isolated, lock)
                attempts = {
                    "prefix": command("-c", ISOLATED_CLI, HERE / "run.py", isolated, destination / "prefix"),
                    "full": command(HERE / "run.py", full, destination / "full"),
                }
                records.update({name:report(a,redact) for name,a in attempts.items()})
                if attempts["prefix"].returncode == 0:
                    expected_line = "ISOLATED_READS " + ",".join(sorted(NAMES))
                    require(expected_line in attempts["prefix"].stdout.splitlines(), "Изоляция всех девяти CSV")
                if late_against is not None and all(a.returncode == 0 for a in attempts.values()):
                    late_probe(full, late_against, temp)
    except (OSError, ValueError, KeyError) as exc:
        text = str(exc).replace(str(REPO), "<repo>").replace(str(destination), "<out>")
        records["failure"] = {"status":"STOP", "reason":text}
    (destination / "attempt.json").write_text(json.dumps(records, ensure_ascii=False, indent=2)+"\n",
                                              encoding="utf-8")
    print(json.dumps(records, ensure_ascii=False))
    return "failure" not in records and all(records.get(x, {}).get("code") == 0 for x in ("prepare","prefix","full"))


def index(rows, fields):
    by_key = {}
    for row in rows:
        key = tuple(row[k] for k in fields)
        require(key not in by_key, f"Дубликат {key}")
        by_key[key] = row
    return by_key


def equal_table(source, destination, fields, numeric):
    left_header, left = numbered(source)
    right_header, right = numbered(destination)
    require(left_header == right_header, f"Заголовок {destination.name}")
    old, new = index(left, fields), index(right, fields)
    require(old.keys() == new.keys(), f"Ключи {destination.name}")
    for key in old:
        for col in left_header:
            a, b = old[key][col], new[key][col]
            require((Fraction(a) == Fraction(b) if col in numeric else a == b),
                    f"Значение {destination.name} {key} {col}")
    return len(new)


def check_rights(published, window, controls):
    sources = {"prefix":PRIOR/"prefix", "full":PRIOR}
    initial = read(sources[window] / "planned_open_rights.csv")
    key_fields = ("model","security_id","origin")
    staged = index(initial,key_fields)
    payments = index([r for r in read(R21 / "all_events.csv") if r["date"] > PREFIX and
                      r["date"] <= (PREFIX if window == "prefix" else END) and
                      r["type"]=="dividend_payment"], key_fields)
    expected_payments = 0 if window == "prefix" else 3
    require(len(payments) == expected_payments and payments.keys() <= staged.keys(), "Поздние переводы прав")
    for key, paid in payments.items():
        row = staged.pop(key)
        require(row["scheduled_date"] == paid["date"] and
                Fraction(row["amount_usd"]) == Fraction(paid["amount_usd"]), f"Переход права {key}")
    require(sum(Fraction(r["amount_usd"]) == 0 for r in payments.values()) == int(window == "full"),
            "Нулевой перевод")
    observed = index(read(published / "open_rights.csv"), key_fields)
    n = controls[f"{window}/rights/open_rights.csv"]["rows"]
    require(observed.keys() == staged.keys() and len(observed) == n, "Открытые права конца отрезка")
    for key,row in staged.items():
        require(row["scheduled_date"] == observed[key]["scheduled_date"] and
                Fraction(row["amount_usd"]) == Fraction(observed[key]["amount_usd"]), f"Срок и остаток {key}")
    return n


def compare(published):
    lock = lock_inputs(include_controls=True)
    controls = lock["controls_after_first_output"]
    for window in ("prefix","full"):
        observed = published / window
        require(not (observed / "diagnostic.json").exists(), f"Сохранена диагностика {window}")
        expected = PRIOR / "prefix" if window == "prefix" else PRIOR
        for name, keys, numeric in (
            ("expected_daily.csv",("book","date"),
             ("archive_settled_usd","archive_unsettled_usd","archive_rights_usd","archive_equity_usd","archive_nav_usd")),
            ("state.csv",("model","signal"),("nav_usd","settled_usd","unsettled_usd","rights_usd")),
            ("holdings.csv",("model","signal","security_id"),("held_shares","mark_usd")),
            ("planned_open_rights.csv",("model","signal","security_id","origin"),("amount_usd",)),
        ):
            ref = controls[f"{window}/plans.csv" if name == "planned_open_rights.csv" else f"{window}/ledger/{name}"]
            source = expected / name
            require(sha(source) == ref["sha256"], f"Эталон R21 {window}/{name}")
            count = equal_table(source, observed / name, keys, numeric)
            require(count == ref["rows"], f"Число строк {window}/{name}")
            print(f"PASS R21 {window}/{name} {count}")
        n = check_rights(observed, window, controls)
        print(f"PASS {window}/open_rights.csv {n}")
    for name in ("state.csv","holdings.csv","planned_open_rights.csv"):
        require((published/"prefix"/name).read_bytes() == (published/"full"/name).read_bytes(),
                f"Совпадение сигналов {name}")
    daily = read(published/"full/expected_daily.csv")
    require(read(published/"prefix/expected_daily.csv") == [r for r in daily if r["date"] <= PREFIX],
            "Первые 66 оценок")
    print("PASS 66 ранних оценок, шесть состояний и состав на обоих сигналах; 9 → 6 прав через 3 перевода")


def late_probe(full, published, temp):
    changed, out = temp / "changed", temp / "late"
    shutil.copytree(full, changed)
    target = changed / "fills.csv"
    header, rows = numbered(target)
    late = next(r for r in rows if r["model"] == "H" and r["execution"] == END and
                Fraction(r["archived_fill"]) != 0)
    late["archived_fill"] = "0"
    trade_key = tuple(late[k] for k in ("model","signal","execution","security_id"))
    write(target, header, rows)
    proc = command(HERE / "run.py", changed, out)
    require(proc.returncode != 0, "Подмена позднего исхода принята")
    diag = json.loads((out / "diagnostic.json").read_bytes())
    require(diag["status"] == "STOP" and any(r["reason"] == "conditional_fill_mismatch" and
            tuple(r["key"][k] for k in ("model","signal","execution","security_id")) == trade_key
            for r in diag["diagnostics"]), f"Диагностика позднего ключа: {diag}")
    for name in ("state.csv","holdings.csv","planned_open_rights.csv"):
        require((out/name).read_bytes() == (published/"prefix"/name).read_bytes(), f"Ранее состояние {name}")
    daily = read(out/"expected_daily.csv")
    require([r for r in daily if r["date"] <= PREFIX] == read(published/"prefix/expected_daily.csv"),
            "Все 66 ранних строк при поздней подмене")
    require({r["book"] for r in daily if r["date"] == END} == {"B","M"}, "Сохранены два независимых Close")
    print("STOP ожидаемой подмены только позднего исхода " + json.dumps(diag, ensure_ascii=False))


def repeat(published):
    with tempfile.TemporaryDirectory() as work:
        reproduced = Path(work) / "repeat"
        require(run_first(reproduced, late_against=published), "Повтор не принял исходный вход")
        compare(reproduced)
        for window in ("prefix","full"):
            src, dst = reproduced/window, published/window
            require({p.name for p in src.iterdir()} == {p.name for p in dst.iterdir()}, f"Состав {window}")
            for path in sorted(src.iterdir()):
                require(path.read_bytes() == (dst/path.name).read_bytes(), f"Побайтный повтор {window}/{path.name}")
                print(f"PASS повтор {window}/{path.name} {sha(path)}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("first","compare","repeat"))
    parser.add_argument("folder", type=Path)
    args = parser.parse_args()
    try:
        if args.mode == "first":
            return 0 if run_first(args.folder) else 1
        if args.mode == "compare":
            compare(args.folder)
        else:
            repeat(args.folder)
    except (OSError,ValueError,TypeError,KeyError,subprocess.CalledProcessError) as exc:
        print(f"STOP: {exc}",file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

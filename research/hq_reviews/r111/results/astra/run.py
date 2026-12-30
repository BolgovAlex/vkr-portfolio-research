"""R111 Astra. Статистика по закрепленным матрицам S03, отдельно для двух срезов"""

from collections import Counter
import csv
from datetime import date
from fractions import Fraction
import gzip
from hashlib import sha256
import importlib.util
import json
from pathlib import Path
from statistics import median
import sys


HERE = Path(__file__).resolve().parent
REVIEW = Path("research/hq_reviews/r111")
REVISION = "e4ef315845dd35e0022ed38513f1b0aadba83970"
DIGEST = "295c1f228a6bc65e705ebbd5a1869dec226223965f9ebcaf22e937b42ae44670"
GROUPS = ("FIRST", "LAST")
MODES = ("SYNC", "SHIFT", "SORT")
MASSES = (3, 6, 12)
N = 60
D = 16
PAIRS = D * (D - 1) // 2


def load(name):
    spec = importlib.util.spec_from_file_location(name, HERE / f"{name}.py")
    if spec is None or spec.loader is None:
        raise ImportError(name)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def checked(path, expected):
    if not path.is_file():
        raise ValueError(f"UNKNOWN {path.name}")
    data = path.read_bytes()
    if sha256(data).hexdigest() != expected:
        raise ValueError(f"STOP sha256/{path.name}")
    return data


def verify(root):
    manifest = checked(root / REVIEW / "astra.sha256", DIGEST)
    for line in manifest.decode("utf-8").splitlines():
        digest, name = line.split("  ", 1)
        checked(root / name, digest)


def frame(folder):
    with (folder / "frame/calendar.csv").open(encoding="utf-8", newline="") as file:
        dates = list(csv.DictReader(file))
    if [int(v["t"]) for v in dates] != list(range(300, 600)):
        raise ValueError("STOP calendar")
    statuses = Counter(v["status"] for v in dates)
    if statuses != {"READY": 175, "THIN": 27, "WARMUP": 61, "NO_PANEL": 37}:
        raise ValueError("STOP status coverage")
    calendar = {int(v["t"]): v for v in dates}
    ready = {t: v for t, v in calendar.items() if v["status"] == "READY"}
    signals = [date.fromisoformat(v["signal"]) for v in ready.values()]
    if signals != sorted(set(signals)):
        raise ValueError("STOP signal order")
    members = {(t, g): {} for t in ready for g in GROUPS}
    with (folder / "frame/members.csv").open(encoding="utf-8", newline="") as file:
        for v in csv.DictReader(file):
            key = int(v["t"]), v["group"]
            slot = int(v["slot"])
            if (key not in members or not 0 <= slot < D or not v["key"]
                    or slot in members[key]):
                raise ValueError("STOP member key")
            members[key][slot] = v["key"]
    for names in members.values():
        if len(set(names.values())) != D:
            raise ValueError("STOP member duplication or gap")
    for t, v in ready.items():
        overlap = set(members[t, "FIRST"].values()) & set(members[t, "LAST"].values())
        if len(overlap) != int(v["overlap"]):
            raise ValueError("STOP overlap")
    years = Counter(v["return_month"][:4] for v in ready.values())
    first, last = next(iter(ready.values())), next(reversed(ready.values()))
    info = dict(signals=len(calendar), statuses=dict(statuses), first_signal=first["signal"],
                last_signal=last["signal"], first_month=first["return_month"], last_month=last["return_month"],
                full_input_years=[int(y) for y, count in years.items() if count == 12],
                overlapping_dates=sum(int(v["overlap"]) > 0 for v in ready.values()))
    return calendar, members, info


def matrices(folder, members):
    """Проверить ключ и дату строки до преобразования ее столбцов в числа"""
    with gzip.open(folder / "shared/matrix.csv.gz", "rt", encoding="utf-8", newline="") as file:
        reader = csv.reader(file)
        if next(reader, []) != ["t", "group", "s", *(f"x{j}" for j in range(D))]:
            raise ValueError("STOP header")
        for t, group in members:
            matrix = []
            for s in range(t-N-1, t-1):
                row = next(reader, None)
                if row is None:
                    raise ValueError("UNKNOWN incomplete matrix")
                if len(row) != D+3 or row[:3] != [str(t), group, str(s)]:
                    raise ValueError("STOP matrix key, order or width")
                if any(not x for x in row[3:]):
                    raise ValueError("UNKNOWN missing observation")
                matrix.append([float(x) for x in row[3:]])
            yield t, group, matrix
        if next(reader, None) is not None:
            raise ValueError("STOP trailing rows")


def inspect(mod, matrix):
    variants = {mode: mod.scenario(matrix, mode) for mode in MODES}
    ordered = variants["SORT"]
    checks = {}
    for mode, variant in variants.items():
        preserved = sum(sorted(col) == sorted(orig)
                        for col, orig in zip(zip(*variant), zip(*matrix), strict=True))
        if preserved != D or len(variant) != N:
            raise ArithmeticError("STOP column multisets")
        checks[f"equal_{mode}"] = preserved
        checks[f"changed_rows_{mode}"] = sum(x != y for x, y in zip(variant, matrix, strict=True))
    if variants["SYNC"] != matrix:
        raise ArithmeticError("STOP chronology")
    restored = mod.transfer(matrix, ordered)
    if restored != matrix:
        raise ArithmeticError("STOP identity transfer")
    checks.update(recovered=sum(a == b for a, b in zip(restored, matrix, strict=True)),
                  columns_with_repeats=sum(len(set(col)) < N for col in zip(*matrix)))
    return variants, checks


def evaluate(mod, variants, k):
    exact = {}
    records = []
    cuts = set()
    for mode, data in variants.items():
        value = mod.tail(data, k)
        fraction, ties = mod.exact_tail(data, k)
        if type(value) is not float or value != float(fraction):
            raise ArithmeticError("STOP conversion")
        cuts.add(ties)
        records.append(dict(mode=mode, k=k, tail=value, ties=ties))
        exact[mode] = fraction

    if len(cuts) != 1:
        raise ArithmeticError("STOP boundary ties")
    sync, shift, upper = [exact[m] for m in MODES]
    ties = cuts.pop()
    nominal = Fraction(k, N)
    if max(sync, shift, nominal**2) > upper or upper > nominal or (upper < nominal) != (ties > 0):
        raise ArithmeticError("STOP attainable maximum")

    # Одна и та же перестановка применяется ко всем столбцам уже готовой матрицы
    reverse = variants["SYNC"][::-1]
    if mod.exact_tail(reverse, k) != (sync, ties):
        raise ArithmeticError("STOP common permutation")
    shifted_reverse, _ = mod.exact_tail(mod.scenario(reverse, "SHIFT"), k)
    return records, dict(k=k, sync=sync, shift=shift, sort=upper, independent=nominal**2,
                         gap=sync-shift, violation=int(sync < shift), equal=int(sync == shift),
                         ties=ties, shortfall=nominal-upper, reverse_sync=sync,
                         shift_after_reverse=shifted_reverse)


def distribution(series):
    return dict(mean=sum(series, Fraction()) / len(series), median=median(series),
                minimum=min(series), maximum=max(series))


def summarize(gaps):
    stats = []
    counts = []
    for group in GROUPS:
        for k in MASSES:
            rows = [r for r in gaps if r["group"] == group and r["k"] == k]
            size = len(rows)
            for name in ("sync", "shift", "sort", "gap"):
                stats.append(dict(group=group, k=k, metric=name.upper(), dates=size,
                                  **distribution([r[name] for r in rows])))
            low = min(rows, key=lambda x: x["gap"])
            violations = sum(v["violation"] for v in rows)
            counts.append(dict(group=group, k=k, dates=size, independent=rows[0]["independent"],
                               shift_lower=sum(v["shift"] < v["independent"] for v in rows),
                               shift_equal=sum(v["shift"] == v["independent"] for v in rows),
                               shift_higher=sum(v["shift"] > v["independent"] for v in rows),
                               above_sort=sum(v["sync"] > v["sort"] for v in rows),
                               below_shift=violations, below_share=Fraction(violations, size),
                               equal_shift=sum(v["equal"] for v in rows),
                               above_shift=sum(v["gap"] > 0 for v in rows),
                               below_independent=sum(v["sync"] < v["independent"] for v in rows),
                               split_dates=sum(v["ties"] > 0 for v in rows),
                               split_columns=sum(v["ties"] for v in rows),
                               worst_gap=low["gap"], worst_t=low["t"], worst_date=low["signal"],
                               shift_changed=sum(v["shift"] != v["shift_after_reverse"] for v in rows)))
    return stats, counts


def calculate(root):
    verify(root)
    folder = root / REVIEW
    mod = load("scenarios")
    calendar, members, info = frame(folder)
    tails, gaps, controls, example = [], [], [], []
    for t, group, matrix in matrices(folder, members):
        variants, checks = inspect(mod, matrix)
        controls.append(dict(t=t, group=group, **checks))
        for k in MASSES:
            records, metrics = evaluate(mod, variants, k)
            tails.extend(dict(t=t, group=group, **line) for line in records)
            gaps.append(dict(t=t, group=group, signal=calendar[t]["signal"], **metrics))
        if calendar[t]["signal"] == info["first_signal"]:
            mass, pairs, _ = mod.contributions(matrix, 6)
            for s, (a, b) in enumerate(zip(mass, pairs, strict=True), t-N-1):
                example.append(dict(t=t, group=group, s=s, source_signal=calendar[s]["signal"],
                                    end=calendar[s+1]["signal"], mass=a, joint=b,
                                    contribution=Fraction(b, N * PAIRS)))
    stats, counts = summarize(gaps)
    info.update(matrices=len(controls), checks=len(gaps),
                repeated_columns=sum(r["columns_with_repeats"] for r in controls),
                matched_rows=sum(r["recovered"] for r in controls))
    return dict(tails=tails, by_date=gaps, controls=controls, first_signal=example,
                distribution=stats, order=counts), info


def synthetic(mod):
    # Минимумы стоят в разных строках, но сдвиг второй колонки на 7 их совмещает
    separate = [[-0.4, 0.0], [0.0, 0.1], [0.1, 0.4], [0.4, -0.3]]
    ordered = mod.scenario(separate, "SORT")
    tied = [[-0.4, -0.3], [-0.4, 0.0], [0.1, 0.1], [0.4, 0.4]]
    stable = mod.transfer(tied, ordered)
    alternate = [r.copy() for r in stable]
    alternate[0][0], alternate[1][0] = alternate[1][0], alternate[0][0]
    constant = [[0.0, row[1]] for row in ordered]
    examples = {"SEPARATE": separate, "SHIFT": mod.scenario(separate, "SHIFT"),
                "SORT": ordered, "TIED_SOURCE": tied, "EARLY_FIRST": stable,
                "LATE_FIRST": alternate, "CONSTANT": constant}
    rows = []
    for name, matrix in examples.items():
        value, ties = mod.exact_tail(matrix, 1)
        rows.append(dict(example=name, k=1, tail=value, ties=ties,
                         same_marginals=int(mod.scenario(matrix, "SORT") == ordered),
                         matrix=json.dumps(matrix, separators=(",", ":"))))
    return rows


def encode(value):
    return float(value) if isinstance(value, Fraction) else value


def main(root, out):
    tables, info = calculate(root)
    tables["synthetic"] = synthetic(load("scenarios"))
    section = load("chapter").render(tables, info)
    summary = dict(role="astra", revision=REVISION, manifest_sha256=DIGEST,
                   runtime="CPython 3.13", source="S03 development price changes",
                   inputs=["frame/calendar.csv", "frame/members.csv", "shared/matrix.csv.gz"],
                   scope="DEVELOPMENT_ONLY", market_execution="UNKNOWN", total_holder_return="UNKNOWN",
                   historical_vintages="UNKNOWN", portfolio_run="STOP", training="STOP",
                   verified_broad_market_years=0, rows=N, columns=D, pairs=PAIRS,
                   denominator=N*PAIRS, units="fractions of one", k=list(MASSES),
                   common_permutation="reverse", identity_transfer="PASS",
                   distribution=tables["distribution"], order=tables["order"], **info)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        with (out / f"{name}.csv").open("w", encoding="utf-8", newline="") as file:
            writer = csv.DictWriter(file, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            for row in rows:
                writer.writerow({k: encode(v) for k, v in row.items()})
    text = json.dumps(summary, default=encode, allow_nan=False, sort_keys=True,
                      indent=2, ensure_ascii=False)
    (out / "summary.json").write_text(text + "\n", encoding="utf-8")
    (out / "section.md").write_text(section, encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("run.py ROOT NEW_OUTPUT")
    main(Path(sys.argv[1]), Path(sys.argv[2]))

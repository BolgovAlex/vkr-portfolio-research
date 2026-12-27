"""Сравнить сигнальные и следующие отметки в четырех шкалах R72"""

import argparse
import csv
import hashlib
import json
import sys
from collections import Counter
from datetime import date
from fractions import Fraction
from pathlib import Path
from typing import Any

ROLE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROLE))  # Локальные модули для запуска с -I

from adapter import process
from chapter import section
from study import MODES, bands, nearest_boundaries, observations


REVIEWS = Path("research/hq_reviews")
R71, R72 = (REVIEWS / name for name in ("r71", "r72"))
BASE = "c2162facf06821a7fe9de02d1195776b2c275dd9"
PRICE_FILE = R72 / "prices/prices.csv"
PHASES = ("signal", "execution")
PRICE_FIELDS = dict(zip(MODES, ("source_cents", "m0_cents", "m1_cents", "m2_cents"), strict=True))
START, END = "2019-12-31", "2020-12-30"


class Issue(ValueError):
    def __init__(self, status, key, reason):
        super().__init__(reason)
        self.status = status
        self.key = key


def require(condition, key, reason, status="STOP"):
    if not condition:
        raise Issue(status, key, reason)


def verify_inputs(root: Path) -> dict[str, str]:
    checked = {}
    for line in (ROLE / "inputs.sha256").read_text(encoding="utf-8").splitlines():
        expected, key = line.split(maxsplit=1)
        path = root / key
        require(path.is_file(), key, "закрепленный файл отсутствует", "UNKNOWN")
        observed = hashlib.sha256(path.read_bytes()).hexdigest()
        require(expected == observed, key, "SHA-256 отличается от закрепленной версии")
        checked[key] = observed
    return checked


def read_csv(root, relative, phases=None):
    with (root / relative).open(encoding="utf-8", newline="") as stream:
        return [row for row in csv.DictReader(stream) if phases is None or row["phase"] in phases]


def unique(rows, columns, label):
    result = {}
    for row in rows:
        key = tuple(row.get(field) for field in columns)
        require(all(key) and key not in result, label, f"пустой или повторный ключ {key}")
        result[key] = row
    return result


def iso_day(value):
    try:
        return date.fromisoformat(value).isoformat() == value
    except (ValueError, TypeError):
        return False


def calendar_and_keys(root):
    windows = unique(read_csv(root, R71 / "layout/windows.csv"), ("signal",), "windows")
    signals = sorted(key[0] for key in windows)
    require(len(signals) == 12 and signals[0] == START and windows[signals[-1],]["end"] == END,
            "windows", "нет полного календаря из 12 окон", "UNKNOWN")
    for i, signal in enumerate(signals):
        window = windows[signal,]
        end = signals[i+1] if i+1 < len(signals) else END
        require(all(map(iso_day, (signal, window["execution"], window["end"])))
                and signal < window["execution"] <= end == window["end"],
                f"windows/{signal}", "даты сигнала, исполнения или стыка расходятся")
    universe = unique(read_csv(root, R71 / "layout/universe.csv"), ("signal", "security_id"), "universe")
    marks = unique(read_csv(root, R71 / "layout/marks.csv"), ("signal", "security_id"), "marks")
    require(len(universe) == 490 and universe.keys() == marks.keys(), "layout", "ключи состава и отметок расходятся", "UNKNOWN")
    keys, admitted = {}, {}
    for (signal, sid), row in universe.items():
        label = f"{signal}/{sid}"
        require((signal,) in windows and row["active"] in ("0", "1"), label, "выпуск вне заданной сетки или неверная активность")
        mark = marks[signal, sid]
        execution = windows[signal,]["execution"]
        require((row["active"], row["ordinal"]) == (mark["active"], mark["ordinal"])
                and mark["next_session"] == execution and mark["nominal_mark_admitted"] in ("0", "1"),
                label, "несовместимые признаки или дата отметки")
        keys[signal, sid] = execution, row["active"] == "1"
        admitted[signal, sid] = mark["nominal_mark_admitted"] == "1"
    require(Counter(signal for (signal, _), (_, active) in keys.items() if active) == {s: 16 for s in signals},
            "universe", "нет 16 активных выпусков на каждом сигнале")
    return signals, windows, keys, admitted


def exact_scale(raw, key):
    try:
        s = Fraction(raw)
    except (ValueError, TypeError, ZeroDivisionError):
        raise Issue("STOP", key, "неверная дробь шкалы") from None
    require(s > 0, key, "шкала должна быть положительной")
    return s


def factor_grid(rows, windows):
    entries = unique(rows, ("regime", "date"), "scale")
    dates = sorted(day for mode, day in entries if mode == "0")
    require(len(dates) == 253 and (dates[0], dates[-1]) == (START, END), "scale", "неполный календарь", "UNKNOWN")
    require(set(entries) == {(m, d) for m in MODES[1:] for d in dates}, "scale", "разные сетки дат", "UNKNOWN")
    signal_dates = {key[0] for key in windows}
    executions = {row["execution"] for row in windows.values()}
    following = dict(zip(dates, dates[1:]))
    require(all(following.get(signal) == windows[signal,]["execution"] for signal in signal_dates),
            "scale", "исполнение не на следующей сессии")
    grid = {}
    for mode in MODES[1:]:
        for i, today in enumerate(dates):
            row = entries[mode, today]
            key = f"scale/{mode}/{today}"
            value = exact_scale(row["scale"], key)
            require(iso_day(today) and row["t"] == str(i) and (i != 0 or value == 1)
                    and row["signal"] == str(int(today in signal_dates))
                    and row["next_close"] == str(int(today in executions)), key, "дата, индекс или фаза шкалы расходятся")
            grid[mode, today] = value
    return grid


def positive_cents(value, key):
    require(isinstance(value, str) and value.isascii() and value.isdecimal() and int(value) > 0, key,
            "ожидается положительное целое число центов")
    return int(value)


def quote_index(rows, keys, admitted, scales):
    parsed = {}
    for (phase, signal, sid), row in unique(rows, ("phase", "signal", "security_id"), "prices").items():
        key = f"prices/{phase}/{signal}/{sid}"
        require(phase in PHASES and (signal, sid) in keys, key, "цена вне закрепленного набора")
        today = signal if phase == "signal" else keys[signal, sid][0]
        require(row["date"] == today and row["status"] in ("OK", "UNKNOWN"), key, "дата или статус цены расходится")
        known = row["status"] == "OK"
        if phase == "signal":
            require(known == admitted[signal, sid], key, "статус расходится с отметкой источника")
        if not known:
            require(all(row[field] == "" for field in PRICE_FIELDS.values()), key, "у UNKNOWN передано ценовое значение")
            parsed[phase, signal, sid] = dict.fromkeys(MODES)
            continue
        prices = {mode: positive_cents(row[field], f"{key}/{field}") for mode, field in PRICE_FIELDS.items()}
        require(all(prices[mode] == round(prices["source"] * scales[mode, today]) for mode in MODES[1:]),
                key, "цена расходится с однократным точным масштабированием")
        parsed[phase, signal, sid] = prices
    return parsed


def snapshot(rows, keys, admitted, scales, through):
    prefix = [row for row in rows if row["date"] <= through]
    scale_prefix = {key: value for key, value in scales.items() if key[1] <= through}
    return quote_index(prefix, keys, admitted, scale_prefix)


def band_request(book, signal, sid, mode):
    first = book.get(("signal", signal, sid), {}).get(mode)
    last = book.get(("execution", signal, sid), {}).get(mode)
    return process(dict(op="band", first=first, last=last))


def causal_checks(rows, signals, keys, admitted, scales, complete):
    checks = []
    for signal in signals[:2]:
        selected = sorted(sid for start, sid in keys if start == signal)
        execution = keys[signal, selected[0]][0]
        for phase, through in (("signal", signal), ("execution", execution)):
            view = snapshot(rows, keys, admitted, scales, through)
            poisoned = [row if row["date"] <= through else dict(row, status="TEST_UNREADABLE") for row in rows]
            altered = snapshot(poisoned, keys, admitted, scales, through)
            require(view == altered, f"prefix/{through}", "подмена хвоста изменила доступные отметки")
            for mode in MODES:
                answers = [band_request(view, signal, sid, mode) for sid in selected]
                matches = (all(answer["status"] == "UNKNOWN" for answer in answers) if phase == "signal"
                           else answers == [band_request(complete, signal, sid, mode) for sid in selected])
                require(matches, f"prefix/{through}/{mode}", "доступность цены на границе расходится с эталоном")
                checks.append(dict(
                    signal=signal, through=through, phase=phase, regime=mode, keys=len(selected),
                    comparable=sum(answer["status"] == "OK" for answer in answers),
                    unknown=sum(answer["status"] == "UNKNOWN" for answer in answers),
                    prefix_rows=len(view), agrees_with_reference=matches, unchanged_after_tail_replacement=True,
                ))
    return checks


def calculate(root: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    receipt: dict[str, Any] = dict(
        role="sol_1", base_revision=BASE, scope="US_M04_SIGNAL_EXECUTION_RELATIVE_PRICE",
        account_use="NOT_GRANTED", market_path_status="STOP", order_side_and_execution="UNKNOWN",
    )
    try:
        checked = verify_inputs(root)
        receipt["inputs_sha256"] = checked
        manifest_path = R72 / "prices/manifest.json"
        manifest = json.loads((root / manifest_path).read_text(encoding="utf-8"))
        require(manifest["sha256"]["prices.csv"] == checked[str(PRICE_FILE)] and manifest["account_runs"] == 0
                and manifest["account_use"] == "NOT_GRANTED", str(manifest_path), "не согласуется опись цен")
        signals, windows, keys, admitted = calendar_and_keys(root)
        scales = factor_grid(read_csv(root, R71 / "factors/scale.csv"), windows)
        rows = read_csv(root, PRICE_FILE, PHASES)
        prices = quote_index(rows, keys, admitted, scales)
        require(set(prices) == {(phase, *key) for phase in PHASES for key in keys},
                "prices", "неполные ключи сигнала и исполнения", "UNKNOWN")
        pair_rows = observations(keys, prices, scales)
        bands_rows = bands(pair_rows, signals)
        frontiers = nearest_boundaries(pair_rows)
        prefixes = causal_checks(rows, signals, keys, admitted, scales, prices)
    except Issue as error:
        return dict(receipt, status=error.status, issues=[dict(key=error.key, reason=str(error))]), {}
    missing = [{"signal": row["signal"], "security_id": row["security_id"], "phases": row["missing_phases"]}
               for row in pair_rows if row["regime"] == "source" and row["status"] == "UNKNOWN"]
    receipt.update(
        status="OK", issues=[], price_source_revision=manifest["base"], price_admission_revision=manifest["admission"],
        price_protocol_revision=manifest["protocol"], start=START, end=END, signals=len(signals),
        expected_pairs=len(keys), common_pairs=len(keys)-len(missing), unknown_keys=missing, prefix_checks=len(prefixes),
    )
    fake = dict(op="band", first=2_000, last=1_900, scope="SYNTHETIC_ONLY")
    return receipt, dict(
        bands=bands_rows, pairs=pair_rows, frontiers=frontiers, causality=prefixes,
        example=dict(request=fake, response=process(fake)),
    )


def scalar(value):
    return str(value) if isinstance(value, Fraction) else value


def write(destination: Path, receipt, output):
    destination.mkdir(parents=True, exist_ok=False)
    for name in ("bands", "pairs", "frontiers", "causality"):
        if rows := output.get(name):
            columns = list(dict.fromkeys(column for row in rows for column in row))
            with (destination / f"{name}.csv").open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                writer.writerows({key: scalar(value) for key, value in row.items()} for row in rows)
    objects = {"receipt": receipt}
    if "example" in output:
        objects["example"] = output["example"]
    for name, value in objects.items():
        (destination / f"{name}.json").write_text(
            json.dumps(value, default=scalar, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8"
        )
    (destination / "section.md").write_text(section(receipt, output), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    receipt, output = calculate(args.root)
    write(args.destination, receipt, output)
    return 0 if receipt["status"] == "OK" else 1


if __name__ == "__main__":
    raise SystemExit(main())

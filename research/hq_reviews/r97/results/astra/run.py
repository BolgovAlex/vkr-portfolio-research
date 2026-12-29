"""Статическая сборка Astra только из четырех закрепленных учебных контролей"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from astra_cells import Issue, check_envelope, need
from astra_probes import book
from astra_section import section

BASE = "f62772e1ec45a7e602487dc694c29220471c9a5c"
FOLDER = "research/hq_reviews/r97"
PIN = "d62e1becc15bc33785cac05cd99554351ab8c9939b0fc9d815d1917f07a0db53"


def checked(root, path, digest):
    try:
        data = (root/path).read_bytes()
    except FileNotFoundError:
        raise Issue(path, "Нет файла из описи", "UNKNOWN") from None
    need(sha256(data).hexdigest() == digest, path, "Не совпадает SHA-256")
    return data


def inputs(root):
    manifest = checked(root, FOLDER+"/astra.sha256", PIN).decode("utf-8")
    return {path: digest for digest, path in (line.split() for line in manifest.splitlines())}


def collect(root):
    results = {"lots": [], "signals": [], "crossings": [], "books": []}
    failures = []
    try:
        pins = inputs(root)
    except Issue as exc:
        return results, [exc.answer]
    for year in ("2019", "2021"):
        for model in ("H", "B"):
            name = f"{FOLDER}/shared/{year}_{model}.json"
            try:
                path = json.loads(checked(root, name, pins[name]))
                scope = check_envelope(path)
                need(scope == (year, model, year+"-12-31"), name, "Не совпала привязка")
                one = book(path, scope)
            except Issue as exc:
                failures.append(dict(year=year, model=model, **exc.answer))
                continue
            for key, rows in one.items():
                results[key].extend(rows)
    return results, failures


def report(tables, failures) -> dict:
    books = tables["books"]
    status = "STOP" if any(r["status"] == "STOP" for r in failures) else "UNKNOWN" if failures else "OK"
    crossings = tables["crossings"]
    return dict(
        role="astra", status=status, synthetic=True, base=BASE, manifest_sha256=PIN,
        scope="R93_STATIC", failures=failures, books=books,
        counts=dict(signals=len(tables["signals"]), cap_keys=len(tables["lots"]),
                    structural_zeros=sum(b["structural_zeros"] for b in books),
                    exits=sum(b["exits"] for b in books),
                    later_signals=sum(b["tested"] for b in books),
                    first_loss_keys=len(crossings),
                    frozen_misses_at_first_loss=sum(
                        r["fixed_a_target"] != r["cross_target"] for r in crossings),
                    fixed_over=sum(b["fixed_over"] for b in books),
                    fixed_under=sum(b["fixed_under"] for b in books),
                    reference_sensitive_signals=sum(b["sensitive_signals"] for b in books)),
        changed_path="UNKNOWN", market_run="STOP", annual_risk="UNKNOWN",
        limits=["Учебные сигналы ZZ на гранях R93, денежные единицы микро-USD",
                "Изолированные пороги при сохранении позиций и отметок",
                "Измененный путь и наблюдаемый лаг до смены лота определяет штаб после сборки"])


def run(root, out):
    tables, failures = collect(root)
    result = report(tables, failures)
    out.mkdir(parents=True, exist_ok=False)
    for name, rows in tables.items():
        if rows:
            with (out/(name+".csv")).open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
                writer.writeheader()
                writer.writerows(rows)
    (out/"summary.json").write_text(json.dumps(result, indent=2, ensure_ascii=False,
                                                sort_keys=True)+"\n", encoding="utf-8")
    text = section(tables, result) if not failures else (
        f"## {result['status']}\n\nСводный вывод при неполном наборе контролей не выдается\n\n"
        "[Состояние входов и причины](summary.json)\n")
    (out/"section.md").write_text(text, encoding="utf-8")
    return result


if __name__ == "__main__":
    print(run(Path(sys.argv[1]), Path(sys.argv[2]))["status"])

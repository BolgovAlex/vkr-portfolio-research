"""Подготовить контрольную задачу Марковица и проверить кассовый порог"""

import argparse
from decimal import Decimal
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[4]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from research.hq_reviews.r59.results.sol_1.adapter import issue_response, process
from research.hq_reviews.r59.results.sol_1.solver.account import Refusal, require
from research.hq_reviews.r59.results.sol_1.solver.proof import load_problem
from research.hq_reviews.r59.results.sol_1.solver.wire import PLAN, RUNTIME, csv_bytes, hash_bytes, json_bytes
from research.hq_reviews.r60.results.sol_1.example import (
    BASE_PRICE, CAP, HOLD, KEY, analytical_result, full_buy_reserve, packet_at, proof_for, stage_request, threshold_study,
)


BASE = "420c1d52d0cd59f5416fecd43e2ba38f07df8ae9"
R60 = "research/hq_reviews/r60"
R59 = "research/hq_reviews/r59"
R59_ROLE = f"{R59}/results/sol_1"
R58_PORTFOLIO = "research/hq_reviews/r58/results/sol_1/adapter.py"
R60_PINS, R59_PINS = f"{R60}/kit.sha256", f"{R59}/kit.sha256"
PIN_ROOTS = {
    R60_PINS: "5adf8404e565e898d5f4661719dd5a2906860c5203a051e88c5cd72f59f376bf",
    R59_PINS: "c8cc6a6221f42f938a44846f5f8c404b6372ae31af18eed5d28e8332f999f9e2",
}


def source_bytes(path):
    source = ROOT / path
    require(source.is_file(), (path,), "закрепленный файл отсутствует", "UNKNOWN")
    require(source.resolve() == source, (path,), "ссылка вместо закрепленного файла")
    return source.read_bytes()


def versioned_sources():
    manifests = {}
    for path, digest in PIN_ROOTS.items():
        raw = source_bytes(path)
        require(hash_bytes(raw) == digest, (path,), "отличается опись")
        entries = [line.split("  ", 1) for line in raw.decode("utf-8").splitlines()]
        by_path = {name: h for h, name in entries}
        require(len(by_path) == len(entries), (path,), "повтор файла")
        manifests[path] = by_path
    pins = dict(PIN_ROOTS)
    needed = [
        (R59_PINS, R58_PORTFOLIO), (R59_PINS, f"{R59}/CONTRACT.md"), (R60_PINS, f"{R60}/CONTRACT.md"),
        (R60_PINS, f"{R60}/HQ_REVIEW_R60.md"), (R60_PINS, f"{R59_ROLE}/adapter.py"),
        (R60_PINS, f"{R59_ROLE}/solver/verify.py"),
        *((R60_PINS, f"{R59_ROLE}/{name}") for name in RUNTIME),
    ]
    for manifest, path in needed:
        digest = manifests[manifest].get(path)
        require(digest is not None and hash_bytes(source_bytes(path)) == digest, (path,), "отличается версия входа")
        pins[path] = digest
    return pins


def check_staged(work, request, expected, staged):
    files = staged["files"]
    actual = {file.relative_to(work).as_posix() for file in work.rglob("*") if file.is_file()}
    require(actual == {*files, PLAN}, (*KEY, "stage"), "другой набор файлов задачи")
    for name, digest in files.items():
        path = work / name
        require(path.resolve() == work.resolve() / name and hash_bytes(path.read_bytes()) == digest,
                (*KEY, name), "отличается упакованный файл")
    forecast = json.loads((work / "forecast.json").read_bytes())
    plan = json.loads((work / PLAN).read_bytes())
    require(forecast == request["forecast"] and plan["files"] == files and plan["matrix_sha256"] == request["matrix_sha256"]
            and plan["argv"] == staged["argv"] and plan["cwd"] == staged["cwd"] == ".",
            (*KEY, "stage"), "упакован другой прогноз, другая опись или команда")
    account, cases = load_problem(work)
    require(analytical_result(account, cases, request["matrix_sha256"]) == expected, (*KEY, "stage"),
            "упакованная задача расходится с аналитическим эталоном")
    return hash_bytes((work / PLAN).read_bytes())


def decimal_text(value, digits):
    return format(value, f",.{digits}f").replace(",", " ").replace(".", ",")


def thesis_section(expected, rows):
    proof = expected["mathematical_check"]
    target, held = expected["targets"][CAP]["shares"], expected["targets"][HOLD]["shares"]
    free_hold = proof["hold_without_fee"]["shares"]
    continuous = proof["continuous_cap_shares"]
    continuous_text = decimal_text(Decimal(continuous.numerator) / Decimal(continuous.denominator), 6)
    table = []
    for row in rows:
        table.append("| " + " | ".join((
            decimal_text(Decimal(row["price_cents"]).scaleb(-2), 2),
            decimal_text(Decimal(row["cash_micro"]).scaleb(-6), 6),
            str(row["cap_target"]), str(row["cap_sent"]),
            decimal_text(Decimal(row["reserve_micro"]).scaleb(-6), 6),
        )) + " |")
    body = "\n".join(table)
    return f"""## Как комиссия и кассовый резерв меняют количество акций

В искусственном примере портфеля Марковица комиссия удерживает один выпуск ровно на {held} акциях. При нулевой комиссии его непрерывному оптимуму соответствовали бы {free_hold} акций. У другого выпуска действует потолок доли, его непрерывное количество при отметке 25 USD составляет {continuous_text} акции. После округления вниз цель равна {target} акциям. Кассовый резерв может уменьшить заявку еще на одну акцию

Результат получен аналитически на 60 сценариях и 16 активных выпусках. Для каждого выпуска есть симметричная пара отклонений, остальные координаты остаются средними. Ковариация диагональна и положительно определена, поэтому функция выигрыша строго вогнута. У выпуска на потолке положителен множитель ограничения. У удерживаемого выпуска выгода от малой покупки лежит внутри интервала, который создает комиссия с оборота. В примере обе интерполяции и оба представления текущих долей дают одни и те же целые

| Отметка, USD | Свободная касса, USD | Цель, акций | Заявка, акций | Резерв, USD |
|---:|---:|---:|---:|---:|
{body}

При отметке 25 USD лимит покупки равен 26,25 USD. Резерв под 63 акции с комиссией равен 1 654,246125 USD. Нехватка одной миллионной доллара сокращает заявку до 62. На обеих сторонах денежного порога целевая доля соответствует 63 акциям после округления. При кассе ровно на пороге и отметке 25,01 USD целевое количество сохраняется. Более высокий лимит повышает резерв на акцию и сокращает заявку до 62

Доказательство относится к искусственному портфелю с одной покупкой и прежним правилом денежной отсечки по лимиту. Таблица описывает допустимый размер заявки. Исполнение и результат на рынке требуют отдельной проверки
"""


def write_json(output, name, value):
    (output / name).write_bytes(json_bytes(value))


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args(argv)
    if args.root.resolve() != ROOT:
        parser.error("укажите корень репозитория этого расчета")
    out = args.output
    out.mkdir(parents=True, exist_ok=False)
    receipt = dict(base_revision=BASE, scope="SYNTHETIC_ONLY", annual_slots=72, annual_authorization="NOT_GRANTED",
                   search_calls=0, submission="STOP", real_execution="UNKNOWN", annual_result="UNKNOWN")
    try:
        pins = versioned_sources()
        request = stage_request()
        expected = proof_for(request)
        write_json(out, "M.json", request)
        write_json(out, "M_expected.json", expected)
        write_json(out, "input_versions.json", dict(base_revision=BASE, python="CPython 3.13", sha256=pins,
                                                   request_sha256=hash_bytes(json_bytes(request))))
        work = out / "staged_M"
        stage = process(request, work)
        stage_result = dict(stage=stage, work="staged_M")
        write_json(out, "stage.json", stage_result)
        if stage["status"] != "OK":
            write_json(out, "receipt.json", dict(**receipt, status=stage["status"], issues=stage["issues"]))
            return 2 if stage["status"] == "STOP" else 3
        plan_hash = check_staged(work, request, expected, stage)
        verification = process({**request, "op": "verify"}, work)
        write_json(out, "verify_without_result.json", verification)
        require(verification["status"] == "UNKNOWN" and verification["issues"][0]["key"].endswith("certificates.json")
                and not (work / "evidence").exists(), (*KEY, "verify"), "отсутствие результата не остановило проверку")
        write_json(out, "stage.json", {**stage_result, "analytical_match": True, "plan_sha256": plan_hash})

        packet_request, packet = packet_at(BASE_PRICE, full_buy_reserve() - 1, expected["targets"])
        rows, condition = threshold_study()
        base = rows[0]
        cap_value = condition["cap_value_micro"]
        submitted_at_mark = base["cap_sent"] * BASE_PRICE * 10_000
        condition["continuous_to_integer_at_mark_micro"] = cap_value - base["cap_target"] * BASE_PRICE * 10_000
        condition["integer_to_submitted_at_mark_micro"] = (base["cap_target"] - base["cap_sent"]) * BASE_PRICE * 10_000
        condition["continuous_to_submitted_at_mark_micro"] = cap_value - submitted_at_mark
        write_json(out, "packet_request.json", packet_request)
        write_json(out, "packet_expected.json", packet)
        write_json(out, "threshold_condition.json", condition)
        columns = tuple(base)
        (out / "thresholds.csv").write_bytes(csv_bytes(columns, ([r[col] for col in columns] for r in rows)))
        (out / "section.md").write_text(thesis_section(expected, rows), encoding="utf-8")
        write_json(out, "receipt.json", dict(**receipt, status="OK", staged="OK", verified="UNKNOWN",
                                            mathematical_check="PROVED", analytical_representations=4,
                                            packet="OK_SYNTHETIC_ONLY"))
    except Refusal as error:
        write_json(out, "receipt.json", {**receipt, **issue_response(error)})
        return 2 if error.issue["status"] == "STOP" else 3
    return 0


if __name__ == "__main__":
    sys.exit(main())

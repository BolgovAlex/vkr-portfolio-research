"""Статическая сверка матриц и воспроизводимые вымышленные пробы R81"""

from argparse import ArgumentParser
import csv
from copy import deepcopy
from fractions import Fraction
from hashlib import sha256
import json
from math import gcd
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from typing import Any


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from adapter import COMMON, ROUND, YEARS, process, r58, r59_account, scenarios


REVISION = "d887d4f0f6c96e9dda334298c8bf450bb206435c"
ROUND_PATH = Path("research/hq_reviews/r81")
MATRIX_FIELDS = ("year", "signal", "interpolation", "sha256", "expected_sha256",
                 "rank", "leading_signs", "positive_definite", "status", "reason")


def exact_rank(rows):
    basis = {}
    for row in rows:
        values = list(row)
        for column in range(len(values)):
            value = values[column]
            if not value:
                continue
            if column not in basis:
                basis[column] = values
                break
            pivot = basis[column]
            values = [pivot[column] * left - value * right for left, right in zip(values, pivot, strict=True)]
            divisor = gcd(*values)
            if divisor > 1:
                values = [item // divisor for item in values]
    return len(basis)


def leading_signs(gram):
    work = [row.copy() for row in gram]
    width = len(work)
    signs, previous = [], 1
    for j in range(width):
        pivot = work[j][j]
        signs.append((pivot > 0) - (pivot < 0))
        if not pivot:
            # При зависимости ведущих столбцов каждый больший ведущий блок тоже вырожден
            return signs + [0] * (width - j - 1)
        for row in range(j + 1, width):
            for col in range(row, width):
                numerator = work[row][col] * pivot - work[row][j] * work[j][col]
                value, remainder = divmod(numerator, previous)
                if remainder:
                    raise ArithmeticError("нецелое деление в точном вычислении миноров")
                work[row][col] = work[col][row] = value
        previous = pivot
    return signs


def covariance_diagnostics(matrix):
    ratios = [[value.as_integer_ratio() for value in row] for row in matrix]
    denominator = max(q for row in ratios for _, q in row)
    scaled = [[p * (denominator // q) for p, q in row] for row in ratios]
    anchor, *others = scaled
    rank = exact_rank([tuple(a - b for a, b in zip(row, anchor, strict=True)) for row in others])
    columns = list(zip(*scaled, strict=True))
    count, sums = len(scaled), [sum(col) for col in columns]
    gram = [[count * sum(a * b for a, b in zip(left, right, strict=True)) - sums[i] * sums[j]
             for j, right in enumerate(columns)] for i, left in enumerate(columns)]
    signs = leading_signs(gram)
    if any(sign < 0 for sign in signs) or (rank == len(columns)) != all(signs):
        raise ArithmeticError("ранг и ведущие миноры ковариации расходятся")
    return rank, signs


def forecast_hashes(forecast):
    _, matrices = scenarios.build(forecast, forecast["signal"], forecast["ids"])
    return {name: r59_account.matrix_hash(matrix) for name, matrix in matrices.items()}


def audit_signal(year, signal, record):
    base = {name: "" for name in MATRIX_FIELDS} | {"year": year, "signal": signal}
    if record is None:
        return [dict(base, interpolation=name, status="UNKNOWN", reason="нет снимка history")
                for name in r59_account.INTERPOLATIONS]
    try:
        forecast = record["forecast"]
        if set(forecast["forecasts"]) != {"history"}:
            raise ValueError("ожидается только history")
        _, matrices = scenarios.build(forecast, signal, forecast["ids"])
        hashes = record["matrix_sha256"]
        if not isinstance(hashes, dict):
            raise ValueError("ожидается опись матриц")
    except (KeyError, TypeError, ValueError) as error:
        return [dict(base, interpolation=name, status="STOP", reason=str(error))
                for name in r59_account.INTERPOLATIONS]

    report = []
    for name in r59_account.INTERPOLATIONS:
        expected = hashes.get(name)
        actual = r59_account.matrix_hash(matrices[name])
        row = dict(base, interpolation=name, sha256=actual, expected_sha256=expected or "")
        if expected != actual:
            status = "UNKNOWN" if expected is None else "STOP"
            reason = "нет закрепленного SHA-256" if expected is None else "SHA-256 не совпадает"
            report.append(dict(row, status=status, reason=reason))
        else:
            rank, signs = covariance_diagnostics(matrices[name])
            report.append(dict(row, rank=rank, leading_signs=" ".join(map(str, signs)),
                               positive_definite=rank == scenarios.NAMES, status="OK"))
    return report


def json_input(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("повтор ключа JSON")
        return result

    def finite_only(value):
        raise ValueError("неконечное число JSON: " + value)

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=finite_only)


def checked_inputs(root):
    manifest = root / ROUND_PATH / "sol_1.sha256"
    raw = manifest.read_bytes()
    for line in raw.decode().splitlines():
        expected, relative = line.split(maxsplit=1)
        actual = sha256((root / relative).read_bytes()).hexdigest()
        if expected != actual:
            raise ValueError("SHA-256 не совпадает: " + relative)
    return sha256(raw).hexdigest()


def static_audit(data):
    with (data / "schedule.csv").open(newline="", encoding="utf-8") as stream:
        dates = list(csv.DictReader(stream))
    report = []
    for year in YEARS:
        signals = [row["signal"] for row in dates if row["year"] == year]
        snapshots = json_input(data / f"signals_{year}.json")
        if len(signals) != 12 or len(set(signals)) != 12 or set(signals) != snapshots.keys():
            raise ValueError("не совпали 12 ключей сигналов старта " + year)
        for signal in signals:
            report.extend(audit_signal(year, signal, snapshots[signal].get("history")))
    return report


def decision_request(case, model, op="prepare") -> dict[str, Any]:
    if case["label"] != "SYNTHETIC":
        raise ValueError("нужен вымышленный пример")
    signal = case["signal"]
    request: dict[str, Any] = dict(op=op, model=model, year=case["year"], date=signal, signal=signal, synthetic=True,
                                  account=dict(case["account"], model=model), active=case["document"]["ids"],
                                  marks_cents=case["marks_cents"], next_session=case["date"])
    if op == "packet":
        request["targets"] = case["targets"]
    return request


def task_request(request, prepared, document):
    forecast = dict(document, forecasts={"history": document["forecasts"]["history"]})
    common = {key: request[key] for key in COMMON}
    wire = {key: prepared[key] for key in ("state", "holdings", "quotes")}
    return dict(common, op="stage", **wire, forecast=forecast, matrix_sha256=forecast_hashes(forecast))


def reserves(request, response):
    positions, target = request["account"]["stock"], request["targets"]
    before = 0
    for sid, row in target.items():
        increase = max(row["shares"] - positions.get(sid, 0), 0)
        price = request["marks_cents"][sid]
        before += increase * (105 * price // 100) * (10_000 + r58.FEE_BP)
    cash = request["account"]["cash_micro"]
    factor = min(Fraction(cash, before), 1) if before else Fraction(1)
    return dict(cash_micro=cash, before_micro=before, factor=str(factor), after_micro=response["reserve_micro"],
                remaining_micro=cash - response["reserve_micro"])


def record_example(examples, case, model, request, work=None):
    result = process(request, work)
    if result["status"] != "OK":
        raise ValueError(str(result))
    examples.append(dict(case=case, model=model, op=request["op"], request=request, response=result))
    return result


def example_runs(cases):
    examples, refused, amounts = [], [], []
    with TemporaryDirectory(prefix="r81-sol1-") as directory:
        for i, case in enumerate(cases, start=1):
            for model in r58.MODELS:
                prepare = decision_request(case, model)
                prepared = record_example(examples, i, model, prepare)
                if model == "M":
                    stage = task_request(prepare, prepared, case["document"])
                    work = Path(directory) / f"case{i}"
                    record_example(examples, i, model, stage, work)
                    verify = dict(stage, op="verify")
                    refused.append(dict(case=i, model=model, probe="missing_proof", request=verify,
                                        response=process(verify, work)))

                packet = decision_request(case, model, "packet")
                result = record_example(examples, i, model, packet)
                amounts.append(dict(case=i, model=model, **reserves(packet, result)))
                if i == 2:
                    sold = next(row for row in result["orders"] if row["required_exit"])
                    for name, operation in (("substituted_mark", prepare), ("substituted_signal", prepare),
                                            ("unconfirmed_target", packet), ("pending_sale", packet)):
                        request = deepcopy(operation)
                        if name == "substituted_mark":
                            sid = request["active"][0]
                            request["marks_cents"][sid] += 1
                        elif name == "substituted_signal":
                            request["date"] = request["next_session"]
                        elif name == "unconfirmed_target":
                            del request["targets"][request["active"][0]]
                        else:
                            account = request["account"]
                            account["unsettled"] = [dict(security_id=sold["security_id"], origin="2019-01-30",
                                                         release="2019-02-04", amount_micro=20_000_000)]
                            account["nav_micro"] += 20_000_000
                        response = process(request)
                        if name == "pending_sale":
                            if response != result:
                                raise ValueError("выручка в ожидании расчета изменила пакет")
                            amounts[-1]["pending_probe_micro"] = request["account"]["unsettled"][0]["amount_micro"]
                            amounts[-1]["reserve_with_pending_micro"] = response["reserve_micro"]
                        else:
                            refused.append(dict(case=i, model=model, probe=name, request=request, response=response))
    expected = {"missing_proof": "UNKNOWN", "substituted_mark": "STOP",
                "substituted_signal": "STOP", "unconfirmed_target": "UNKNOWN"}
    for row in refused:
        if row["response"]["status"] != expected[row["probe"]]:
            raise ValueError("неожиданный статус отрицательной пробы " + row["probe"])
    return examples, refused, amounts


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def summary(rows, examples, refused, amounts, input_hash):
    years = {}
    for year in YEARS:
        year_rows = [row for row in rows if row["year"] == year]
        years[year] = dict(signals=len({row["signal"] for row in year_rows}), matrices=len(year_rows),
                           sha_matches=sum(row["status"] == "OK" for row in year_rows),
                           positive_definite=sum(row["positive_definite"] is True for row in year_rows),
                           positive_leading_minors=sum(row["leading_signs"].split().count("1") for row in year_rows),
                           ranks=sorted({row["rank"] for row in year_rows if row["status"] == "OK"}))
    return dict(input_revision=REVISION, inputs_manifest_sha256=input_hash,
                status="STOP" if any(row["status"] == "STOP" for row in rows) else
                "UNKNOWN" if any(row["status"] == "UNKNOWN" for row in rows) else "OK",
                years=years, successful_examples=len(examples), negative_probes=len(refused),
                negative_statuses={status: sum(row["response"]["status"] == status for row in refused)
                                   for status in ("STOP", "UNKNOWN")},
                cash_reserve=amounts, optimizer_calls=0, market_orders=0,
                live_run={"status": "STOP", "issues": [{"key": "admission", "reason": "торговый прогон вне допуска R81"}]},
                realized_value={"status": "UNKNOWN", "issues": [{"key": "annual_results", "reason": "годовые счета не построены"}]})


def section(result):
    table = "\n".join(
        f'| {year} | {row["signals"]} | {row["sha_matches"]} из {row["matrices"]} | '
        f'{", ".join(map(str, row["ranks"]))} | {row["positive_definite"]} |'
        for year, row in result["years"].items()
    )
    matches = sum(row["sha_matches"] for row in result["years"].values())
    positive = sum(row["positive_definite"] for row in result["years"].values())
    examples = []
    for row in result["cash_reserve"]:
        if row["model"] != "M":
            continue
        values = [r58.usd(row[field]).replace(".", ",") for field in
                  ("cash_micro", "before_micro", "after_micro", "remaining_micro")]
        examples.append(f'| {row["case"]} | ' + " | ".join(values) + " |")
    reserves_table = "\n".join(examples)
    return f"""# Передача задачи Марковица между годовыми стартами США

Для каждого из трех независимых стартов проверены 12 сигналов и две версии интерполяции прогноза history. Каждая матрица содержит 60 строк по 16 выпусков в порядке прогноза. SHA-256 вычислен от 960 чисел binary64 в порядке строк и столбцов с младшим байтом первым. Совпало {matches} хешей, положительная определенность установлена для {positive} матриц

| Старт | Сигналы | Совпадения SHA-256 | Ранг разностей строк | Положительно определенные ковариации |
| --- | ---: | ---: | ---: | ---: |
{table}

Для точной проверки каждое уже округленное число binary64 записано как целое $z$ с общим положительным знаменателем $D$. Ранг вычислен после вычитания первой строки из всех остальных. При весе $1/60$ ковариация имеет числитель $G_{{ij}}=60\\sum_k z_{{ki}}z_{{kj}}-(\\sum_k z_{{ki}})(\\sum_k z_{{kj}})$ и общий знаменатель $(60D)^2$. Деление на него сохраняет знаки ведущих миноров. В [таблице матриц](matrices.csv) ранг и знаки получены отдельно целочисленной арифметикой

Для любой ненулевой разности весов $x$ величина $x^T\\Sigma x$ положительна, когда сценарные изменения корзины $x$ не одинаковы во всех строках. Ранг 16 устанавливает это для каждой ненулевой разности. Поэтому при положительном коэффициенте штрафа за риск квадратичная часть непрерывной целевой функции строго вогнута по 16 весам. Утверждение о единственности непрерывного максимума требует выпуклой области в этих переменных и существования максимума. На сетке целых лотов возможна ничья даже у строго вогнутой цели. Например, $-(q-1/2)^2$ дает одинаковое значение при допустимых $q=0$ и $q=1$. Сверка также сохраняет штатный порядок выпусков сигнала 31.08.2021 с отмеченной заменой. Пригодность исходного отбора этой бумаги остается UNKNOWN

## Из сигнальной отметки в резерв

В двух вымышленных примерах H, B и M получают одинаковые ручные цели. На сигнале учитываются только отметки текущего закрытия. Резерв по покупке одной акции равен цене лимита в центах, умноженной на 10 003 в миллионных USD. Сумма по всем положительным изменениям определяет общий множитель $\\min(1,C/R)$ для свободной кассы $C$ и резерва до отсечки $R$. После умножения каждую покупку округляют вниз отдельно

| Пример | Свободная касса, USD | Резерв до отсечки, USD | Резерв после отсечки, USD | Остаток свободной кассы, USD |
| ---: | ---: | ---: | ---: | ---: |
{reserves_table}

Во втором примере при отметке 10 USD лимит покупки равен 10,50 USD. Резерв на 10 дополнительных акций составляет 105,0315 USD, поэтому из 100 USD кассы можно зарезервировать 9 акций на 94,52835 USD. Обязательная продажа 10 акций выбывшего выпуска идет в пакете целиком с лимитом 9,50 USD. Старое право на 2 USD и добавленная в проверке выручка к расчету 20 USD входят в NAV соответствующего состояния, а резервируемые 9 акций и сумма резерва совпадают. При пропуске подтверждения цели пакет получает UNKNOWN, при противоречии даты или отметки получает STOP

Для Марковица подготовка записывает исходные файлы задачи и SHA-256 программы R59. Без свидетельства verify возвращает UNKNOWN. Эта проверка подтверждает воспроизводимость входов и передачу вымышленных счетов. Рыночные результаты, годовой риск и эффект целочисленного выбора остаются UNKNOWN. Торговый запуск по допуску R81 остается STOP
"""


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    input_hash = checked_inputs(root)
    if root / ROUND_PATH != ROUND:
        checked_inputs(ROUND.parents[2])
    data = root / ROUND_PATH / "shared"
    rows = static_audit(data)
    examples, refused, amounts = example_runs(json_input(data / "artificial.json"))
    result = summary(rows, examples, refused, amounts, input_hash)

    args.output.mkdir()
    with (args.output / "matrices.csv").open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, MATRIX_FIELDS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    write_json(args.output / "examples.json", examples)
    write_json(args.output / "refusals.json", refused)
    write_json(args.output / "summary.json", result)
    (args.output / "section.md").write_text(section(result), encoding="utf-8")
    print(f'{result["status"]}: {len(rows)} матрицы, {len(examples)} примеров, {len(refused)} отрицательных проб')


if __name__ == "__main__":
    main()

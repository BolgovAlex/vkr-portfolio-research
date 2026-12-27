"""Воспроизвести 24 датированных среза и отдельные искусственные пробы"""

from argparse import ArgumentParser
from collections import Counter
import csv
from decimal import Decimal
from hashlib import sha256
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from experiments import BOUNDARY_FIELDS, INTERVAL_FIELDS, experiments
from feed import ROOT, SCENARIOS_PATH, select


REVISION = "3ef03c929f25bba6b6d9b71f33d5ae7b8db5fbd5"
ROUND = Path("research/hq_reviews/r83")
R82 = ROUND.parent / "r82"
R81 = ROUND.parent / "r81"
YEARS = ("2019", "2021")
SLICE_FIELDS = ("year", "signal", "date", "stream", "active_sha256", "payload_sha256")
FEED_CHECK_FIELDS = ("year", "signal", "date", "cut_status", "reordered_status", "bad_key_status",
                     "key", "reason", "future_signals_removed")


def canonical_json(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":")).encode("utf-8")


def hash_json(value):
    return sha256(canonical_json(value)).hexdigest()


def read_json(path):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError(f"{path.name}: повтор ключа JSON")
        return result

    def finite_only(value):
        raise ValueError(f"{path.name}: неконечное число {value}")

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=finite_only)


def verified_inputs(root):
    manifest = (root / ROUND / "sol_1.sha256").read_bytes()
    declared = {Path(path): digest for digest, path in (line.split(maxsplit=1) for line in manifest.decode().splitlines())}
    paths = [R82 / "shared/schedule.csv", R82 / "shared/calendar.csv",
             R82 / "results/sol_1/adapter.py", R82 / "results/sol_1/dependencies.sha256",
             SCENARIOS_PATH.relative_to(ROOT)]
    for year in YEARS:
        paths.extend((R81 / "shared" / f"signals_{year}.json", R82 / "shared" / f"synthetic_{year}.json"))
    for path in paths:
        actual = sha256((root / path).read_bytes()).hexdigest()
        if actual != declared.get(path):
            raise ValueError(f"{path}: SHA-256 не совпадает с описью R83")
    return sha256(manifest).hexdigest()


def select_query(window, path):
    signal = window["signal"]
    snapshot = read_json(path).get(signal, {}).get("history")
    active = snapshot["forecast"]["ids"] if snapshot is not None else []
    return dict(year=window["year"], signal=signal, date=signal, active=active, schedule=window,
                model="M", snapshot=snapshot)


def record_slice(response):
    return dict(year=response["year"], signal=response["signal"], date=response["date"], stream="M",
                active_sha256=hash_json(response["active"]), payload_sha256=hash_json(response["payload"]))


def static_report(root):
    with (root / R82 / "shared/schedule.csv").open(newline="", encoding="utf-8") as stream:
        windows = sorted(csv.DictReader(stream), key=lambda row: (row["year"], row["signal"]))
    if Counter(row["year"] for row in windows) != dict.fromkeys(YEARS, 12):
        raise ValueError("ожидаются по 12 окон двух стартов")

    slices, checks, queries = [], [], []
    with TemporaryDirectory(prefix="r83-sol1-cut-") as directory:
        for window in windows:
            year, signal = window["year"], window["signal"]
            path = root / R81 / "shared" / f"signals_{year}.json"
            query = select_query(window, path)
            out = select(query)
            if out["status"] != "OK":
                raise ValueError(out["issues"])
            slices.append(record_slice(out))
            queries.append(query)

            full = read_json(path)
            cutoff = {date: row for date, row in full.items() if date <= signal}
            cut_path = Path(directory) / f"{year}-{signal}.json"
            cut_path.write_bytes(canonical_json(cutoff))
            cut_result = select(select_query(window, cut_path))
            if cut_result != out:
                raise ValueError(f"{year}/{signal}: будущий снимок изменяет доступную выдачу")
            wrong = select(dict(query, date=window["next_session"]))
            if wrong["status"] != "STOP" or set(wrong) != {"status", "issues"}:
                raise ValueError(f"{year}/{signal}: ошибка ключа не остановила выдачу")
            issue = wrong["issues"][0]
            checks.append(dict(year=year, signal=signal, date=signal, cut_status=cut_result["status"],
                               bad_key_status=wrong["status"], key=issue["key"], reason=issue["reason"],
                               future_signals_removed=len(full) - len(cutoff)))
    for query, want, check in zip(reversed(queries), reversed(slices), reversed(checks), strict=True):
        response = select(query)
        if response["status"] != "OK" or record_slice(response) != want:
            raise ValueError(f"{query['year']}/{query['signal']}: порядок вызовов меняет выдачу")
        check["reordered_status"] = response["status"]
    return slices, checks


def csv_output(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def json_output(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def usd(micro):
    return f"{Decimal(micro) / 1_000_000:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def section(result, intervals):
    cash = result["cash_experiment"]
    example = cash["comparison"]
    at_close = example["close_payment_excluded"]
    wrong = example["close_payment_wrongly_spendable"]
    manual = example["target_a_plus_one"]
    reserve_effect = wrong["reserve_micro"] - at_close["reserve_micro"]
    reserve_share = format(Decimal(reserve_effect) / 100_000_000_000, "f").replace(".", ",")
    grid = []
    for row in intervals:
        upper = "без верхней границы" if row["high_micro"] is None else usd(row["high_micro"])
        grid.append(f'| {usd(row["low_micro"])} | {upper} | {row["buy_a"]} | {row["buy_b"]} | '
                    f'{-row["sale"]} | {usd(row["reserve_micro"])} |')
    table = "\n".join(grid)

    return f"""# Потребность в отметке и дискретная граница подач Марковица

На стартах 2019 и 2021 годов подтверждены 24 снимка history. Для каждого совпали SHA-256 обеих матриц. При физическом удалении будущих снимков и при обратном порядке вызовов выдача совпала на всех 24 датах. Подстановка даты следующей сессии вместо даты сигнала дает STOP. Для 31.08.2021 снимок с исправленным составом относится к сигналу после закрытия. [Хеши срезов](slices.csv) и [проверки границы](feed_checks.csv)

На шаге prepare нужна отметка каждого активного выпуска, даже если его количество пока равно нулю. Пока цель неизвестна, активный выпуск может стать покупкой. После подтвержденной нулевой цели для бумаги без остатка шаг packet проходит и без отметки, поскольку по ней нет изменения. Если цель покупки положительна, отметка нужна для лимита и резерва. Удерживаемой бумаге вне активного набора нужна согласованная отметка для оценки остатка и нижнего лимита вынужденного выхода. При нулевой позиции вне набора наличие этой отметки не меняет ни prepare, ни packet. [Парные пробы с полем и без поля](boundaries.csv)

При известном отказе выйти из позиции на первом закрытии нового окна две акции остаются в счете. В вымышленном старте 2021 закрытие 26.02 подтверждено и остается границей счета. Подготовка решения 26.02 получает STOP из-за прежнего отказа, даже если бумага снова входит в активный набор. Пропущенное подтверждение выхода дает UNKNOWN, подтвержденная полная продажа снимает эту причину. Для задачи M отсутствие свидетельства также возвращает UNKNOWN. [Входящие состояния пробы](exit_evidence.json)

## Когда меняется пакет при росте доступной кассы

В вымышленном окне цели покупки равны четырем акциям A и шести акциям B. Их отметки составляют 10,01 и 12,34 USD. Покупные лимиты равны 1 051 и 1 295 центам. С комиссией 3 б.п. резерв на одну акцию равен {usd(cash["unit_a_micro"])} и {usd(cash["unit_b_micro"])} USD. Две акции выбывшей бумаги подаются на продажу во всех интервалах. Резерв финансирует только доступная касса, сумма этой продажи в нее не входит

Пусть $R=\\sum_i q_i u_i$ есть полный резерв в миллионных USD, где $q_i$ обозначает исходное количество покупки, а $u_i$ резерв на одну акцию. При свободной кассе $C$ подается $\\lfloor q_i\\min(1,C/R)\\rfloor$. При $k$ от 1 до $q_i$ количество впервые достигает $k$ на целой сетке при $C=\\lceil kR/q_i\\rceil$. Объединение этих порогов дает все девять интервалов неизменности пакета. В каждом пороге проверены сам порог и обе соседние суммы на одну миллионную USD

| Касса от, USD | Касса по, USD включительно | Купить A | Купить B | Продать | Резерв, USD |
| ---: | ---: | ---: | ---: | ---: | ---: |
{table}

При кассе {usd(cash["illustrative_available_micro"])} USD до следующего изменения достаточно {usd(cash["min_addition_micro"])} USD. На пороге {usd(cash["simultaneous_change_micro"])} USD одновременно добавляется по одной акции A и B. Полная подача впервые сохраняется при {usd(cash["reserve_full_micro"])} USD. [Точные интервалы в миллионных USD](cash_intervals.csv)

В дату сигнала одна миллионная USD, начисленная на закрытии, остается правом в оценке решения. При доступных {usd(at_close["cash_micro"])} USD пакет содержит {at_close["buy_a"]} акцию A и {at_close["buy_b"]} акции B. Ошибочное включение этой суммы в кассу при том же NAV дает {wrong["buy_a"]} и {wrong["buy_b"]} акции. Зарезервированная сумма увеличивается на {usd(reserve_effect)} USD, или {reserve_share} начального капитала 100 000 USD. Если сохранить правильную кассу и вручную поднять цель A с четырех до пяти, получаются {manual["buy_a"]} и {manual["buy_b"]} акции с резервом {usd(manual["reserve_micro"])} USD. Здесь меняется и полный знаменатель отсечки, поэтому B остается на прежнем количестве. [Расчет подмены доступности и цели](summary.json)

Границы относятся к вымышленной подаче при фиксированных целях. Торговый прогон остается STOP, годовые оценки и преимущество политики остаются UNKNOWN
"""


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    input_digest = verified_inputs(root)
    slices, checks = static_report(root)
    fixtures = [read_json(root / R82 / "shared" / f"synthetic_{year}.json") for year in YEARS]
    boundaries, intervals, cash, exits = experiments(fixtures)
    result = dict(input_revision=REVISION, declared_input_manifest_sha256=input_digest, role="sol_1",
                  feed=dict(slices=len(slices), verified_matrices=2 * len(slices), physical_truncations=len(checks),
                            inverse_order_matches=len(checks), wrong_key_stops=len(checks)),
                  boundary_statuses=dict(Counter(row["status"] for row in boundaries)),
                  intervals=len(intervals), cash_experiment=cash,
                  optimizer_calls=0, market_paths=0, market_run=dict(status="STOP", reason="допуск ограничен подготовкой"),
                  annual_results=dict(status="UNKNOWN", reason="годовые траектории не открыты"))

    args.output.mkdir()
    csv_output(args.output / "slices.csv", SLICE_FIELDS, slices)
    csv_output(args.output / "feed_checks.csv", FEED_CHECK_FIELDS, checks)
    csv_output(args.output / "boundaries.csv", BOUNDARY_FIELDS, boundaries)
    csv_output(args.output / "cash_intervals.csv", INTERVAL_FIELDS, intervals)
    json_output(args.output / "exit_evidence.json", exits)
    json_output(args.output / "summary.json", result)
    (args.output / "section.md").write_text(section(result, intervals), encoding="utf-8")
    print(f'{len(slices)} среза, {len(boundaries)} строк проверок, {len(intervals)} интервалов кассы')


if __name__ == "__main__":
    main()

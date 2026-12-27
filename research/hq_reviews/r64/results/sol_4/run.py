"""Повтор независимых искусственных проверок и статического расчета лимитов"""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BASE = "2e694e492278696b17703e91caca26b151fa272e"
CYCLE = "research/hq_reviews/r64"
KIT_SHA256 = "aa3e728bc8e93e7f58886e1ccff03bb8e202eb8230b19faf7a8d88e5dc0daa8e"
SIGNALS = f"{CYCLE}/panel/signals.csv"
NEXT_CLOSES = f"{CYCLE}/panel/next.csv"
R58 = "research/hq_reviews/r58"
CALENDAR = "research/hq_reviews/r25/inputs/sessions.csv"


def pinned_inputs(repo):
    sources = []
    data = {}

    def fetch(path, digest):
        try:
            payload = (repo / path).read_bytes()
        except OSError as error:
            raise FileNotFoundError(path) from error
        if sha256(payload).hexdigest() != digest:
            raise ValueError(f"{path}/PINNED_HASH_MISMATCH")
        sources.append({"path": path, "sha256": digest})
        data[path] = payload

    def pins(path):
        return {key: sha for sha, key in (line.split(maxsplit=1) for line in data[path].decode().splitlines())}

    root_kit = f"{CYCLE}/kit.sha256"
    fetch(root_kit, KIT_SHA256)
    current = pins(root_kit)
    for path in (f"{CYCLE}/practice.py", SIGNALS, NEXT_CLOSES):
        fetch(path, current[path])
    for number in range(63, 58, -1):
        path = f"research/hq_reviews/r{number}/kit.sha256"
        fetch(path, current[path])
        current = pins(path)
    for role in ("sol_2", "sol_3", "sol_4"):
        path = f"{R58}/results/{role}/adapter.py"
        fetch(path, current[path])
    manifest = f"{R58}/inputs/manifest.csv"
    fetch(manifest, current[manifest])
    calendar_pin = {row["path"]: row["sha256"] for row in csv.DictReader(data[manifest].decode().splitlines())}
    fetch(CALENDAR, calendar_pin[CALENDAR])
    return sources, data


def csv_rows(data, path):
    return list(csv.DictReader(data[path].decode("utf-8").splitlines()))


def calendar_issues(observations, sessions):
    first_dates = {}
    for row in sessions:
        first_dates.setdefault(row["signal"], row["date"])
    confirmed = {}
    issues = []
    for row in observations:
        if row["side"] == "buy" and row["status"] == "OK":
            signal, day, issue = (row[field] for field in ("signal", "date", "security_id"))
            confirmed[signal] = confirmed.get(signal, 0) + 1
            if first_dates.get(signal) != day:
                issues.append({"key": f"{signal}/{day}/{issue}", "reason": "NOT_THE_FIRST_SESSION_AFTER_SIGNAL"})
    complete = len(first_dates) == 12 and first_dates.keys() == confirmed.keys() and set(confirmed.values()) == {16}
    if not complete:
        issues.append({"key": "panel", "reason": "INCOMPLETE_TWELVE_BY_SIXTEEN_COVERAGE"})
    return issues


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if rows:
        fields = list(dict.fromkeys(field for row in rows for field in row))
        with path.open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=fields, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def display(value, places=2):
    ratio = Fraction(value)
    decimal = Decimal(ratio.numerator) / Decimal(ratio.denominator)
    return f"{decimal:,.{places}f}".replace(",", " ").replace(".", ",")


def percent(value):
    return display(100 * Fraction(value))


def manuscript(buffered, selected, exercise):
    by_side = selected["summary"]["by_direction"]
    count = buffered["summary"]["known_pairs"]
    table = []
    for step in (0, 100, 200, 500):
        buy, sell = (by_side[side][str(step)] for side in ("buy", "sell"))
        table.append(
            f'| {step} | {buy["inside_count"]} / {count} | {display(buy["bias_bp"])} | '
            f'{sell["inside_count"]} / {count} | {display(sell["bias_bp"])} |'
        )
    table = "\n".join(table)
    buy_100, buy_500 = (by_side["buy"][key] for key in ("100", "500"))
    sell_100, sell_500 = (by_side["sell"][key] for key in ("100", "500"))
    observations = buffered["observations"]
    max_buy, max_sell = (max((row for row in observations if row["side"] == side), key=lambda row: row["min_buffer_bp"])
                         for side in ("buy", "sell"))
    leaders = {}
    for side in ("buy", "sell"):
        relevant = [row for row in selected["rows"]["selection_by_issuer.csv"] if
                    row["side"] == side and row["buffer_bp"] == 500]
        leaders[side] = max(relevant, key=lambda row: Fraction(row["bias_contribution_bp"]))
    sold, _, paid, released, _ = exercise["ledger"]
    return f"""## Как лимит меняет наблюдаемое изменение цены

На данных разработки США сопоставлены сигнальная отметка и первое следующее закрытие для {count} пар выпуска и даты, по 16 на каждом из 12 сигналов. Для покупки неблагоприятное движение измеряется как 10 000 × (P - M) / M, для продажи знак обращается. M - отметка сигнала, P - следующее закрытие, обе цены в центах. Отрицательное значение означает благоприятное движение

При буфере b в целых базисных пунктах лимит покупки равен M(1 + b/10 000) с округлением вниз, лимит продажи M(1 - b/10 000) с округлением вверх. Поскольку P измерено целыми центами, граница совпадает с округлением неблагоприятного движения вверх до целого б.п., с нижним пределом 0. Наибольший минимальный буфер покупки составил {max_buy["min_buffer_bp"]} б.п. для {max_buy["security_id"]} на сигнале {max_buy["signal"]}. При буферах {max_buy["preceding_buffer_bp"]} и {max_buy["min_buffer_bp"]} б.п. его лимит равен {max_buy["preceding_limit_cents"]} и {max_buy["limit_at_min_cents"]} центов при закрытии {max_buy["close_cents"]}. Для продажи максимум составил {max_sell["min_buffer_bp"]} б.п. по {max_sell["security_id"]} на сигнале {max_sell["signal"]}. При соседних шагах лимит снижается с {max_sell["preceding_limit_cents"]} до {max_sell["limit_at_min_cents"]} центов при закрытии {max_sell["close_cents"]}

| Буфер, б.п. | Покупка, допущено / всего | Смещение среднего, б.п. | Продажа, допущено / всего | Смещение среднего, б.п. |
| ---: | ---: | ---: | ---: | ---: |
{table}

Смещение в таблице равно разности среднего неблагоприятного движения по всем известным парам и среднего только по ценам внутри лимита. Оно точно равно доле отсеченных наблюдений, умноженной на разницу средних отсеченной и оставшейся частей. При 100 б.п. среднее по покупкам меняется с {display(buy_100["mean_all_bp"])} до {display(buy_100["mean_inside_bp"])} б.п., а по продажам с {display(sell_100["mean_all_bp"])} до {display(sell_100["mean_inside_bp"])} б.п. Поэтому среднее по оставшимся ценам способно показать благоприятное движение даже при неблагоприятном среднем по всем парам

При 500 б.п. исключаются {buy_500["excluded_adverse_count"]} из {buy_500["adverse_count"]} неблагоприятных движений для покупок и {sell_500["excluded_adverse_count"]} из {sell_500["adverse_count"]} для продаж. Это {percent(buy_500["adverse_count_excluded_share"])}% и {percent(sell_500["adverse_count_excluded_share"])}% случаев, которым соответствует {percent(buy_500["adverse_magnitude_excluded_share"])}% и {percent(sell_500["adverse_magnitude_excluded_share"])}% суммарной неблагоприятной величины. Вклад выпуска равен сумме превышений его исключенных движений над средним внутри лимита, деленной на число известных пар. Крупнейшие вклады при 500 б.п. дали {leaders["buy"]["security_id"]} у покупок и {leaders["sell"]["security_id"]} у продаж, соответственно {display(leaders["buy"]["bias_contribution_bp"])} и {display(leaders["sell"]["bias_contribution_bp"])} б.п.

При исключении одного сигнала смещение на покупках для 500 б.п. меняется от {display(buy_500["loo_min_bias_bp"])} до {display(buy_500["loo_max_bias_bp"])} б.п. Без сигнала 28.02.2020 исчезают все 11 отсеченных движений покупок. На продажах смещение сохраняется во всех 12 проверках, от {display(sell_500["loo_min_bias_bp"])} до {display(sell_500["loo_max_bias_bp"])} б.п. Показатели относятся к равновзвешенным парам дат и выпусков. Они описывают изменение между двумя закрытиями и отбор по лимиту. Объем, место заявки в очереди и проскальзывание на аукционе остаются неизвестными. [Рисунок по допуску и смещению](figure.svg)

## Проверка денежного учета на вымышленных ценах

Выход из десяти ранее купленных акций создает требование по чистой выручке в размере {display(Fraction(sold["unsettled_micro"], 1_000_000), 4)} USD. Право на {display(Fraction(sold["earned_micro"], 1_000_000))} USD начисляется на количество до сделки, в том числе если лимит отклоняет весь выход. При исполненном выходе выплата переходит в деньги {paid["date"]}, а выручка освобождается отдельно {released["date"]}. [Модельные проводки](synthetic_cash.csv)
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    operational = {
        "base_sha": BASE, "strict_transition_2020_03_02": "STOP",
        "prior_conditional_path": {"status": "STOP", "key": "H/2020-04-30"},
        "new_market_run": "NOT_GRANTED",
        "real_execution": "UNKNOWN", "observed_slippage": "UNKNOWN", "real_e_c_performance": "UNKNOWN",
    }
    try:
        sources, data = pinned_inputs(repo)
    except (FileNotFoundError, KeyError, ValueError) as error:
        status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
        write_json(out / "status.json", {**operational, "status": status, "issues": [{"key": "pins", "reason": str(error)}]})
        return 2

    from panel_buffers import buffer_panel
    from selection import selection_analysis, selection_svg
    from synthetic import run_examples

    buffered = buffer_panel(csv_rows(data, SIGNALS), csv_rows(data, NEXT_CLOSES))
    selected = selection_analysis(buffered["observations"])
    calendar = calendar_issues(buffered["observations"], csv_rows(data, CALENDAR))
    issues = [*buffered["issues"], *selected["issues"], *calendar]
    if "STOP" in (buffered["status"], selected["status"]) or any(
        item["reason"] == "NOT_THE_FIRST_SESSION_AFTER_SIGNAL" for item in calendar
    ):
        status = "STOP"
    elif issues or "UNKNOWN" in (buffered["status"], selected["status"]):
        status = "UNKNOWN"
    else:
        status = "OK"

    try:
        exercise = run_examples()
    except ValueError as error:
        exercise = None
        status = "STOP"
        issues.append({"key": "practice", "reason": str(error)})
    write_json(out / "status.json", {
        **operational, "status": status, "issues": issues, "static_panel": buffered["summary"],
        "selection": selected["summary"], "synthetic_status": "OK" if exercise is not None else "STOP",
    })
    for name, rows in {**buffered["rows"], **selected["rows"], "input_versions.csv": sources}.items():
        write_csv(out / name, rows)
    if exercise is not None:
        write_json(out / "example.json", exercise["cases"]["exit_at_limit"])
        write_json(out / "synthetic_cases.json", exercise)
        write_csv(out / "synthetic_cash.csv", exercise["ledger"])
    if status != "OK" or exercise is None:
        return 2
    (out / "figure.svg").write_text(selection_svg(selected), encoding="utf-8")
    (out / "section.md").write_text(manuscript(buffered, selected, exercise), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())

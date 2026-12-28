"""Воспроизвести доказательства Марковица и авторские границы подачи R84"""

from argparse import ArgumentParser
from collections import Counter
import csv
from decimal import Decimal
from fractions import Fraction as F
from hashlib import sha256
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from decision import ROUND, START_NAV, YEARS
from experiments import cash_experiment, covered_states, different_targets_same_packet, refusal_experiment


REVISION = "81b694dcf6d45e695d8aee833869f148d0c20b93"
INPUT_MANIFEST_SHA256 = "66f4fd046dee4735e3756ca91b8fb040c9ba95699dd1f7d68f8b81cf256c378d"
SIGNAL_COLUMNS = ("year", "signal", "sample", "status", "nav_micro", "cash_micro", "long_targets", "buy_shares",
                  "sell_shares", "exit_shares", "request_sha256")
REP_COLUMNS = ("year", "signal", "representation", "capital", "turnover", "exit_turnover", "gross_min",
               "risky_slack", "min_covariance_pivot", "min_cap_multiplier", "min_zero_multiplier",
               "cap_buy", "cap_sell", "cap_hold", "four_targets_confirmed")
CASH_COLUMNS = ("case", "cash_micro", "rights_micro", "nav_micro", "request_sha256", "buy_shares", "sell_shares",
                "buy_1", "buy_2", "buy_3", "reserve_micro")
INTERVAL_COLUMNS = ("low_micro", "high_micro", "buy_1", "buy_2", "buy_3", "sell_shares", "reserve_micro")


def read_json(path):
    def unique(items):
        data = dict(items)
        if len(data) != len(items):
            raise ValueError(f"{path.name}: повтор ключа")
        return data

    def finite_only(value):
        raise ValueError(f"{path.name}: нечисловое значение {value}")

    return json.loads(path.read_bytes(), object_pairs_hook=unique, parse_constant=finite_only)


def checked_inputs(root):
    manifest = (root / ROUND / "sol_1.sha256").read_bytes()
    if sha256(manifest).hexdigest() != INPUT_MANIFEST_SHA256:
        raise ValueError("не совпала опись штаба R84")
    declared = {Path(path): digest for digest, path in (line.split(maxsplit=1) for line in manifest.decode().splitlines())}
    paths = (ROUND / "kit.py", ROUND / "shared/bindings.json",
             *(ROUND / "shared" / f"control_{year}.json" for year in YEARS))
    for path in paths:
        if sha256((root / path).read_bytes()).hexdigest() != declared[path]:
            raise ValueError(f"{path}: не совпал SHA-256")
    return {str(path): declared[path] for path in paths}


def write_csv(path, columns, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n",
                    encoding="utf-8")


def signal_rows(decisions):
    rows = []
    for decision in decisions:
        targets, account = decision["targets"], decision["account"]
        changes = {sid: target["shares"] - account["stock"].get(sid, 0) for sid, target in targets.items()}
        outside = account["stock"].keys() - set(decision["active"])
        rows.append(dict(year=decision["year"], signal=decision["signal"], sample=decision["sample"],
                         status=decision["status"], nav_micro=account["nav_micro"], cash_micro=account["cash_micro"],
                         long_targets=sum(target["shares"] > 0 for target in targets.values()),
                         buy_shares=sum(max(change, 0) for change in changes.values()),
                         sell_shares=sum(max(-change, 0) for change in changes.values()),
                         exit_shares=sum(account["stock"][sid] for sid in outside),
                         request_sha256=decision["request_sha256"]))
    return rows


def representation_rows(decisions):
    report = []
    for decision in decisions:
        for name, proof in decision["proof"].items():
            caps = [row for row in proof["positions"].values() if F(row["cap_multiplier"]) > 0]
            zeros = [F(row["zero_multiplier"]) for row in proof["positions"].values() if F(row["zero_multiplier"]) > 0]
            signs = Counter(row["subgradient"] for row in caps)
            report.append(dict(year=decision["year"], signal=decision["signal"], representation=name,
                               capital=proof["capital"], turnover=proof["turnover"], exit_turnover=proof["exit_turnover"],
                               gross_min=proof["gross_min"], risky_slack=proof["risky_slack"],
                               min_covariance_pivot=str(min(map(F, proof["covariance_pivots"]))),
                               min_cap_multiplier=str(min(F(row["cap_multiplier"]) for row in caps)),
                               min_zero_multiplier=str(min(zeros)), cap_buy=signs["1"], cap_sell=signs["-1"],
                               cap_hold=signs["0"], four_targets_confirmed=len(caps)))
    return report


def usd(micro):
    return f"{Decimal(micro) / 1_000_000:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def bp(micro):
    return format(Decimal(micro) * 10_000 / START_NAV, "f").replace(".", ",")


def grouped(value):
    return f"{value:,}".replace(",", " ")


def section(result, intervals, cash_rows, shared_packets):
    cash = result["cash_case"]
    at = next(row for row in cash_rows if row["case"] == "full")
    below = next(row for row in cash_rows if row["case"] == "below_full")
    delta = at["reserve_micro"] - below["reserve_micro"]
    amounts = "\n".join(f'| {grouped(row["low_micro"])} | {grouped(row["high_micro"])} | '
                        f'{row["buy_1"]} / {row["buy_2"]} / {row["buy_3"]} | {row["sell_shares"]} |'
                        for row in intervals)

    return f"""# Доказанная цель Марковица и кассовая граница пакета

На 24 датах двух учебных стартов для собственной книги M проверены независимые заданные состояния. Начальные счета пусты и содержат 100 000 USD. В последующих пробах величины целей означают сокращение одной и покупки по трем из четырех потолочных позиций. Удерживаемому выпуску с отрицательным прогнозом и выбывшему выпуску соответствуют нулевые цели. Исходная оценка каждого такого состояния задана отдельно. Для всех дат четыре представления подтвердили одни целые цели. Для пустого счета доля капитала после комиссии равна $25000/25003$, а для смешанного состояния на 29.01.2021 равна $3999913/4000240$ в точном представлении долей. Во втором случае цели четырех потолочных выпусков составляют по 999 акций. [Сигналы](signals.csv) и [четыре представления](representations.csv)

Пусть $e$ обозначает долю обязательного выхода, $c_i$ входящие доли, а $x_i$ целевые доли относительно исходного NAV. Капитал после комиссии равен $A=1-f(e+\\sum_i|x_i-c_i|)$ при $f=0,0003$. На заданной грани четыре веса равны $A/10$, остальные равны нулю. При $t=A/10$ левая часть уравнения капитала как функция $t$ строго возрастает. Ее знак при $t=c_i$ сразу дает сторону покупки или продажи. После определения знаков остается линейное равенство для $A$. При совпадении веса и входящей доли субградиент модуля берется из $[-1,1]$

Ковариация рассчитана по 60 совместным сценариям с массой $1/60$. Во всех проверках ее 16 точных пивотов положительны. Это делает $A+\\mu^\\top x-3x^\\top\\Sigma x/2$ строго вогнутой функцией на выпуклой допустимой области. Сертификат отдельно проверяет общий и индивидуальные пределы, сценарный пол $10^{{-9}}$, строгие знаки множителей на потолке и нуле и стационарность с учетом комиссии. Эти условия дают глобальную оптимальность и единственность в каждом представлении. Целая часть $x_i N/P_i$ при исходном NAV $N$ и отметке $P_i$ проверяется без допуска. На отдельной точной границе представления дали 1 000 и 999 акций. В этой пробе цель осталась UNKNOWN. [Точные доказательства](decisions.json) и [отказы](refusals.json)

## Цель и подача

На отдельном счете 29.01.2021 три собственные покупки до кассовой отсечки составляют 349, 999 и 499 акций. Все лимиты покупок равны 10,50 USD. При сохранении NAV доступная касса меняется за счет переноса суммы в учебное начисленное право со сроком 01.02.2021. Равенство NAV и позиции сохраняют доказанные доли и целые цели. Подача использует кассу на сигнале и округляет каждую покупку вниз после умножения на $\\min(1,C/R)$. Здесь $C$ означает доступную кассу, $R$ полный резерв. Выручка будущих продаж в $C$ отсутствует

| Касса от, микро-USD | Касса по включительно, микро-USD | Три покупки | Акций на продажу |
| ---: | ---: | ---: | ---: |
{amounts}

Порог полной подачи {usd(cash["full_reserve_micro"])} USD, или {bp(cash["full_reserve_micro"])} б.п. от 100 000 USD. Его состав в микро-USD равен {grouped(cash["mark_nominal_micro"])} по отметкам, {grouped(cash["limit_extra_micro"])} из-за лимитной цены и {grouped(cash["fee_micro"])} комиссии по лимиту. В базисных пунктах это {bp(cash["mark_nominal_micro"])}, {bp(cash["limit_extra_micro"])} и {bp(cash["fee_micro"])} от того же капитала. На одну миллионную USD ниже полного порога каждая из трех покупок теряет по акции, а резерв снижается на {usd(delta)} USD, или {bp(delta)} б.п. Продажи 876 акций, включая 300 выбывших, подаются в тех же количествах. В таблице показаны соседние интервалы до доступной кассы исходного учебного счета. [Проверки через пакет R83](cash_probes.csv)

На двух других заданных счетах свободная касса равна 100 USD, а исходные NAV составляют 100 000 и 100 100 USD. Обязательный выход в обоих случаях 300 акций. У первого счета доказано по 999 акций на четыре выпуска, у второго по 1 000. Общий множитель при четырех равных покупках дает по две акции в каждой подаче. Резерв обеих подач равен {usd(shared_packets[0]["packet"]["reserve_micro"])} USD. Совпадение подач может быть следствием кассовой отсечки даже при разных доказанных целях. Сравнение подтвержденных целей, поданных и исполненных количеств требует отдельных полей. [Два счета и их подачи](same_packet.json)

Результат относится к заданной учебной грани Марковица и отдельным состояниям. Торговый прогон имеет статус STOP, годовые оценки и вывод о преимуществе моделей имеют статус UNKNOWN
"""


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    root = args.root.resolve()
    versions = checked_inputs(root)
    cases = [read_json(root / ROUND / "shared" / f"control_{year}.json") for year in YEARS]
    decisions = covered_states(cases)
    signals = signal_rows(decisions)
    rep_rows = representation_rows(decisions)
    cash_rows, intervals, cash = cash_experiment(cases[1])
    shared_packets = different_targets_same_packet(cases[1])
    refusals = refusal_experiment(cases[1])

    result = dict(input_revision=REVISION, input_manifest_sha256=INPUT_MANIFEST_SHA256, data_inputs=versions,
                  status="OK", signal_checks=len(decisions), proof_checks=len(rep_rows),
                  per_start={year: sum(row["year"] == year for row in decisions) for year in YEARS},
                  mixed_states=sum(row["sample"] == "independent_mixed_positions" for row in decisions),
                  cash_case=cash, refusal_counts=dict(Counter(row["response"]["status"] for row in refusals)),
                  solver_calls=0, market_paths=0, annual_market_result={"status": "UNKNOWN"},
                  market_run={"status": "STOP", "reason": "допуск ограничен вымышленными состояниями R84"})
    args.output.mkdir()
    write_json(args.output / "summary.json", result)
    write_json(args.output / "decisions.json", decisions)
    write_json(args.output / "same_packet.json", shared_packets)
    write_json(args.output / "refusals.json", refusals)
    write_csv(args.output / "signals.csv", SIGNAL_COLUMNS, signals)
    write_csv(args.output / "representations.csv", REP_COLUMNS, rep_rows)
    write_csv(args.output / "cash_probes.csv", CASH_COLUMNS, cash_rows)
    write_csv(args.output / "cash_intervals.csv", INTERVAL_COLUMNS, intervals)
    (args.output / "section.md").write_text(section(result, intervals, cash_rows, shared_packets), encoding="utf-8")
    print(f"{len(signals)} сигналов, {len(rep_rows)} доказательств, порог {cash['full_reserve_micro']} микро-USD")


if __name__ == "__main__":
    main()

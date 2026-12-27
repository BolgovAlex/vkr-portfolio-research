"""Повтор условных денежных границ неоднородной цены исполнения"""

import argparse
import csv
from decimal import Decimal
from fractions import Fraction
from hashlib import sha256
from html import escape
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

BASE = "85557f0cc3d5abcc589ed5a80bad921c8706eb90"
CYCLE = "research/hq_reviews/r65"
FIXED = "research/hq_reviews/r63/fixed"
PACKAGES = "research/hq_reviews/r63/results/sol_3/output/packages.csv"
SETTLEMENTS = "research/hq_reviews/r25/results/terra_b/final/settlements.csv"
KIT_SHA256 = "dd8b8faeaa3254bb34a8253f64d473ae7299092511940ebedb70d00ee05b0dee"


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
    for name in ("before.csv", "after.csv"):
        key = f"{CYCLE}/analysis/{name}"
        fetch(key, current[key])
    for number in range(64, 58, -1):
        path = f"research/hq_reviews/r{number}/kit.sha256"
        fetch(path, current[path])
        current = pins(path)
        if number == 64:
            for source in (PACKAGES, *(f"{FIXED}/{name}.csv" for name in ("daily", "orders", "events"))):
                fetch(source, current[source])
    manifest = "research/hq_reviews/r58/inputs/manifest.csv"
    fetch(manifest, current[manifest])
    settlement, = (row["sha256"] for row in csv.DictReader(data[manifest].decode().splitlines()) if row["path"] == SETTLEMENTS)
    fetch(SETTLEMENTS, settlement)
    return sources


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


def usd(micro, places=2):
    return display(Fraction(micro) / 1_000_000, places)


def figure(summary):
    uniform = Fraction(summary["uniform"]["cap_bp"])
    joint = Fraction(summary["joint"]["H-M"]["exact_touch_bp"])
    single = Fraction(summary["single"]["H-M"]["single_touch_bp"])
    axis_max = (int(max(uniform, joint, single)) // 100 + 1) * 100

    def x(value):
        return 330 + 545 * float(value / axis_max)

    def label(x_at, y_at, text, style, anchor="start"):
        return f'<text class="{style}" x="{x_at:.2f}" y="{y_at}" text-anchor="{anchor}">{escape(text)}</text>'

    parts = ['''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 960 400" role="img" aria-labelledby="title desc">
<title id="title">Три границы ценового стресса</title>
<desc id="desc">Граница равномерного стресса по кассе и два порога равенства H и M</desc>
<style>
text { font-family: system-ui, Arial, sans-serif; fill: #172f39; }
.head { font-size: 30px; font-weight: 720; }
.sub { font-size: 16px; }
.row { font-size: 18px; font-weight: 590; }
.tick { font-size: 15px; fill: #455f6b; }
.value { font-size: 19px; font-weight: 690; }
.axis { stroke: #cbd6da; }
</style>
<rect width="960" height="400" fill="#ffffff"/>''',
        label(40, 56, "Когда меняется результат H и M", "head"),
        label(40, 89, "Четыре месяца США, закрепленные объемы и даты расчетов", "sub"),
        label(875, 351, "Максимальное ухудшение цены, б.п.", "tick", "end")]
    for tick in range(0, axis_max + 1, 100):
        tx = x(Fraction(tick))
        parts.extend([f'<line class="axis" x1="{tx:.2f}" y1="120" x2="{tx:.2f}" y2="306"/>',
                      label(tx, 326, str(tick), "tick", "middle")])
    for y, value, text, color in (
        (149, uniform, "Единый сдвиг, предел трех книг", "#54717b"),
        (211, joint, "Равенство, несколько цен", "#147f73"),
        (273, single, "Равенство, одна цена", "#af5b1d"),
    ):
        pos = x(value)
        parts.extend([
            label(40, y + 6, text, "row"),
            f'<line x1="330" y1="{y}" x2="{pos:.2f}" y2="{y}" stroke="{color}" stroke-width="8" stroke-linecap="round"/>',
            f'<circle cx="{pos:.2f}" cy="{y}" r="8" fill="{color}"/>',
            label(pos + 15, y + 5, display(value), "value"),
        ])
    parts.append(label(40, 373, "Равенство относится к конечной стоимости при условных ценах", "sub"))
    return "\n".join([*parts, "</svg>", ""])


def manuscript(result):
    summary = result["summary"]
    singles, joint, uniform = (summary[name] for name in ("single", "joint", "uniform"))
    controls = uniform["pairs"]
    table = []
    for row in result["rows"]:
        pair = row["pair"]
        threshold = joint[pair]["exact_touch_bp"]
        bound = usd(joint[pair]["max_gain_bound_micro"]) if joint[pair]["joint_status"] == "NO" else ""
        left = singles[pair]["single_touch_bp"]
        single_cell = display(left, 4) + " б.п." if left is not None else f'максимум {usd(singles[pair]["max_single_reduction_micro"])} USD'
        joint_cell = display(threshold, 4) + " б.п." if threshold is not None else f'верхняя граница {bound} USD'
        table.append(f'| {pair} | {usd(row["initial_gap_micro"])} | {single_cell} | {joint_cell} |')
    table = "\n".join(table)
    hm = controls["H-M"]
    exact = joint["H-M"]["exact_touch_bp"]
    one = singles["H-M"]
    witness = {row["scenario"]: row for row in result["tables"]["single_witnesses.csv"] if row["pair"] == "H-M"}
    before, after, whole = (witness[k] for k in ("SINGLE_CENT_AT_OR_BELOW", "SINGLE_CENT_FIRST_ABOVE",
                                                 "SINGLE_FIRST_WHOLE_CROSS"))
    return f"""## Как неоднородное ухудшение цен влияет на порядок портфелей

На четырехмесячном участке разработки США с 31 декабря 2019 года по 30 апреля 2020 года рассмотрены {summary['inputs']['filled_orders']} подтвержденных моделью исполнения с исходными сроками расчетов. Для выпуска, даты и стороны используется общий для книг дополнительный сдвиг от цены закрытия. При покупке он повышает цену, при продаже снижает ее. Один б.п. дает расход в размере q × p × (1 + f) / 10 000 на покупке или недополученную выручку q × p × (1 - f) / 10 000 на продаже, где q - модуль исполненного количества, p - цена в USD, f = 0,0003. Касса каждой книги несет потери по покупкам после списания и по продажам только после открытия доступа к выручке

При одном сдвиге для всех ключей допустимы {uniform['last_feasible_whole_bp']} целых б.п. При {uniform['first_failing_whole_bp']} б.п. первым ограничивает подача B 28 февраля. У H и M общий оборот на совпадающих сторонах и ключах составляет {usd(hm['same_side_shared_turnover_micro'])} USD. Он сокращается в разности ценовых потерь. Единый сдвиг закрывает разрыв H-M на {usd(-Fraction(hm['uniform_net_loss_micro_per_bp']), 4)} USD за б.п. Выбор только неблагоприятных для лидирующей M ключей увеличивает этот эффект до {usd(hm['beneficial_key_sensitivity_micro_per_bp'], 4)} USD за б.п. до упора в конкретный лимит или кассу

| Пара | Конечная разность, USD | Одна цена, порог равенства или максимальное сокращение разрыва | Несколько цен, порог равенства или верхняя граница сокращения |
| --- | ---: | ---: | ---: |
{table}

Для H-M минимальный максимум неоднородных сдвигов равен {display(exact, 6)} б.п. ({display(Fraction(exact) / 100, 6)}%). Пусть c - вклад одного б.п. в сокращение разрыва, u - предел по данному ключу и b - общий верхний предел сдвига. Сумма c × min(b, u) по полезным ключам дает верхнюю оценку до проверки суммарных потерь кассы. При меньшем b этого сокращения недостаточно. Два ключа CUSIP.580135101 достигают собственных лимитов раньше остальных. В точке равенства конструкция проходит ценовые лимиты и все 24 проверки кассы. При максимуме {joint['H-M']['first_whole_bp_each_cross_bp']} б.п. есть свидетель строгой смены знака с целыми сдвигами. Смешивание этих двух допустимых наборов цен дает строгую смену знака сколь угодно близко к порогу равенства. Для пар с B одна кассовая проверка на подаче 28 февраля вместе с пределами по отдельным ключам дает верхнюю границу общего сокращения разрыва. Потери, чувствительные к этой проверке, оплачиваются из ее исходного запаса, а оставшиеся вклады ограничены по ключам. Даже в этом стрессе преимущество B составляет не менее {usd(joint['B-M']['remaining_gap_bound_micro'])} USD над M и {usd(joint['B-H']['remaining_gap_bound_micro'])} USD над H

Отдельный пример H-M - продажа M 28 акций CUSIP.713448108 2 марта по 137,58 USD до сдвига. Сумма, нужная для равенства, составляет {usd(abs(one['initial_gap_micro']), 6)} USD, или {display(Fraction(abs(one['initial_gap_micro']), 1_000_000_000), 6)}% начального капитала 100 000 USD. Касание наступает при {display(one['single_touch_bp'], 6)} б.п. Первый целый шаг {whole['shock_bp']} б.п. ухудшает цену на {display(whole['adverse_price_move_cents'], 4)} цента и дает разность {usd(whole['conditional_gap_micro'], 6)} USD. При проверке целыми центами переход с {before['adverse_price_move_cents']} на {after['adverse_price_move_cents']} цент меняет разность с {usd(before['conditional_gap_micro'], 6)} на {usd(after['conditional_gap_micro'], 6)} USD. [Три границы ценового стресса](figure.svg)

Единый процент сохраняет порядок портфелей во всем допустимом диапазоне. Допущение об отдельных ценах меняет вывод для H-M, сохраняя преимущество B при контроле кассы. Поэтому равномерный стресс служит контрольным случаем, а абсолютный сдвиг в центах нужен для проверки отдельного ценового шага. Это условная устойчивость четырехмесячного результата при неизменных решениях. Открытый вопрос - доступны ли такие одновременные цены при исходных объемах заявок. Исторический объем на уровнях стакана и фактическое проскальзывание на аукционе неизвестны
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    operational = {
        "base_sha": BASE, "strict_market_transition_2020_03_02": "STOP",
        "annual_attempts": "CLOSED", "new_market_run": "NOT_GRANTED",
        "observed_order_book": "UNKNOWN", "real_execution": "UNKNOWN",
    }
    try:
        sources = pinned_inputs(repo)
    except (FileNotFoundError, KeyError, ValueError) as error:
        status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
        write_json(out / "status.json", {**operational, "status": status, "issues": [{"key": "pins", "reason": str(error)}]})
        return 2

    from adapter import analyze

    result = analyze(repo / CYCLE / "analysis", repo / FIXED)
    write_json(out / "status.json", {**operational, **{key: value for key, value in result.items() if key != "tables"}})
    for name, rows in {**result["tables"], "input_versions.csv": sources, "thresholds.csv": result["rows"]}.items():
        write_csv(out / name, rows)
    if result["status"] != "OK":
        return 2
    (out / "section.md").write_text(manuscript(result), encoding="utf-8")
    (out / "figure.svg").write_text(figure(result["summary"]), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())

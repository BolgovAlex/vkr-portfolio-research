"""Повтор условной оценки цен и глубины по опубликованным состояниям"""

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

BASE = "b39739e74720a76465a966dc9273f1973b9159bd"
CYCLE = "research/hq_reviews/r63"
FIXED = f"{CYCLE}/fixed"
KIT = f"{CYCLE}/kit.sha256"
KIT_SHA256 = "7873733e9933a1720533ddffc254ee060cc93475f7eb15d88216f649c271ca59"
END = "2020-04-30"
CALENDAR = "research/hq_reviews/r25/inputs/sessions.csv"
CALENDAR_SHA256 = "9a27fff93a8e96697aa8c4dc16625e0b9fb4b32137a0e0b7e8d256ec04ed184b"
PRIOR_ROLE = "research/hq_reviews/r62/results/sol_4"


def verify(repo, path, digest):
    try:
        payload = (repo / path).read_bytes()
    except OSError as error:
        raise FileNotFoundError(path) from error
    if sha256(payload).hexdigest() != digest:
        raise ValueError(f"{path}/PINNED_HASH_MISMATCH")
    return payload


def pinned_inputs(repo):
    raw = verify(repo, KIT, KIT_SHA256)
    pins = {path: digest for digest, path in (line.split(maxsplit=1) for line in raw.decode().splitlines())}
    sources = [{"path": KIT, "sha256": KIT_SHA256}]
    named = [f"{FIXED}/{name}.csv" for name in ("daily", "orders", "positions", "events")]
    named.extend(f"{PRIOR_ROLE}/{name}" for name in ("adapter.py", "ladder.py"))
    for path in named:
        if path not in pins:
            raise ValueError(f"{path}/MISSING_PIN")
        verify(repo, path, pins[path])
        sources.append({"path": path, "sha256": pins[path]})
    verify(repo, CALENDAR, CALENDAR_SHA256)
    sources.append({"path": CALENDAR, "sha256": CALENDAR_SHA256})
    return sources


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def write_csv(path, rows):
    if rows:
        with path.open("w", newline="", encoding="utf-8") as target:
            writer = csv.DictWriter(target, fieldnames=list(rows[0]), lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)


def display(value, places):
    ratio = Fraction(value)
    decimal = Decimal(ratio.numerator) / Decimal(ratio.denominator)
    return f"{decimal:,.{places}f}".replace(",", " ").replace(".", ",")


def usd(micro, places=2):
    return display(Fraction(micro) / 1_000_000, places)


def interval_text(row, places=2):
    return f'{usd(row["min_gap_micro"], places)} … {usd(row["max_gap_micro"], places)}'


def local_example(result):
    key, = (row for row in result["rows"]["pair_stress_keys.csv"] if
            (row["pair"], row["unit"], row["date"], row["security_id"], row["side"]) ==
            ("H-M", "CENTS_PER_SHARE", "2020-03-02", "CUSIP.713448108", "sell"))
    base = result["summary"]["pair_stress"]["baseline_gaps_micro"]["H-M"]
    rate = Fraction(key["net_loss_rate_micro"])
    threshold = Fraction(base, rate)
    whole = threshold.numerator // threshold.denominator
    return [
        {"case": label, "pair": "H-M", "date": key["date"], "security_id": key["security_id"],
         "side": key["side"], "common_shift_cents": str(shift),
         "inclusive_local_cap_cents": key["shared_all_books_local_cap"],
         "base_gap_micro": base, "net_loss_rate_micro_per_cent": key["net_loss_rate_micro"],
         "conditional_gap_micro": str(base - rate * shift)}
        for label, shift in [("WHOLE_CENT_BELOW", whole), ("EXACT_TIE", threshold), ("FIRST_WHOLE_CENT_ABOVE", whole + 1)]
    ]


def manuscript(result, local):
    stress = {(row["pair"], row["unit"], row["mode"]): row for row in result["summary"]["pair_stress"]["intervals"]}
    cents, bp = "CENTS_PER_SHARE", "BASIS_POINTS"
    depth = result["summary"]["depth"]
    depths = depth["by_scope"]
    table = []
    for pair in ("B-H", "H-M", "B-M"):
        c, b = (stress[pair, unit, "UNIFORM_PAIR"] for unit in (cents, bp))
        table.append(
            f'| {pair} | {c["uniform_cap"]} | {b["uniform_cap"]} | {interval_text(c)} | '
            f'{interval_text(b)} | {depths[pair]["min_matching_depth"]} |'
        )
    rows = "\n".join(table)
    hm_shared_bounded, hm_shared, hm_independent = (
        stress["H-M", cents, mode] for mode in ("SHARED_KEYS_PAIR_CAP", "SHARED_KEYS_ALL_BOOKS_LOCAL",
                                               "INDEPENDENT_ORDER_LOCAL")
    )
    example = depth["example"]
    chosen = {row["depth"]: row for row in example["snapshots"] if row["model"] == "B"}
    thin, near, end = (chosen[d] for d in (14, 21, 22))
    below, tie, above = local
    books = {(row["depth"], row["model"]): row for row in result["rows"]["depth_book_curve.csv"]}
    low_b, full_b, full_h, full_m = (books[key] for key in ((14, "B"), (22, "B"), (22, "H"), (22, "M")))
    before_cost = usd(thin["additional_cost_micro"])
    full_cost = usd(end["additional_cost_micro"])
    evident_saving = usd(end["additional_cost_micro"] - thin["additional_cost_micro"])
    return f"""## Как ухудшение исполнения меняет сравнение трех портфелей

На данных разработки США с 31 декабря 2019 года по 30 апреля 2020 года сверены 84 общих закрытия с начальной оценкой, 142 подачи и 122 исполнения. B обозначает Келли с бустингом, H - Келли с историей, M - календарный Марковиц. Состав и объемы сохраненных решений фиксированы

При цене исполнения p и лимите L допустимый дополнительный сдвиг равен L - p для покупки и p - L для продажи. При сдвиге b в базисных пунктах денежный шаг на акцию равен p × b/10 000. Наименьший запас среди исполнений двух книг задает общую границу. Равенство лимиту сохраняет исполнение. За этой границей хотя бы одна заявка отклоняется. Первые целые шаги, меняющие исполнение в парах с B, равны 70 центам, для H-M - 77 центам. Для всех пар первый целый шаг в базисных пунктах равен 66, при этом цена сохраняется точной дробью цента. Границу в центах для пар с B задает покупка CUSIP.760759100 2 марта по 9 408 центов при лимите 9 477. Граница в б.п. для всех пар задается другой покупкой той же сессии, CUSIP.580135101, по 20 255 центов при лимите 20 387. Архивные отказы сохраняются при любом неблагоприятном сдвиге

| Пара | Запас, центы за акцию | Запас, б.п. | Разность при едином сдвиге в центах, USD | Разность при едином сдвиге в б.п., USD | Минимальная глубина первого уровня, акций |
| --- | ---: | ---: | ---: | ---: | ---: |
{rows}

При каждом дополнительном центе q исполненных акций увеличивают расход на q(1+0,0003) цента при покупке и уменьшают чистую выручку на q(1 - 0,0003) цента при продаже. Для сравнения вычитается разность этих потерь двух книг. При одном одинаковом сдвиге знак сохраняется у всех трех пар. Для общих цен, которые могут разниться по выпуску, дате и стороне, вклад каждого ключа определяется разностью объемов с поправкой на комиссию. Поэтому границы суммы достигаются установкой сдвига в ноль или в локальный максимум согласно знаку вклада ключа

Для H-M разные общие для H и M сдвиги по ключам с предельным размером 76 центов дают интервал {interval_text(hm_shared_bounded)} USD. Если ограничивать каждый ключ только его собственным лимитом, общий для трех книг сдвиг дает интервал {interval_text(hm_shared)} USD. Достаточно изменить цену одной продажи CUSIP.713448108 2 марта с локальным запасом {tie["inclusive_local_cap_cents"]} центов. Условный разрыв H-M равен {usd(below["conditional_gap_micro"], 6)} USD при сдвиге {below["common_shift_cents"]} центов и {usd(above["conditional_gap_micro"], 6)} USD при {above["common_shift_cents"]} центе, с точным касанием нуля при {tie["common_shift_cents"]} цента. Независимые цены разных книг на одном ключе расширили бы границу до {interval_text(hm_independent)} USD, поэтому такой расчет служит грубой внешней оценкой. Эти разрывы оценивают денежный эффект на сохраненных объемах без пересмотра покупок, календаря или финансирования

При проверке глубины цены пяти уровней отстоят от условного закрытия на 1-5 центов, а объем уровня j равен jd акций. При k допустимых уровнях вместимость составляет dk(k+1)/2. Для полностью исполненной заявки на q акций минимальное целое d равно округлению q/[k(k+1)/2] вверх. На уровне j исполняется меньшая из двух величин: jd и остаток после предыдущих уровней. Сумма номеров уровней, умноженных на их исполненные объемы, дает проскальзывание в центах. Для всех книг совместно нужен минимум {depth["minimum_common_depth"]} акции на первом уровне, который задает покупка B выпуска {example["security_id"]} 1 апреля. При d = 21 заполняется {near["filled_shares"]} из {near["recorded_filled_shares"]} акций, при d = 22 - весь исходный объем. При d = 14 покупка выглядит дешевле на {evident_saving} USD по цене и изменению комиссии на заполненных акциях ({before_cost} против {full_cost} USD), при этом остаются неисполненными {thin["shortfall_vs_recorded_shares"]} акций. Их стоимость и место портфеля по NAV из этой разницы определить нельзя

При глубине 14 объем исполнений книги B ниже сохраненного на {low_b["shortfall_vs_recorded_shares"]} акции. При общей глубине 22, когда объемы всех книг сопоставимы с исходными, дополнительная стоимость B, H и M составляет {usd(full_b["additional_cost_micro"])}, {usd(full_h["additional_cost_micro"])} и {usd(full_m["additional_cost_micro"])} USD соответственно

Модель содержит искусственные уровни и условные закрытия, наблюдаемая глубина и очередь на аукционе неизвестны. Результат ограничен четырьмя месяцами разработки и фиксированными исполнениями. [Расчет глубины и затрат для выпуска {example["security_id"]}](figure.svg)
"""


def run(repo, out):
    out.mkdir(parents=True, exist_ok=True)
    operational = {
        "base_sha": BASE, "annual_attempt": "EXHAUSTED", "annual_restart": "NOT_GRANTED",
        "strict_march_transition": "STOP", "recorded_transitions_per_book": 83,
        "annual_stopped_at": "H/2020-04-30", "observed_order_book": "UNKNOWN",
    }
    try:
        sources = pinned_inputs(repo)
    except (FileNotFoundError, ValueError) as error:
        status = "UNKNOWN" if isinstance(error, FileNotFoundError) else "STOP"
        write_json(out / "status.json", {**operational, "status": status, "issues": [{"key": "pins", "reason": str(error)}]})
        return 2

    from adapter import analyze
    from depth import depth_svg

    result = analyze(repo / FIXED, END)
    write_json(out / "status.json", {**operational, **{key: value for key, value in result.items() if key != "rows"}})
    for name, rows in {**result["rows"], "input_versions.csv": sources}.items():
        write_csv(out / name, rows)
    if result["status"] != "OK":
        return 2
    local = local_example(result)
    write_csv(out / "local_reversal_example.csv", local)
    (out / "section.md").write_text(manuscript(result, local), encoding="utf-8")
    (out / "figure.svg").write_text(depth_svg({"summary": result["summary"]["depth"], "rows": result["rows"]}), encoding="utf-8")
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("repo", type=Path)
    parser.add_argument("out", type=Path)
    args = parser.parse_args()
    return run(args.repo, args.out)


if __name__ == "__main__":
    raise SystemExit(main())

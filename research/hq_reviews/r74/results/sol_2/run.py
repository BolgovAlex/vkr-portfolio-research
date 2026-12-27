"""Воспроизведение описи остановок и вымышленных журналов R74"""

import csv
import json
import sys
from collections import Counter
from hashlib import sha256
from pathlib import Path


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import adapter
import experiment
import roster


BASE = "8666133aded17469ccb5cfc4042db693983c1108"


def interval(left, right):
    return str(left) if left == right else f"{left} - {right}"


def stage_table(bounds):
    rows = [
        "| Стадия | Мест | Независимых после локальной остановки | Зависимых после локальной остановки | Запрещено после общей остановки |",
        "| --- | ---: | ---: | ---: | ---: |",
    ]
    for row in bounds:
        counts = [interval(row[field + "_min"], row[field + "_max"])
                  for field in ("local_remaining_independent", "local_remaining_dependent", "global_remaining_forbidden")]
        name = "Префикс" if row["stage"] == "prefix" else "Год"
        rows.append("| " + " | ".join([name, str(row["slots"]), *counts]) + " |")
    return "\n".join(rows)


def coverage_table(books):
    names = {
        "LOCAL_PREFIX_AND_LOCAL_YEAR": "Локальный префикс B0 и локальный год H1",
        "TWO_LOCAL_ON_H": "Две локальные остановки H0 и H1",
        "LOCAL_AND_PURE_CLOCK": "Локальный префикс B0 и чистый тайм-аут",
        "LOCAL_AND_SHARED_BREAK": "Локальный префикс B0 и общий дефект",
        "LOCAL_AFTER_LAST_YEAR_DECISION": "Локальный отказ после последнего решения H0 и еще один отказ B1",
        "PURE_CLOCK_AFTER_H0": "Чистый тайм-аут после подтверждения H0",
    }
    rows = [
        "| Вымышленный случай | Полные исходы | Пропущенная масса H | Пропущенная масса B | Пропущенная масса M | Лимит H |",
        "| --- | ---: | ---: | ---: | ---: | --- |",
    ]
    for name in dict.fromkeys(row["case"] for row in books):
        chosen = [row for row in books if row["case"] == name]
        minimum, maximum = (sum(row[field] for row in chosen) for field in ("outcomes_min", "outcomes_max"))
        masses = [interval(row["missing_mass_min"], row["missing_mass_max"]) for row in chosen]
        verdict = next(row["loss_limit_verdict"] for row in chosen if row["model"] == "H")
        rows.append("| " + " | ".join([names[name], interval(minimum, maximum), *masses, verdict]) + " |")
    return "\n".join(rows)


def chapter(seats, stops, bounds, dates, books):
    first = stops[0]
    third = next(s for s in seats if (s.regime, s.model, s.stage, s.window) == (0, "H", "year", 3))
    own = next(row for row in dates if row["synthetic_model"] == "H")
    retained = next(r for r in books if r["case"] == "LOCAL_AND_PURE_CLOCK" and r["model"] == "H")
    shared = next(r for r in books if r["case"] == "LOCAL_AND_SHARED_BREAK" and r["model"] == "H")
    value = int(retained["known_terminal_micro"]) // 1_000_000
    loss = experiment.CAPITAL_MICRO // 1_000_000 - value
    value_usd, loss_usd = (f"{amount:,}".replace(",", " ") for amount in (value, loss))
    return rf"""# Локальная остановка и доказуемость годового лимита в США

Подготовительная опись содержит 18 мест префикса и 108 мест полного года. Для остановки после места $i$ хвост содержит $126-i$ мест. При локальном отказе зависит только та же пара «модель, режим». Остановка ее префикса исключает весь парный год. Общий разрыв запрещает весь хвост, а при сбое до использования текущего места запрет включает и его. Все места имеют статус NOT_GRANTED [карта остановок](stops.csv)

{stage_table(bounds)}

Например, после места {first["slot"]} при локальном отказе остаются {first["local_remaining_independent"]} независимых и {first["local_remaining_dependent"]} зависимых мест. В зависимые входят последнее место того же префикса и {first["local_year_slots_skipped"]} годовых мест. При общей остановке хвост из {first["global_remaining_forbidden"]} мест закрывается целиком. Даже отказ после последнего годового решения может оставить неизвестный исход при нуле оставшихся зависимых мест

Первые два сигнала и 22 перехода по 03.02.2020 позволяют заметить неисполненный обязательный выход либо потерю необходимой оценки до третьего решения {third.signal}, если событие возникает на проверяемом участке. Это относится и к отказу после сверенной оценки на последнем закрытии префикса. После подтвержденного обычного отказа сохраняется собственный остаток, классификация дает NEXT до конца стадии и ACCEPT на подтвержденном конце. Календарная ошибка, неподтвержденный сертификат, расхождение журналов до третьего решения и потеря подтверждения старта закрывают всю попытку. Чистое истечение времени сохраняет доказанные полные исходы. Проверены пороги 120 секунд на команду, 100 минут на попытку и отдельный срок завершения [искусственные журналы](logs.csv)

На вымышленных датах собственная последняя сверка H приходится на {own["own_last_verified"]}, общая с B - на {own["last_shared_verified"]}. Обе даты хранятся отдельно. Для сопоставления доходностей нужна пара полных исходов в одном режиме. 18 мест префикса относятся к девяти контрольным началам из двух решений, а полный год стартует заново и дает максимум девять исходов. Последняя оценка префикса и оценка другой книги отсутствующий годовой исход не восстанавливают [границы дат](boundaries.csv) [парные наблюдения](pairs.csv)

## Когда лимит уже опровергнут

Пусть $w_j$ - закрепленный вес режима, $m$ - сумма весов режимов без подтвержденного года, а $b=\sum_{{j:L_j>25000}}w_j$ по известным исходам. Тогда для строгого превышения $b\le P(L>25000)\le b+m$. При $b>0,05$ левый квантиль VaR95 превосходит 25 000 USD. У каждого режима вес больше 5%, поэтому одного надежного нарушения достаточно. При $b=0$ и $m>0$ допустимы достройки как с нарушением, так и с выполнением лимита. Подтверждение выполнения требует $b=m=0$. Точечные VaR95 и ES95 при пропуске режима остаются UNKNOWN. После общей ошибки достоверности даже сохраненные записи не дают подтвержденных исходов для этого сравнения

В таблице H0 обозначает книгу H в режиме 0. Аналогично читаются остальные пары букв и номеров

{coverage_table(books)}

Столбец полных исходов показывает число уже подтвержденных лет и верхнюю границу при успехе оставшихся независимых путей. Пропущенные массы указаны в общей мере с весами 1/9, 4/9 и 4/9. До вымышленного тайм-аута H в режиме 0 закончил с {value_usd} USD и потерял {loss_usd} USD. Нижняя масса строгого нарушения составляет {retained["bad_mass_lower"]} при пропуске {retained["missing_mass_max"]}. Лимит H опровергнут, точное значение VaR95 остается неизвестным. На том же режиме потеря M ровно 25 000 USD дает нулевой вклад в массу превышений. При общем дефекте допустимых исходов H остается {shared["outcomes_min"]}, вывод о лимите UNKNOWN. Реальные исходы, сопоставимость доходностей и годовой риск еще UNKNOWN [границы по книгам](coverage.csv)
"""


def write_csv(path, rows):
    fields = list(dict.fromkeys(key for row in rows for key in row))
    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fields, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def write_hashes(path, values):
    path.write_text("".join(f"{digest}  {name}\n" for name, digest in sorted(values.items())), encoding="utf-8")


def run(root, out):
    out.mkdir(parents=True, exist_ok=False)
    status = {"base": BASE, "authorization": "NOT_GRANTED", "budget_granted": 0, "decision_calls": 0, "trading_runs": 0,
              "yearly_outcomes": "UNKNOWN", "market_risk": "UNKNOWN", "synthetic_states_only": True}
    try:
        data, hashes, meta = roster.load_inputs(root)
        write_hashes(out / "inputs.sha256", hashes)
        status.update(project=meta["project"], calendar_sha256=meta["calendar_sha256"])
        seats = roster.validate_calendar(data["calendar"], data["windows"], data["sessions"])
        stops = roster.stop_counts(seats)
        bounds = roster.stage_bounds(stops)
        logs, dates = experiment.synthetic_checks()
        events, books, pairs = experiment.coverage_examples(seats)
        for name, rows in (("stops", stops), ("stage_bounds", bounds), ("logs", logs), ("boundaries", dates),
                           ("combined_stops", events), ("coverage", books), ("pairs", pairs)):
            write_csv(out / f"{name}.csv", rows)
        example = {"op": "continuation", "stage": "prefix", "outcome": "DEPENDENT_UNKNOWN", "completed": 21}
        write_json(out / "example.json", {"request": example, "response": adapter.process(example)})
        (out / "section.md").write_text(chapter(seats, stops, bounds, dates, books), encoding="utf-8")
        status.update(status="OK", slots=Counter(seat.stage for seat in seats),
                      synthetic_log_actions=Counter(row["action"] for row in logs),
                      synthetic_coverage_cases=len({row["case"] for row in books}))
    except adapter.Refusal as error:
        status.update(error.response)
        (out / "section.md").write_text(f"# Остановки R74\n\n{status['status']} {status['reason']}\n", encoding="utf-8")
    write_json(out / "status.json", status)
    write_hashes(out / "output.sha256", {path.name: sha256(path.read_bytes()).hexdigest() for path in out.iterdir()})
    return status


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование: run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    summary = run(Path(sys.argv[1]), Path(sys.argv[2]))
    print(summary["status"], "M04_PREPARATION_ONLY", "YEAR_NOT_GRANTED")
    sys.exit(0 if summary["status"] == "OK" else 1)

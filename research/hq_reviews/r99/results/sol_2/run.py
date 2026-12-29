"""Дневные компоненты, общие отрезки и автономное приложение R99"""

import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from study import CASES, MODELS, YEARS, analyze, ladder, read_archive, summarize


BASE = "92cff144d859dc3259d86781be9c00801bf24332"
PRIORITY = ("STOP", "FAIL", "UNKNOWN", "PASS")
METRICS = ("base_nav_micro", "nav_micro", "base_dd", "dd")


def codes(case):
    return "|".join("/".join((r["model"], r["check"], r["status"], r["code"])
                            + ((r["security_id"],) if "security_id" in r else ())) for r in case["reasons"]) or "NONE"


def prefix_row(case, model):
    record = case["records"][model] or dict.fromkeys(METRICS)
    return dict(year=case["year"], case=case["case"], model=model, status=case["status"], through=case["through"],
                transitions=case["transitions"], first_block=case["first_block"], reason=codes(case),
                **{name: record[name] for name in METRICS})


def boundary_rows(equal, below):
    transitions = min(equal["transitions"], below["transitions"])
    for model in MODELS:
        e, b = equal["series"][model][:transitions+1], below["series"][model][:transitions+1]
        on_equal = summarize(e) if transitions else None
        on_below = summarize(b) if transitions else None
        yield dict(year=equal["year"], model=model, equal_depth=equal["x"], below_depth=below["x"],
                   equal_transitions=equal["transitions"], below_transitions=below["transitions"],
                   lost_transitions=equal["transitions"]-below["transitions"],
                   through=b[-1]["date"] if b and e else None, paired_transitions=transitions,
                   status="OK" if transitions else "UNKNOWN", first_block=below["first_block"], reason=codes(below),
                   base_nav_micro=on_equal["base_nav_micro"] if transitions else None,
                   equal_nav_micro=on_equal["nav_micro"] if transitions else None,
                   below_nav_micro=on_below["nav_micro"] if transitions else None,
                   depth_delta_micro=on_below["nav_micro"]-on_equal["nav_micro"] if transitions else None,
                   equal_base_dd=on_equal["base_dd"] if transitions else None,
                   equal_dd=on_equal["dd"] if transitions else None, below_dd=on_below["dd"] if transitions else None,
                   depth_dd_delta=str(Fraction(on_below["dd"])-Fraction(on_equal["dd"])) if transitions else None)


def compact(case):
    out = {k: v for k, v in case.items() if k != "series"}
    states = {item["status"] for item in out["reasons"]}
    out["barrier_status"] = next((mode for mode in PRIORITY if mode in states), "PASS")
    return out


def usd(value, digits=2):
    if value is None:
        return "н/д"
    return f"{Decimal(value)/1_000_000:,.{digits}f}".replace(",", " ").replace(".", ",")


def ratio(value):
    if value is None:
        return "н/д"
    v = Fraction(value) * 100
    return f"{Decimal(v.numerator)/Decimal(v.denominator):.3f}".replace(".", ",") + "%"


def describe(case):
    first = case["first_block"]
    if first is None:
        return "Год пройден"
    parts = []
    for reason in case["reasons"]:
        label = f"{reason['model']} {reason['check']} {reason['status']}"
        if reason["code"] == "RESERVE":
            label = f"{reason['model']} сигнал, дефицит {usd(-reason['slack_micro'], 6)} USD"
        elif reason["code"] == "NO_SHARE":
            label = f"{reason['model']} исполнение, глубины не хватает на одну акцию"
        parts.append(label)
    return first + ", " + " / ".join(dict.fromkeys(parts))


def make_section(cases, boundary, coverage):
    diag = []
    for year in YEARS:
        equal, below = cases[(year, "EQUAL")], cases[(year, "BELOW")]
        diag.append(f"| {year} | {equal['x']} / {below['x']} | {equal['transitions']} / {below['transitions']} | "
                    f"{below['through'] or 'н/д'} | {describe(below)} |")
    table = "\n".join(diag)
    counts = dict(nonempty=sum(c["transitions"] > 0 for c in cases.values()),
                  full=sum(c["transitions"] == c["total_transitions"] for c in cases.values()))
    example = next(r for r in boundary if r["year"] == "2019" and r["model"] == "M")
    low = cases[("2020", "BELOW")]
    instrument = next((r for r in low["reasons"] if r["code"] == "NO_SHARE"), None)
    if instrument:
        example_2020 = (f"На исполнении {low['first_block']} при глубине продаж {low['y']} USD и исходной цене "
                        f"{usd(instrument['price_cents']*10_000)} USD на ступени доступно ноль целых акций. "
                        f"Остановка относится к выпуску {instrument['security_id']} во всех трех книгах")
        depth = cases[("2020", "EQUAL")]["y"]
        status, _, extra, worst = ladder(instrument["qty"], instrument["price_cents"], instrument["limit_cents"], depth)
        if status == "PASS":
            example_2020 += (f". При {depth} USD на ступени доступна одна акция. Для H цена последней акции "
                             f"составляет {usd(worst*10_000)} USD при лимите {usd(instrument['limit_cents']*10_000)} USD, "
                             f"расход для {abs(instrument['qty'])} акций с изменением комиссии {usd(extra, 6)} USD")
    else:
        example_2020 = f"В 2020 году результат BELOW ограничивает {describe(low)}"
    difference = example["depth_delta_micro"]
    if difference is not None:
        example_2019 = (
            f"На общую дату {example['through']} капитал M равен {usd(example['equal_nav_micro'], 6)} USD при EQUAL "
            f"и {usd(example['below_nav_micro'], 6)} USD при BELOW. Разность BELOW минус EQUAL равна "
            f"{usd(difference, 6)} USD, просадка на тех же датах составляет {ratio(example['equal_dd'])} "
            f"и {ratio(example['below_dd'])} соответственно. Потеря {example['lost_transitions']} переходов "
            f"относится к горизонту, разность капитала на общей дате относится к издержкам на этом отрезке"
        )
    else:
        example_2019 = "Сравнение M между двумя глубинами в 2019 году UNKNOWN при отсутствии общего перехода"
    sales_example = ""
    timeline = cases[("2019", "EQUAL")]["series"]["B"]
    origin = next((row for row in timeline if row["pending_sell_extra_micro"]), None)
    release = next((row for row in timeline if row["settled_sell_extra_micro"]), None)
    if origin and release:
        extra = release["settled_sell_extra_micro"]
        sales_example = (f"Для B в 2019 году при EQUAL издержки первой продажи {usd(extra, 6)} USD "
                         f"уменьшают продажи к расчету с исполнения {origin['date']}. При наблюдаемом нуле "
                         f"{release['date']} эта сумма переносится в уменьшение кассы. "
                         "Перенос сохраняет общий вычет из NAV\n\n")
    retained = sum(value["recorded"] for value in coverage.values())
    submitted = sum(value["submitted"] for value in coverage.values())
    return f"""### Общий горизонт при ограниченной глубине покупки и продажи

Глубины $x$ и $y$ задают USD на один уровень одного выпуска по исходной цене $C$ в центах. Для своей стороны берем $D=x$ или $D=y$, на уровень приходится $k=\\lfloor100D/C\\rfloor$ целых акций. Расстояние между уровнями задано 1 б.п. от цены с округлением вверх до цента. Проверяется цена последней акции, касание лимита допустимо. Если $k=0$ для известной сделки, возникает FAIL на исполнении

Издержки покупки сразу уменьшают кассу. Издержки продажи до первого подтвержденного нуля уменьшают продажи к расчету, с этой даты уменьшают кассу. При сохранении стоимости акций и прав сумма четырех статей равна архивному NAV минус накопленные издержки покупки и продажи. Резерв проверяется по кассе сигнала с вычетом издержек строго прошлых пакетов. Текущие продажи и права остаются вне этого резерва

Для трех книг берем закрытия строго до первого FAIL или UNKNOWN. Все сравнения NAV и просадки внутри сценария используют одни даты и начальные 100 000 USD. Просадка равна максимуму $1-V_t/\\max_{{s\\le t}}V_s$. Есть {counts['nonempty']} непустых отрезков из {len(cases)} и {counts['full']} полных годовых сравнений. При нуле переходов NAV для сравнения и просадка UNKNOWN

| Год | EQUAL / BELOW, USD на уровень | Переходы EQUAL / BELOW | Последнее закрытие BELOW | Первое препятствие BELOW |
| --- | ---: | ---: | --- | --- |
{table}

{example_2019}

{example_2020}. Сокращение горизонта на границе может быть вызвано кассой на сигнале или ценовой доступностью уже на исполнении. Вторая причина не сводится к среднему сдвигу цены

{sales_example}В архиве {retained} записей исполнения на {submitted} подач. Остальные исполнения UNKNOWN, лимитный резерв включает и покупки без записи. Сравнение условно на охваченных количествах и наблюдаемом способе учета. Фактическая глубина, рыночное исполнение, поступление денег и последствия нового решения остаются UNKNOWN

[Общие отрезки](prefix.csv), [дневные компоненты](daily.csv), [парное сравнение глубин](boundary.csv), [автономное приложение](demo.html)
"""


def dump(data):
    return json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def write_csv(path, rows):
    iterator = iter(rows)
    first = next(iterator)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=first.keys(), lineterminator="\n")
        writer.writeheader()
        writer.writerow(first)
        writer.writerows(iterator)


def make_demo(data, scenarios, coverage):
    display = {}
    for year in YEARS:
        dates = data.dates[year]
        cases = {}
        for case in CASES:
            source = scenarios[(year, case)]
            item = compact(source)
            item["curves"] = {m: [[r["base_nav_micro"], r["nav_micro"]] for r in s] if item["transitions"] else []
                              for m, s in source["series"].items()}
            cases[case] = item
        display[year] = dict(dates=dates, coverage=coverage[year], cases=cases)
    payload = dump(dict(years=YEARS, cases=CASES, models=MODELS, display=display)).replace("<", "\\u003c")
    html = (HERE / "demo_template.html").read_text(encoding="utf-8")
    script = (HERE / "demo.js").read_text(encoding="utf-8")
    return html.replace("{{DATA}}", payload).replace("{{SCRIPT}}", script)


def run(root, output):
    data = read_archive(root / "research/hq_reviews/r99/shared")
    scenarios = {(year, case): analyze(data, year, case) for year in YEARS for case in CASES}
    coverage = {year: {k: sum(int(data.years[(year, m)][k]) for m in MODELS) for k in ("submitted", "recorded")}
                for year in YEARS}
    boundary = [row for year in YEARS for row in boundary_rows(scenarios[(year, "EQUAL")], scenarios[(year, "BELOW")])]
    summary = dict(base_sha=BASE, role="sol_2", coverage=coverage, scope="RECORDED_EXECUTIONS",
                   market={"status": "STOP", "reason": "Допущена условная статическая модель"},
                   actual_execution={"status": "UNKNOWN"}, scenarios=[compact(s) for s in scenarios.values()],
                   boundary=boundary)
    output.mkdir(parents=True)
    write_csv(output / "prefix.csv", (prefix_row(case, model) for case in scenarios.values() for model in MODELS))
    write_csv(output / "daily.csv", (r for case in scenarios.values() for series in case["series"].values() for r in series))
    write_csv(output / "boundary.csv", boundary)
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False) + "\n",
                                         encoding="utf-8")
    (output / "section.md").write_text(make_section(scenarios, boundary, coverage), encoding="utf-8")
    (output / "demo.html").write_text(make_demo(data, scenarios, coverage), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("Использование - run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]), Path(sys.argv[2]))

"""Воспроизведение расчетов Sol 2 на вымышленных контролях R84"""

import csv
from hashlib import sha256
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))

from control import Control, first_session_cut, remove_needed_price
from driver import MODELS, balance, calendar_grid, compare, drive


SOURCE = "81b694dcf6d45e695d8aee833869f148d0c20b93"
YEARS = ("2019", "2021")
R84 = Path("research/hq_reviews/r84")
R82 = Path("research/hq_reviews/r82")


def read_csv(path):
    with path.open(newline="", encoding="utf-8") as stream:
        return list(csv.DictReader(stream))


def load_inputs(root):
    manifest = root / R84 / "sol_2.sha256"
    versions = {}
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, name = line.split(maxsplit=1)
        if sha256((root / name).read_bytes()).hexdigest() != expected:
            raise ValueError(f"Вход не совпал с описью: {name}")
        versions[name] = expected
    return versions


def controls(root):
    calendar = read_csv(root / R82 / "shared/calendar.csv")
    schedule = read_csv(root / R82 / "shared/schedule.csv")
    for year in YEARS:
        rows = [row for row in calendar if row["year"] == year]
        dates, windows = calendar_grid(rows, year)
        expected = {row["signal"]: (row["next_session"], row["end"])
                    for row in schedule if row["year"] == year}
        if windows != expected:
            raise ValueError(f"Календарь не совпал с сеткой: {year}")
        case = json.loads((root / R84 / f"shared/control_{year}.json").read_bytes())
        yield year, case, rows, dates, windows


def baseline(root, case, calendar):
    return {model: drive(case, calendar, model, Control(root, calendar)) for model in MODELS}


def probes(root, case, calendar, dates, windows, paths):
    first_signal, second_signal = list(windows)[:2]
    first_open = dates[1]
    first_exit_open = windows[second_signal][0]
    outgoing = case["signals"][first_signal]["active"][0]
    missing_last = {when: row for when, row in case["sessions"].items() if when != dates[-1]}
    cases = (
        ("physical_prefix", first_session_cut(case, dates), None),
        ("initial_only", dict(case, through=dates[0], sessions={}, signals={}), None),
        ("bounded_full_input", dict(case, through=first_open), None),
        ("missing_last_session", dict(case, sessions=missing_last), None),
        ("missing_first_price", remove_needed_price(case, first_open, outgoing), None),
        ("missing_exit_price", remove_needed_price(case, first_exit_open, outgoing), None),
        ("failed_required_exit", case, outgoing),
    )
    for name, trial, refused in cases:
        callback = Control(root, calendar, refuse_exit=refused)
        path = drive(trial, calendar, "H", callback)
        matched = compare(dict(paths, H=path))
        last = path["days"][-1]["day"]["account"] if path["days"] else path["initial"]
        failed = sorted({code for row in path["days"] for code in row["day"]["failed_exits"]})
        last_op, last_call_date = callback.trace[-1][:2] if callback.trace else (None, None)
        yield dict(year=case["year"], case=name, model="H", through=trial.get("through"),
                   path_status=path["status"],
                   accepted=len(path["days"]), last_date=last["date"], last_nav_micro=last["nav_micro"],
                   last_call_op=last_op, last_call_date=last_call_date,
                   stop_op=path.get("stop_op"), stop_date=path.get("stop_date"), issues=path["issues"],
                   required_exit_failed=failed, outgoing_held=last["stock"].get(outgoing, 0),
                   B_accepted=len(paths["B"]["days"]), M_accepted=len(paths["M"]["days"]),
                   comparison_status=matched["status"], common_date=matched["last_date"],
                   common_transitions=matched["transitions"])


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def fmt(value, digits=6):
    return f"{value:.{digits}f}".replace(".", ",")


def usd(micro):
    return f"{micro / 1_000_000:,.2f}".replace(",", " ").replace(".", ",")


def section(years):
    header = """## Из чего складывается различие счетов при постоянных ценах

Учебный контроль использует два отдельных старта - 31 декабря 2018 и 31 декабря 2020 года. На каждом старте три вымышленных счета получают по 100 000 USD и проходят 252 перехода. Количества заданы тестовыми двойниками. Дневной учет выполняет принятый модуль R83. Все цены равны 10 USD за акцию, комиссия составляет 3 б.п. от исполненного номинала каждой стороны. Позиции на конец года сохраняются

Обозначим стоимость счета после закрытия через $N_t$, новое начисление через $E_t$, комиссию через $F_t$. Проверка каждой строки до микро-USD дает $N_t - N_{t-1} = E_t - F_t$. Право начисляется на входящее количество до исполнения. При выплате ранее начисленного требования сумма переходит в кассу. Таким же переносом учитывается доступность выручки от продаж. Смена состава влияет на будущие начисления и объем комиссий

Для $N_t, N_{t-1} > 0$ введем коэффициент
"""
    equation = r"""
$$
a_t =
\begin{cases}
\dfrac{\ln(N_t/N_{t-1})}{N_t-N_{t-1}}, & N_t \ne N_{t-1}, \\
1/N_{t-1}, & N_t = N_{t-1}
\end{cases}
$$
""".strip()
    body = """

Коэффициент переводит изменение NAV на одну денежную единицу в логарифмический рост. На каждом переходе $\\ln(N_t/N_{t-1}) = a_t E_t - a_t F_t$. Равенство сохраняется при нулевом чистом изменении, в том числе когда ненулевые вклады погашают друг друга. Для пары счетов суммируем отдельно разности $a_t E_t$ и $-a_t F_t$ на одной общей сетке. Умножение на 10 000 дает логарифмические б.п. Коэффициент каждой книги рассчитывается по ее собственным дневным NAV

Итоговые суммы трех двойников совпали по двум вымышленным календарям. Даты максимумов и минимумов сохранены отдельно в расчете

| Счет | Бумаги, USD | Свободная касса, USD | Права, USD | Расчеты, USD | NAV, USD | Макс. просадка, б.п. | Валовой оборот, % |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
""".strip("\n")
    lines = [header.rstrip(), "", equation, "", body]
    for model, result in years["2021"]["books"].items():
        items = [usd(result[f"{name}_micro"]) for name in
                 ("securities", "free_cash", "rights", "unsettled", "nav")]
        values = [*items, fmt(result["max_drawdown_bp"]), fmt(result["turnover_bp"] / 100, 2)]
        lines.append(f"| {model} | " + " | ".join(values) + " |")
    pair = years["2021"]["pairs"]["H-B"]
    rights, fees = (fmt(pair["attribution_bp"][name]) for name in ("earned", "fees"))
    lines.extend(["", f"На границе 31 декабря 2021 года разница H и B равна {usd(pair['nav_diff_micro'])} USD. "
                  f"Деление этой разницы на стартовые 100 000 USD дает {fmt(pair['initial_linear_diff_bp'], 2)} б.п. "
                  f"Из логарифма отношения двух конечных NAV получается {fmt(pair['log_diff_bp'])} б.п. "
                  f"Из них {rights} б.п. приходятся на начисления, {fees} б.п. на комиссии. "
                  "Расхождение с простым делением возникает из-за меняющейся базы логарифма",
                  "", "Валовой оборот включает покупки и продажи без комиссии и делится на стартовый NAV. "
                  "Максимальная просадка использует последовательность общих закрытий, включая исходную оценку. "
                  "При остановке одной книги общая дата ограничена последним подтвержденным закрытием этой книги. "
                  "Если общего перехода нет, сравнение остается UNKNOWN",
                  "", "Этот контроль устанавливает связь между учетными статьями и логарифмической разностью "
                  "при заданном движении вымышленного состава. Для выводов о трех политиках нужны "
                  "совместная сборка с доказанными решениями и отдельно допущенные рыночные наблюдения"])
    return "\n".join(lines) + "\n"


def reproduce(root, out):
    inputs = load_inputs(root)
    years, accounts, pairs, boundaries = {}, [], [], []
    for year, case, calendar, dates, windows in controls(root):
        paths = baseline(root, case, calendar)
        result = compare(paths)
        assert result["status"] == "OK" and result["transitions"] == 252
        years[year] = result
        for model, book in result["books"].items():
            initial = paths[model]["initial"]
            start = dict(date=initial["date"], **balance(initial, model),
                         before_nav_micro=initial["nav_micro"], gross_micro=0, earned_micro=0,
                         fees_micro=0, price_move_micro=0, earned_log_bp=0, fees_log_bp=0, price_move_log_bp=0)
            for record in [start, *book.pop("daily")]:
                accounts.append(dict(year=year, model=model, **record))
        for pair, row in result["pairs"].items():
            numbers = {key: value for key, value in row.items() if key != "attribution_bp"}
            pairs.append(dict(year=year, pair=pair, last_date=result["last_date"],
                              transitions=result["transitions"], **numbers,
                              **{f"{key}_log_bp": value for key, value in row["attribution_bp"].items()}))
        boundaries.extend(probes(root, case, calendar, dates, windows, paths))

    out.mkdir(parents=True, exist_ok=False)
    write_csv(out / "accounts.csv", accounts)
    write_csv(out / "pairs.csv", pairs)
    write_csv(out / "boundaries.csv", [
        dict(row, issues=json.dumps(row["issues"], ensure_ascii=False),
             required_exit_failed=" ".join(row["required_exit_failed"]))
        for row in boundaries
    ])
    summary = dict(source_sha=SOURCE, inputs_sha256=inputs, label="SYNTHETIC_TEST_DOUBLES",
                   years=years, probes=boundaries, policy_outcomes="UNKNOWN",
                   market_run="NOT_GRANTED", market_calls=0, optimizer_calls=0)
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, allow_nan=False)
                                      + "\n", encoding="utf-8")
    (out / "section.md").write_text(section(years), encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 3:
        raise SystemExit("python3.13 -I -B run.py КОРЕНЬ НОВЫЙ_КАТАЛОГ")
    reproduce(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))

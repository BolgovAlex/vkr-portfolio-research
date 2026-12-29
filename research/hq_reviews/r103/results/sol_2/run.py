"""Доступность на 600 сигналах и отдельные пробы учебного перехода"""

import csv
from decimal import Decimal
from fractions import Fraction
import json
from pathlib import Path
import sys


HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from availability import HORIZONS, calendar_index, calendar_schedule, completed_history, number, readiness, rows, shift, snapshots, span
from examples import simulate


BASE = "30aab08ef3d072174b981a27ac89838aca43eb7d"
MODES = ("ready_p", "ready_h60", "ready_mask")


def archive(package):
    source = package / "reference"
    calendar = calendar_index(rows(source / "calendar.csv"))
    official = list(rows(package / "shared/coverage.csv"))
    if len(official) != 600 or official[0]["signal"][:7] != "1971-12" or official[-1]["signal"][:7] != "2021-11":
        raise ValueError("STOP coverage/axis")
    terminal = calendar["2021-12"].signal
    frozen = snapshots(rows(source / "series.csv.gz"), calendar, terminal)
    last_signal = official[-1]["signal"]
    history = completed_history(rows(source / "after.csv.gz"), calendar, frozen, last_signal)
    calculated = []
    previous = None
    for reference in official:
        signal = reference["signal"]
        row = readiness(signal, calendar, frozen, history)
        if previous is not None and signal[:7] != shift(previous[:7],1):
            raise ValueError(f"STOP coverage/continuity/{signal}")
        previous = signal
        if row["return_month"] != reference["return_month"] or any(
            row[name] != number(reference[name]) for name in ("rows", "p", "h60", "full_mask")
        ):
            raise ValueError(f"STOP coverage/mismatch/{signal}")
        need = calendar.get(row["required_history_first"])
        row["required_prices_from"] = need.first253 if need is not None else None
        calculated.append(row)

    # Этот проход использует только расписание, после формирования всех срезов.
    schedule = calendar_schedule(rows(source / "after.csv.gz"), calendar)
    next_ready = dict.fromkeys(MODES)
    for row in reversed(calculated):
        entry, next_close = schedule.get(row["signal"], (None, None))
        row.update(entry_date=entry, next_closing=next_close, next_decision=next_close if next_close != terminal else None)
        for mode in MODES:
            row[f"next_{mode}"] = next_ready[mode]
            if row[mode] == 1:
                next_ready[mode] = row["signal"]
    differences = list(rows(source / "date_diff.csv"))
    gaps = [r["date"] for r in differences if r["xnys"] == "1" and r["in_archive"] == "0"]
    terminal_snapshot = frozen[terminal]
    boundary = dict(
        valuation_only=terminal, next_decision=None, rows=terminal_snapshot.rows,
        p=len(terminal_snapshot.p) if terminal_snapshot.status == "OK" else None,
        archive_calendar_sessions_without_prices=len(gaps),
        uncovered_first=min(gaps,default=None), uncovered_last=max(gaps,default=None),
        market_account_status="UNKNOWN",
    )
    witness = "1975-02-28"
    known = readiness(witness,calendar,frozen,history)
    cut_snap = {k:v for k,v in frozen.items() if k <= witness}
    cut_hist = {k:v for k,v in history.items() if k[:7] <= shift(witness[:7],-2)}
    # Значения после отсечки здесь намеренно непригодны для чтения.
    poisoned_snap = cut_snap | {"2021-12-31":None}
    poisoned_hist = cut_hist | {"2021-09-30":None}
    if known != readiness(witness,calendar,cut_snap,cut_hist) or known != readiness(
            witness,calendar,poisoned_snap,poisoned_hist):
        raise AssertionError("Будущее изменило доступность сигнала")
    return calculated, boundary, dict(status="PASS", signal=witness, h60=known["h60"])


def horizon_table(months):
    for years in HORIZONS:
        selection = months[-12*years:]
        out = dict(years=years, required=len(selection), first_signal=selection[0]["signal"],
                   last_signal=selection[-1]["signal"], market_status="UNKNOWN")
        for mode in MODES:
            out.update({f"{mode}_{key}": value for key, value in span(selection,mode).items()})
        out["conditional_raw_months"] = sum(r["rows"] is not None for r in selection)
        out["market_months_executed_r103"] = 0
        yield out


def write_csv(path, stats):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer=csv.DictWriter(stream, fieldnames=stats[0], lineterminator="\n")
        writer.writeheader()
        writer.writerows(stats)


def money(micro, digits=2):
    return f"{Decimal(micro)/1_000_000:,.{digits}f}".replace(",", " ").replace(".", ",")


def percent(value):
    ratio=Decimal(value.numerator)/Decimal(value.denominator)*100
    return f"{ratio:.2f}".replace(".", ",")


def section(months, windows, terminal, evidence, loss):
    template = "| {years} | {required} | {p} | {h} | {m} |"
    table = "\n".join(template.format(years=r["years"],required=r["required"],p=r["ready_p_ready"],
                                      h=r["ready_h60_ready"],m=r["ready_mask_ready"]) for r in windows)
    whole=windows[-1]
    d, j = evidence["december"], evidence["january"]
    early = months[0]
    return f"""### Доступность длинной истории и учебный переход счета

Для управления с января 1972 года первый сигнал приходится на {whole['first_signal']}. Для H60 ему нужны ключи того же периода членства начиная с {early['required_history_first']}, ценовое окно для первого исторического примера начинается {early['required_prices_from']}. Первый отсутствующий состав приходится на {early['first_missing_history_month']}. В календарной сверке {terminal['archive_calendar_sessions_without_prices']} сессий без записей любого ряда архива в 1965-1967 годах. Наличие календаря само по себе не подтверждает цены или состав

Ряд входит в P при 253 пригодных парах закрытий и отсутствии известного конфликта на сигнале. Для H60 пересекаются текущие пары «ряд, период включения» и такие же пары в каждом месяце от $t-61$ до $t-2$. Для исторического месяца нужна скорректированная конечная отметка с тем же периодом членства, причем конец строго раньше сигнала. В дополнительном режиме все окна от $t-61$ до $t$ проходят внутри области маски с 1990 года. Уровень в 16 серий проверяется отдельно в каждом режиме. Календарь экранных дат присоединен после фиксации срезов и не меняет пул

| Лет | Нужно решений | P от 16 | H60 от 16 | H60 от 16 с полной маской |
| --- | ---: | ---: | ---: | ---: |
{table}

На 50-летнем окне P проходит на всех 600 датах. H60 впервые подтвержден {whole['ready_h60_first_ready']}, до него 38 дат имеют статус UNKNOWN из-за недостающего состава. Остаются 562 месяца подряд, включая 46 полных лет по месяцам управления. Полная область маски впервые доступна {whole['ready_mask_first_ready']}, остается 311 месяцев подряд и 25 полных календарных лет. Из 289 дат между P и самым строгим режимом 38 относятся к требованию совместного прошлого ({percent(loss['history_fraction'])}% потерь), еще 251 к границе маски среди дат с H60 ({percent(loss['mask_fraction'])}%). Маска задает календарную область проверки неторговых дней, полнота источника остается UNKNOWN

Для 25-летнего окна обе диагностические границы проходят все 300 сигналов. Дата {terminal['valuation_only']} служит только контрольной оценкой после ноября. Следующего решения внутри опыта нет. Подтверждение идентичности выпуска, исторической версии и готовности широкого рынка остается UNKNOWN

Учебный шаг использует $V=C+A+R+S$, где $C$ - касса, $A$ - продажи к расчету, $R$ - права, $S$ - акции по отметкам. В примере декабря прежние требования поднимают кассу открытия до {money(d['opening'])} USD. Продажа дает {money(d['sale'])} USD к расчету, новые права составляют {money(d['earned'])} USD. Касса закрытия сохраняет {money(evidence['december_state']['cash'])} USD, NAV равен {money(d['nav_after'])} USD. После сохранения и загрузки состояния январь открывается с {money(j['opening'])} USD. Покупка A по 10,01 USD стоит с комиссией {money(j['paid'],6)} USD, NAV закрытия составляет {money(j['nav_after'],6)} USD. Изменение цены на 10,02 USD меняет исполнение, вход цели H сохраняется. Политика B получает альтернативный код DU при тех же входящем NAV и позиции

Это два перехода на заранее заданных ответах функций, отдельные пробы сохраняют STOP и UNKNOWN. Ни рыночного счета, ни общего учебного прохода из 300 месяцев в роли не выполнялось. Реальная доходность и готовность длинной программы остаются UNKNOWN

[Даты и причины](months.csv), [горизонты](windows.csv), [учебные шаги](steps.csv), [сводка](summary.json), [автономное демо](demo.html)
"""


def make_demo(months, windows, boundary):
    data = json.dumps(dict(months=months,windows=windows,terminal=boundary), ensure_ascii=False,
                      allow_nan=False, separators=(",",":")).replace("<","\\u003c")
    html = (HERE / "demo_template.html").read_text(encoding="utf-8")
    script = (HERE / "demo.js").read_text(encoding="utf-8")
    return html.replace("{{DATA}}",data).replace("{{SCRIPT}}",script)


def encode(value):
    if isinstance(value,Fraction):
        return str(value)
    raise TypeError(type(value).__name__)


def run(root, output):
    package = root / "research/hq_reviews/r103"
    months, boundary, isolation = archive(package)
    windows = list(horizon_table(months))
    saved, evidence = simulate(package / "shared")
    whole = windows[-1]
    history_loss = whole["ready_p_ready"]-whole["ready_h60_ready"]
    mask_loss = whole["ready_h60_ready"]-whole["ready_mask_ready"]
    total = history_loss+mask_loss
    loss = dict(history_months=history_loss, additional_mask_months=mask_loss,
                history_fraction=Fraction(history_loss,total), mask_fraction=Fraction(mask_loss,total))
    summary = dict(base_sha=BASE, role="sol_2", windows=windows, terminal=boundary, availability_isolation=isolation,
                   nested_losses=loss, test=evidence,
                   market={"status":"STOP","reason":"Допущены только диагностика и короткие пробы TEST"},
                   market_years={"status":"UNKNOWN"}, market_performance={"status":"UNKNOWN"})
    output.mkdir(parents=True)
    write_csv(output/"months.csv",months)
    write_csv(output/"windows.csv",windows)
    write_csv(output/"steps.csv",[dict(month=date,scope="TEST_STUB",**evidence[key]) for date,key in
                                (("2020-12","december"),("2021-01","january"))])
    (output/"checkpoint.json").write_text(saved+"\n",encoding="utf-8")
    (output/"summary.json").write_text(json.dumps(summary,ensure_ascii=False,indent=2,allow_nan=False,
                                                  default=encode)+"\n",encoding="utf-8")
    (output/"section.md").write_text(section(months,windows,boundary,evidence,loss),encoding="utf-8")
    (output/"demo.html").write_text(make_demo(months,windows,boundary),encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv)!=3:
        raise SystemExit("Использование - run.py КОРЕНЬ НОВЫЙ_ВЫХОД")
    run(Path(sys.argv[1]),Path(sys.argv[2]))

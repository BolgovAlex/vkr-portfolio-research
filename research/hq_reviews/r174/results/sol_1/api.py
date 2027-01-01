"""Реестр опубликованных опытов M01-M04 и границы их применения"""

import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))

from r174 import feed


PREFIX = "research/completion/"
BRIDGE = PREFIX + "m01_s01_control_bridge/"
LONG = PREFIX + "m03_long_common/"
WIDE = PREFIX + "m03_wide_development/"
REPLAY = PREFIX + "m03_s01_monthly_replay/"
REPAIR = PREFIX + "m03_s01_monthly_replay_r2/"
FEE = PREFIX + "m03_fee_sensitivity/"
GRID = PREFIX + "m03_fee_grid/"
FORECAST = PREFIX + "m04_forecast_pair/"
HISTORY = PREFIX + "m04_historical_forecast_pair/"
KELLY = PREFIX + "m04_kelly_pair/"
S01 = "research/stage_close/s01/README.md"
FEE_NOTE = "research/hq_reviews/r73/FEES_SCOPE.md"
MODES = ("cash", "equal", "markowitz", "kelly", "markowitz_quarterly")


def _event(event, unit, status, scope, spec, refs, why):
    return dict(event=event, unit=unit, status=status, scope=scope, spec=spec, refs=list(refs), why=why)


def _json(docs, name):
    return json.loads(docs[name])


def _find(docs, path, pattern):
    match = re.search(pattern, docs[path], re.I | re.M)
    feed.require(match is not None, "Не подтвержден фрагмент описи")
    return match


def _bridge(docs):
    protocol, summary = BRIDGE + "protocol.json", BRIDGE + "summary.json"
    transition, note = BRIDGE + "transition_protocol.json", BRIDGE + "README.md"
    plan = _json(docs, protocol)
    result = _json(docs, summary)
    solves = sum(len(law) for date in result["target_snapshots"] for law in date["solved"].values())
    feed.require(
        plan["completed_cohorts"] == 24 and plan["mean_shrinkage"] == 0.5 and plan["commission_bps_per_side"] == 10
        and not result["held_portfolio_performance_computed"] and solves > 0,
        "Снимки M01",
    )
    starts = _json(docs, transition)["initial_states"]
    transitions = int(_find(docs, note, r"Всего проведено (\d+) расчетов").group(1))
    feed.require(transitions == len(starts) * 2 * (len(plan["markowitz_gamma"]) + 1), "Переход M01")
    return [
        _event("m01_cash_targets", "m01_cash_targets", "LOCAL", "OUT", {}, (protocol, summary),
               f"target_snapshots подтверждает {solves} отдельных расчетов из денег, на каждом сигнале состояние задается заново"),
        _event("m01_held_targets", "m01_held_targets", "LOCAL", "OUT", {}, (transition, note),
               f"initial_states и отчет подтверждают {transitions} целей от прежних количеств без передачи исполнения в следующее решение"),
    ]


def _replay(docs):
    plan = REPLAY + "protocol.json"
    repair = REPAIR + "protocol.json"
    result = REPAIR + "comparison.json"
    before, after = _json(docs, plan), _json(docs, repair)
    fee, gammas = before["fee_bps_per_side"], before["control_gamma_grid"]
    comparisons = _json(docs, result)
    shelf = comparisons["kelly_against_each_markowitz_gamma"]
    feed.require(
        fee == 10 and set(shelf) == {str(gamma) for gamma in gammas} and after["previous"] == plan
        and "24-month" in before["forecast_source"] and "preserve" in after["selection"].lower()
        and f"width-{before['fallback_roster_width']}" in after["selection"]
        and comparisons["candidate_or_gamma_selected"] is False,
        "Протокол S01",
    )
    starts, repeats = [], []
    for gamma in gammas:
        first = REPLAY + f"gamma_{gamma}_summary.json"
        second = REPAIR + f"gamma_{gamma}_summary.json"
        r1, r2 = _json(docs, first), _json(docs, second)
        methods = {"markowitz", "kelly"} if gamma == before["kelly_repeated_only_at"] else {"markowitz"}
        feed.require(
            all(x["gamma"] == gamma and x["execution_fee_bps"] == fee and set(x["methods"]) == methods
                for x in (r1, r2))
            and set(r2["original_prefix_verified"]) == methods
            and r2["retained_isrg_evidence"]["valuation_only_marks"] > 0
            and r2["retained_isrg_evidence"]["cash_events_added"] == 0
            and r2["retained_isrg_evidence"]["trade_keys_added"] == 0,
            "Тождество версии S01",
        )
        for method in sorted(methods, reverse=True):
            spec = dict(method=method, forecast="historical", lookback_months=24, universe="broad",
                        shares="whole", fee_bp=fee, rule="monthly")
            if method == "markowitz":
                spec["gamma"] = gamma
            unit = f"s01_m_{gamma}" if method == "markowitz" else "s01_kelly"
            old, new = r1["methods"][method], r2["methods"][method]
            prefix = r2["original_prefix_verified"][method]
            feed.require(
                old["fills"] > 0 and new["fills"] > 0 and new["stop"] is None
                and prefix["daily_marks_verified"] > 0 and prefix["orders_fills_unchanged"]
                and prefix["entire_initial_decisions_unchanged"]
                and len(shelf[str(gamma)]["complete_post_execution_periods"]) == r2["completed_common_months"],
                "Проверка префикса S01",
            )
            if old["stop"] is None:
                status, why = "RUN", "methods.fills подтверждает собственную траекторию до границы окна"
            else:
                feed.require(old["stop"]["reason"] == "missing_fresh_close", "Причина остановки")
                status, why = "ERROR", "methods.stop подтверждает старт и остановку из-за пропуска оценки удерживаемой позиции"
            starts.append(_event(unit + "_r1", unit, status, "IN", spec, (plan, first, LONG + "README.md"), why))
            repeats.append(_event(
                unit + "_r2", unit, "REPEAT", "IN", spec, (first, second, repair, result),
                f"original_prefix_verified подтверждает сохранение решений и сделок, новый слой идет только в оценку, "
                f"в сравнении {r2['completed_common_months']} завершенных общих интервалов",
            ))
    return starts, repeats


def _baseline_spec(mode, fee, whole=False):
    if mode == "cash":
        return dict(method="cash")
    method = mode.split("_", 1)[0]
    spec = dict(method=method, universe="broad", fee_bp=fee)
    if mode in ("kelly", "markowitz"):
        spec["forecast"] = "historical"
    if mode != "markowitz_quarterly":
        spec["rule"] = "monthly"
    if whole:
        spec["shares"] = "whole"
    return spec


def _fee_variants(docs):
    baseline = int(_json(docs, LONG + "protocol.json")["fee_bps_per_side"])
    ten_plan, ten_out = FEE + "protocol.json", FEE + "summary.json"
    grid_plan, grid_out = GRID + "protocol.json", GRID + "summary.json"
    ten, grid = _json(docs, ten_plan), _json(docs, grid_plan)
    summary = _json(docs, ten_out)
    grid_rows = _json(docs, grid_out)["runs"]
    feed.require(
        baseline == ten["reference_bps_per_side"] == grid["reference_bps_per_side"]
        and "optimizer" in ten["treatment"] and "allocation objective" in grid["treatment"]
        and set(grid_rows) == set(map(str, grid["fee_grid_bps_per_side"])),
        "Сетка тарифов M03",
    )
    rate_rows = [(ten["rerun_bps_per_side"], summary,
                  {k: m["stop"] for k, m in summary["rerun"]["methods"].items()}, ten_plan, ten_out)]
    rate_rows.extend(
        (rate, grid_rows[str(rate)], grid_rows[str(rate)]["rerun"]["stops"], grid_plan, grid_out)
        for rate in grid["fee_grid_bps_per_side"]
    )
    rows = []
    for rate, item, stops, protocol, results in rate_rows:
        feed.require(
            rate != baseline and item["optimizer_fee_bps_per_side"] == item["execution_fee_bps_per_side"] == rate
            and item["rerun"]["common_marks"] > 0 and set(stops) == {"markowitz", "kelly"}
            and set(item["matching_selection_draw_receipts"]) == set(stops),
            "Собственные счета при новом тарифе",
        )
        for method in sorted(stops, reverse=True):
            unit = f"m03_fee_{rate}_{method}"
            rows.append(_event(
                unit, unit, "ERROR" if stops[method] is not None else "RUN", "MAYBE",
                _baseline_spec(method, rate, whole=True), (protocol, results, LONG + "protocol.json"),
                "optimizer_fee_bps_per_side и execution_fee_bps_per_side равны, rerun подтверждает собственный счет. "
                "Это отдельная чувствительность на прежней постановке M03, принадлежность к основному протоколу S01 не подтверждена",
            ))
    return rows


def _long_series(docs):
    note, plan = LONG + "README.md", LONG + "protocol.json"
    entry = WIDE + "README.md"
    fee = int(_json(docs, plan)["fee_bps_per_side"])
    _find(docs, note, r"Все пять веток имеют (\d+) общие дневные отметки")
    _find(docs, note, r"Составы не пересчитывались после проверки событий")
    _find(docs, entry, r"При запуске широкой равновзвешенной политики[^\n]*Первая остановка")
    equal_marks = int(_find(docs, entry, r"счет с независимой сверкой прошел (\d+) дневную отметку").group(1))
    equal_spec = _baseline_spec("equal", fee, whole=True)
    rows = [
        _event("m03_2017_equal", "m03_2017_equal", "ERROR", "MAYBE", equal_spec, (entry, plan),
               "Раздел о входе в длинный календарь подтверждает начатый счет равных весов и первую остановку на выплате"),
        _event("m03_2017_equal_early_repair", "m03_2017_equal", "REPEAT", "MAYBE", equal_spec, (entry, plan),
               f"После сверки выплат тот же вход равных весов прошел {equal_marks} отметку и снова остановился на сроке выплаты"),
    ]
    for mode in MODES:
        extra = " Квартальное расписание включает риск-триггер между кварталами" if mode == "markowitz_quarterly" else ""
        unit = "m03_2017_" + mode
        rows.append(_event(
            unit + "_repaired" if mode == "equal" else unit, unit,
            "REPEAT" if mode == "equal" else "RUN", "OUT" if mode == "cash" else "MAYBE",
            _baseline_spec(mode, fee, whole=True), (plan, note, entry) if mode == "equal" else (plan, note),
            "Таблица «Итог» подтверждает отдельный счет на общем длинном окне и исполнение M03." + extra,
        ))
    versions = (
        ("Строгая исходная запись", "Первый общий выпуск остановился на сроке выплаты"),
        ("Денежные выплаты с отдельной", "Вторая редакция дошла до нового события по удерживаемому выпуску и праву"),
        ("Подтвержденные сплиты", "Третья редакция остановилась на недостающей оценке остатка"),
        ("Продолжение учета удерживаемой", "Последняя редакция закрывает расчет после восстановления отметки и связи выпуска"),
    )
    for index, (label, why) in enumerate(versions):
        size = int(_find(docs, note, rf"^\| {label}[^|]*\|[^|]*\|\s*(\d+)").group(1))
        if index + 1 == len(versions):
            feed.require(size == _json(docs, plan)["target_completed_months"], "Длина длинного окна")
        rows.append(_event(
            f"m03_long_record_{index + 1}", "m03_long_editions",
            "ERROR" if index == 0 else "REPEAT", "OUT", {}, (note, plan),
            f"Общая таблица выпусков, {size} завершенных интервалов. {why}. Разбивки запусков по методам для этой редакции нет",
        ))
    return rows


def _wide_series(docs):
    plan, note = WIDE + "protocol.json", WIDE + "README.md"
    first, last = WIDE + "summary.json", WIDE + "year_end_summary.json"
    protocol = _json(docs, plan)
    start, finish = (_json(docs, path)["pvh_cases"] for path in (first, last))
    feed.require(set(start) == set(finish) and len(start) == 2 and "same four policies" in protocol["scope"], "Датировки M03")
    fee = int(_find(docs, note, r"Издержки составляют (\d+) б\.п\. за сторону").group(1))
    _find(docs, plan, r"stopped the first batch")
    _find(docs, note, r"Заявки, сделки и дневной учет до 16 ноября точно совпали")
    intermediate = int(_find(docs, note, r"Общий счет дошел до \*\*(\d+) отметок").group(1))
    rows, repeats = [], []
    for index, version in enumerate(sorted(start), 1):
        a, b = start[version], finish[version]
        feed.require(
            not a["complete"] and b["complete"] and a["common_marks"] < intermediate < b["common_marks"]
            and set(a["methods"]) == set(b["methods"]) == set(MODES),
            "Выпуски M03",
        )
        for mode in MODES:
            unit = "m03_2020_" + mode
            spec = _baseline_spec(mode, fee)
            scope = "OUT" if mode == "cash" else "MAYBE"
            stopped = a["methods"][mode]["stop"] is not None
            if stopped:
                start_why = "pvh_cases.methods.stop сохраняет остановку на неподтвержденных денежных условиях"
            else:
                start_why = "pvh_cases.methods подтверждает начатый счет на общем префиксе"
            if mode == "markowitz_quarterly":
                start_why += ". Квартальный график дополнен отдельным риск-триггером"
            if index > 1:
                start_why += ". Альтернативная датировка события сохраняет правила"
            rows.append(_event(
                f"{unit}_pvh{index}", unit, ("ERROR" if stopped else "RUN") if index == 1 else "REPEAT",
                scope, spec, (plan, first, note), start_why,
            ))
            feed.require(b["methods"][mode]["stop"] is None, "Последний выпуск M03")
            repeats.append(_event(
                f"{unit}_pvh{index}_repair", unit, "REPEAT", scope, spec, (first, last, note),
                f"pvh_cases.methods и отчет подтверждают повтор до {b['common_marks']} общих отметок "
                f"после дополнения прав с сохранением префикса в {intermediate} отметки",
            ))
    rows.append(_event(
        "m03_2020_first_stop", "m03_2020_first_stop", "ERROR", "OUT", {}, (plan, first),
        "action_budget сохраняет остановку первого технического выпуска на неустановленной выплате. "
        "Отдельного паспорта сочетаний, успевших начаться именно в этой партии, в описи нет",
    ))
    rows.append(_event(
        "m03_2020_intermediate", "m03_2020_intermediate", "ERROR", "OUT", {}, (note, first, last),
        f"Промежуточный общий префикс двух трактовок достиг {intermediate} отметки и уперся в учет нового права. "
        "Сводка по отдельным старым остановкам этой редакции отсутствует, отдельные комбинации не выделены",
    ))
    return rows, repeats


def _forecast_reports(docs):
    forecast, history, run = FORECAST + "summary.json", HISTORY + "summary.json", KELLY + "summary.json"
    forecast_plan, history_plan, run_plan = (group + "protocol.json" for group in (FORECAST, HISTORY, KELLY))
    initial, historical, comparison = (_json(docs, path) for path in (forecast, history, run))
    rp, hp = _json(docs, run_plan), _json(docs, history_plan)
    feed.require(
        len(initial["months"]) == _json(docs, forecast_plan)["signal_count"]
        and hp["scope_flags"]["no_portfolio_execution"]
        and historical["evaluation_months"] > 0
        and set(comparison["outcomes"]) == {rp["control"], rp["candidate"]}
        and comparison["all_requested_sessions"] and comparison["primary_ml_admitted"] is False,
        "Два вида опыта M04",
    )
    rows = [
        _event("m04_forecast_metrics", "m04_forecast_metrics", "LOCAL", "OUT", {}, (forecast_plan, forecast),
               f"months подтверждает прогнозный отчет на {len(initial['months'])} сигналах, счет в этой сводке отсутствует"),
        _event("m04_history_metrics", "m04_history_metrics", "LOCAL", "OUT", {}, (history_plan, history),
               "evaluation_months и no_portfolio_execution подтверждают оценку исторического прогноза против ml_joint без портфельного запуска"),
    ]
    for arm in (rp["control"], rp["candidate"]):
        outcome = comparison["outcomes"][arm]
        feed.require(outcome["fill_count"] > 0 and comparison["common_marks"] > 0, "Собственный счет M04")
        unit = f"m04_{arm}"
        rows.append(_event(
            unit, unit, "RUN", "MAYBE", dict(method="kelly", rule="monthly"), (run_plan, run, KELLY + "README.md"),
            f"outcomes подтверждает исполнение и собственный счет на {comparison['common_marks']} общих отметках. "
            f"Ветка {arm} меняет только центрированный прогноз. Это чувствительность S09, допуска основного ML по S05 нет",
        ))
    return rows


def collect(docs):
    """Извлечь факты из выбранной описи без чтения файлов или расчета бюджета"""
    local = _bridge(docs)
    starts, replay_repeats = _replay(docs)
    fees = _fee_variants(docs)
    long = _long_series(docs)
    wide, rights_repeats = _wide_series(docs)
    forecast = _forecast_reports(docs)
    _find(docs, FEE_NOTE, r"при сохраненных заявках")
    fixed = _event(
        "r73_fixed_orders", "r73_fixed_orders", "FIXED", "OUT", {}, (FEE_NOTE,),
        "В разделе о смене комиссии приведена одна проверка доступных денег при сохраненных заявках. "
        "Этот документ цитирует итог отдельного расчета, полного журнала в описи нет",
    )
    evidence = [
        _event("m03_price_causality", "m03_price_causality", "TEST", "OUT", {}, (LONG + "README.md",),
               "Проверка причинности меняет будущее закрытие и условное исполнение при уже заданной заявке"),
        _event("m03_wide_price_causality", "m03_wide_price_causality", "TEST", "OUT", {}, (WIDE + "README.md",),
               "В широком опыте контроль будущей цены сохраняет уже сформированные заявки"),
        _event("m04_causality", "m04_causality", "TEST", "OUT", {}, (KELLY + "summary.json",),
               "future_close_test и identical_forecast_test контролируют сохранение заявок до входа и равенство при одном прогнозе"),
    ]
    events = local + long + wide + rights_repeats + fees + [fixed] + starts + replay_repeats + forecast + evidence
    feed.validate(events, docs)
    return dict(
        events=events,
        gaps=[
            "По M02 в описи только ссылки из общих документов. Нужен журнал, связывающий допуск и собственные старты",
            "У тарифных ветвей старого M03 нет подтвержденного гамма в итоговых записях и нет связки со входами и допуском основного S01",
            "Нужны паспорта тождества конфигураций на окнах M03 2017 и 2020 и полные журналы по методам для промежуточных редакций",
            "У трех исправленных контролей S01 доступен короткий условный счет. Нужны общий будущий протокол, проверка цен и исполнения, полный адаптивный годовой риск и сверка границ окна",
            "Для M04 нужна связь эксперимента чувствительности S09 со списанием S01 и подтвержденный допуск S05 для основной роли ML",
        ],
        finding=dict(
            gamma_values=len({e["spec"]["gamma"] for e in starts if "gamma" in e["spec"]}),
            fee_changed_starts=len(fees),
            fixed_order_revaluations=1,
            data_correction_repeats=len(replay_repeats) + len(rights_repeats) + sum(
                e["status"] == "REPEAT" and e["unit"] == "m03_2017_equal" for e in long
            ),
            s01_original_starts=len(starts),
            s01_original_stops=sum(e["status"] == "ERROR" for e in starts),
            s01_10bps_completed_controls=sum(e["spec"]["method"] == "markowitz" for e in replay_repeats),
            m04_own_trajectories=sum(e["status"] == "RUN" for e in forecast),
            m04_forecast_reports=sum(e["status"] == "LOCAL" for e in forecast),
        ),
    )

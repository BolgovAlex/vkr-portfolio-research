"""Опись Astra по открытым документам S07, S09, K01 и H22"""

import csv
import io
import json
import re
import sys
from itertools import product
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3]))
from r174 import feed

S01 = "research/stage_close/s01/README.md"
S07 = "research/stages/s07/base/"
S09 = "research/stages/s09/conditional_path_2020/"
K01 = "research/algorithm_growth/kelly_shape/"
H22 = "research/algorithm_growth/rebalance/"
R136 = "research/hq_reviews/r136/SCOPE.md"
R73 = "research/hq_reviews/r73/FEES_SCOPE.md"


def _check(ok):
    feed.require(ok, "Изменение опоры реестра")


def _has(text, *tokens):
    _check(all(token in text for token in tokens))


def _event(unit, scope, status, spec, refs, why, suffix=""):
    return dict(event=unit + suffix, unit=unit, scope=scope, status=status,
                spec=spec, refs=refs, why=why)


def _s07(docs, events, finding):
    protocol, buffer, readme = [S07 + p for p in (
        "protocol.json", "buffer_protocol.json", "README.md")]
    p, b = json.loads(docs[protocol]), json.loads(docs[buffer])
    _has(p["scope"], "цены синтетические")
    _has(p["working_rules"], "не выбирается")
    _has(docs[readme], "общим синтетическим путям", "Все 23 конфигурации",
         "обязательное восстановление", "90% от этих лимитов")
    _has(docs[R73], "23 строки", "еще шесть строк")
    _has(docs[R136], "23 и 6 строк", "искусственные траектории")
    _check(set(p["methods"]) == {"cash", "kelly", "markowitz", "equal"})
    rules = p["rule_grid"]
    _check({k: v["threshold"] for k, v in rules.items()} == {
        "calendar": 0, "band_02": 0.02, "band_05": 0.05, "utility_0": 0,
        "utility_5bp": 0.0005, "utility_10bp": 0.001})
    grid = p["base_grid"]
    _has(grid, "четыре календарные политики при 0, 10, 50", "шесть правил Келли при 10",
         "Band 2 п.п. и Utility 5 б.п. дополнительно при 0, 50",
         "Календарный Келли дополнительно при 5, 25", "Всего 23")
    # Объединение убирает общее вхождение календарного Келли при 10 б.п.
    base = set(product(p["methods"], ["calendar"], [0, 10, 50]))
    base.update(product(["kelly"], rules, [10]))
    base.update(product(["kelly"], ["band_02", "utility_5bp"], [0, 50]))
    base.update(product(["kelly"], ["calendar"], [5, 25]))
    extra = set(product([b["method"]], b["rules"], b["fees_bps"]))
    _check(len(base) == 23 and len(extra) == 6 and extra <= base
           and b["target_fraction_of_hard_limits"] == 0.9)
    _check(len(p["origins"]) * p["paths_per_origin"] * p["steps_per_path"]
           * len(base) == 828)
    _has(docs[readme], "828 оценок NAV", "На трех срезах совпали хеши")
    pre = [S07 + n for n in ("preflight.json", "preflight_run01.json", "buffer_preflight.json")]
    a, first, last = (json.loads(docs[k]) for k in pre)
    _check(a["protocol_id"] == first["protocol_id"] == p["id"]
           and a["inputs"] == first["inputs"] == last["inputs"])
    for label, combos, source in [("base", base, protocol), ("buffer", extra, buffer)]:
        for method, rule, fee in sorted(combos):
            why = ("base_grid и rule_grid, синтетическое исполнение на общих путях"
                   if label == "base" else
                   "rules и fees_bps, синтетическая проверка цели с запасом до лимита")
            spec = {"method": method}
            if method == "markowitz":
                spec["gamma"] = p["markowitz_gamma_for_controls"]
            if rule != "calendar":
                spec["rule"] = rule
            events.append(_event(
                f"s07_{label}_{method}_{rule}_{fee}", "OUT", "TEST",
                spec, [source, readme, R73, R136], why))
    replay = S07 + "replay_check.json"
    rec = json.loads(docs[replay])
    _check(rec["status"] == "exact_rows_replayed"
           and all(c["matched_rows"]["paths"] == 1 for c in rec["checks"]))
    events.append(_event("s07_checks", "OUT", "TEST", {}, [replay, *pre],
                         "checks сверяет выбранные пути, одинаковые inputs в описях подготовки не доказывают новые старты"))
    events.append(_event("s07_slices", "OUT", "LOCAL", {}, [readme, protocol],
                         "S07.1, общие матрицы на трех срезах и четыре метода, отдельные цели без переноса счета"))
    _has(grid, "Марковица 1 и 10 остаются сравнением S09")
    for gamma in p["markowitz_gamma_grid_for_s09"]:
        if gamma != p["markowitz_gamma_for_controls"]:
            events.append(_event(f"s07_gamma_{gamma}", "OUT", "PLAN",
                                 dict(method="markowitz", gamma=gamma), [protocol],
                                 "base_grid откладывает настройку для S09, связи с фактом расчета именно этой гаммы нет"))
    finding.update(s07_base_planned=len(base), s07_buffer_planned=len(extra),
                   s07_planned=len(base) + len(extra), s07_rule_grid=len(rules),
                   s07_replay_checks=len(rec["checks"]),
                   s07_proven_development_starts=sum(
                       r["scope"] == "IN" for r in events if r["unit"].startswith("s07_")))


def _main(docs, events, finding):
    protocol, table, attempts, readme = [S09 + n for n in (
        "protocol.json", "summary.csv", "attempts.jsonl", "README.md")]
    p = json.loads(docs[protocol])
    rows = list(csv.DictReader(io.StringIO(docs[table])))
    cases = {c["name"]: c for c in p["cases"]}
    _check(len(rows) == len(cases) == p["max_cases"] == 11 and
           {r["case"] for r in rows} == set(cases) and p["stage"] == "development")
    _check(all(re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", r["terminal_nav_usd"])
               and int(r["marks"]) == 254 for r in rows))
    _check(len({(r["common_first_mark"], r["common_last_mark"]) for r in rows}) == 1)
    _check([r["case"] for r in rows if int(r["fills"]) == 0] == ["cash"])
    _has(p["execution"], "whole shares", "3 bps per side", "Quarterly trades only")
    _has(docs[readme], "Все 11 политик прошли 254", "целые акции", "57 отказов",
         "номинальные цены", "фактические для модели количества")
    _has(p["forecast_alternative"], "Change only", "half-life of 63")
    _has(docs[S01], "включая ошибки", "денежная позиция")
    log = [json.loads(s) for s in docs[attempts].splitlines() if s.strip()]
    _check([(r["attempt"], r["mode"], r["status"]) for r in log] == [
        (1, "run", "failed_before_first_fit"), (2, "run", "complete"),
        (3, "check", "complete"), (4, "run", "complete"), (5, "check", "complete")])
    _check(all(r["primary_cases"] == len(rows) for r in log[1:]))
    _has(log[0]["cause"], "cash optimizer", "None")
    _has(log[0]["correction"], "certificate")
    _check(log[3]["same_csvs_as_attempt_2"] is True)
    _has(log[3]["change"], "zero fills")
    refs = [protocol, table, attempts, readme, S01]
    specs = {}
    base = cases["path_log"]
    changed = {"constitution": "identifier", "frequency": "quarterly", "forecast": "recent_mean"}
    for name, c in cases.items():
        spec = dict(method=c["allocation"], rule=c["frequency"])
        if name != "cash":
            spec.update(forecast=c["forecast"], universe=c["constitution"],
                        fee_bp=3, shares="whole")
        specs[name] = spec
    _check(len({tuple(s.items()) for s in specs.values()}) == len(cases))
    _check(base["allocation"] == "path_log" and base["frequency"] == "monthly"
           and base["constitution"] == "low_volatility" and base["forecast"] == "historical")
    for field, value in changed.items():
        _check(cases["path_log_" + value] == {**base, "name": "path_log_" + value, field: value})
    _check(cases["cash"]["allocation"] == "cash")
    events.append(_event("s09_cash", "MAYBE", "ERROR", specs["cash"], refs,
                         "attempt 1, отказ до первой подгонки при чтении пустого сертификата денежного контроля. Доказан старт, но нет сделок, принадлежность контроля к квоте спорна", ".1"))
    for entry in log[1:]:
        num = entry["attempt"]
        if entry["mode"] == "check":
            _check(entry["csvs_match"] and entry["receipt_matches"])
            events.append(_event(f"s09_check_{num}", "OUT", "TEST", {}, [attempts],
                                 f"attempt {num}, сверка CSV и квитанции всех вариантов"))
            continue
        for name, spec in specs.items():
            if num == 4:
                status = "REPEAT"
                why = "attempt 4, усилена проверка отсутствия исполнения при искажении цены, same_csvs_as_attempt_2 подтверждает неизменный расчет"
            elif name == "cash":
                status = "REPEAT"
                why = "attempt 2 после исправления записи сертификата, тот же денежный контроль с итоговой оценкой"
            else:
                status = "RUN"
                why = ("attempt 2, cases и summary.case, собственный счет от заявок до следующего сигнала, "
                       "условный состав разработки с целыми акциями")
                if name.startswith("path_log_"):
                    why += ", изменено только " + next(k for k in changed if cases[name][k] != base[k])
            events.append(_event("s09_" + name, "MAYBE" if name == "cash" else "IN",
                                 status, spec, refs, why, "." + str(num)))
    runtime = S09 + "runtime_replay/README.md"
    _has(docs[runtime], "45 входов", "18 файлов кода", "weights.csv", "кодом 1")
    events.append(_event("s09_runtime", "OUT", "TEST", {}, [runtime, attempts],
                         "Проверки двоичных сред, расхождения weights.csv при закрепленных входах и коде. Отказы сверки не являются новыми целями"))
    refusals = re.findall(r"(\d+) отказов из-за предустановленного предела", docs[readme])
    _check(len(refusals) == 1)
    finding.update(
        s09_cases_with_outcome=len(rows),
        s09_cases_with_fills=sum(int(r["fills"]) > 0 for r in rows),
        s09_allocations=len({c["allocation"] for c in cases.values()}),
        s09_one_factor_changes=len(changed), s09_journal_entries=len(log),
        s09_failed_runs=sum(e["status"].startswith("failed") for e in log),
        s09_completed_runs=sum(e["mode"] == "run" and e["status"] == "complete" for e in log),
        s09_same_runs=sum(bool(e.get("same_csvs_as_attempt_2")) for e in log),
        s09_checks=sum(e["mode"] == "check" for e in log),
        s09_repeat_cases=sum(e["status"] == "REPEAT" and e["unit"].startswith("s09_") for e in events),
        s09_price_refusals=int(refusals[0]),
    )


def _equal(docs, events):
    root = S09 + "equal_control/"
    protocol, readme = root + "protocol.json", root + "README.md"
    p = json.loads(docs[protocol])
    _check((p["stage"], p["signals"], p["daily_marks"], int(p["commission_bps_per_side"]),
            p["decision_frequency"]) == ("development", 12, 254, 3, "monthly"))
    _has(p["roster"], "Recompute", "low-volatility")
    _has(p["execution"], "whole shares")
    _has(docs[readme], "12 пакетов заявок", "205 исполнений", "11 заявок отклонены")
    events.append(_event(
        "s09_equal", "IN", "RUN",
        dict(method="equal", rule=p["decision_frequency"], universe="low_volatility",
             shares="whole", fee_bp=int(p["commission_bps_per_side"])),
        [protocol, readme, S01],
        "roster и signals, новый отбор на каждом месячном сигнале и собственные пакеты. Отказы заявок внутри счета, прежние comparison_cases только ориентиры"))


def _shape(docs, events, finding):
    refs = [K01 + k for k in ("protocol.json", "attempts.json", "README.md")]
    plan, log = (json.loads(docs[k]) for k in refs[:2])
    text = docs[refs[2]]
    _has(plan["budget"], "25 cash-state diagnostics", "three full paired-ledger arms",
         "exact log, Taylor2, sym_log")
    _has(plan["scope"], "25 S01 signal dates", "10 bps per side", "No reserved outcomes or candidate selection")
    _has(plan["methods"]["markowitz1"], "locked existing full-ledger reference")
    _has(plan["methods"]["sym_log"], "joint reflection")
    _has(text, "сброса счета в деньги", "использует накопленные позиции",
         "503 общие оценки", "23 сигналах из 25", "Конечные NAV")
    first, second = log["attempts"]
    _check((first["attempt"], second["attempt"]) == (1, 2)
           and first["stage"] == second["stage"] == "live book")
    _has(first["failure"], "Taylor utility")
    _has(first["correction"], "only in the upper bound")
    _has(second["status"], "computed_books_then_adapter_stopped")
    _has(second["correction"], "unchanged methods, paths and dates")
    events.append(_event("k01_cash", "OUT", "LOCAL", {}, refs,
                         "budget, разовые цели из денег и проверка отражения на 25 сигналах. Нет перехода состояния"))
    events.append(_event("k01_enum", "OUT", "TEST", {}, refs,
                         "budget, детерминированная проверка одной бумаги"))
    events.append(_event("k01_locked", "OUT", "FIXED", dict(method="markowitz", gamma=1), refs,
                         "methods.markowitz1, для полной книги использована ранее закрепленная ссылка"))
    arms = {
        "log": "Логарифм на исходном законе",
        "taylor2": "Квадратичная цель Тейлора, отдельного кода метода нет",
        "sym_log": "Логарифм с отражением совместного закона и возвратом к исходному при недопустимости",
    }
    events.append(_event("k01_taylor2", "MAYBE", "ERROR", dict(fee_bp=10), refs,
                         "attempt 1, не подтверждена монотонность критерия Тейлора. Уточнена только верхняя оценка для сертификата", ".bound"))
    events.append(_event("k01_adapter", "OUT", "ERROR", {}, refs,
                         "attempt 2, остановка адаптера после расчета книг. Исправлен ключ проверки без смены методов. Неизвестен состав завершенных веток на этом шаге"))
    for arm, description in arms.items():
        spec: dict[str, int | str] = dict(fee_bp=10)
        if arm != "taylor2":
            spec["method"] = "kelly"
        events.append(_event(
            "k01_" + arm, "MAYBE", "REPEAT" if arm == "taylor2" else "RUN", spec, refs,
            description + ". Денежный повтор, есть накопление позиций, но scope исключает отбор кандидатов. Связь с квотой требует подтверждения", ".ledger"))
    finding.update(shape_ledgers=len(arms), shape_logged_stops=len(log["attempts"]))


def _h22(docs, events, finding):
    refs = [H22 + "protocol.json", H22 + "README.md"]
    p, text = json.loads(docs[refs[0]]), docs[refs[1]]
    _has(p["scope"], "adjusted-total-return proxy", "3 bps")
    _has(p["selection_budget"], "One candidate", "five prespecified control bands")
    _has(p["band_rule"], "gross weight change", "mandatory exits")
    _has(p["candidate"], "forecast-error")
    _has(text, "остановился при загрузке", "До расчетов доходности дело не дошло",
         "12 оцененных предложений", "не переносится в следующий месяц")
    bands = p["band_grid"]
    _check(len(set(bands)) == len(bands) == 5)
    events.append(_event("h22_load", "OUT", "ERROR", {}, refs,
                         "Сбой полного повтора при загрузке, журнал не связывает его с конкретной веткой. Возможные старты перечислены отдельно"))
    for index, value in enumerate([None, *bands]):
        detail = ("candidate, барьер ошибки прогноза" if value is None else
                  f"band_grid, порог валового изменения весов {value}")
        events.append(_event(f"h22_{index}", "MAYBE", "UNKNOWN", dict(fee_bp=3), refs,
                             detail + ". Нет привязки отказа к варианту. Годовые старты одной настройки не умножают расход"))
    events.append(_event("h22_proposals", "OUT", "LOCAL", {}, refs,
                         "Проверка 12 предложений от общего состояния, нет переноса счета после разовой сделки"))
    finding.update(h22_possible=1 + len(bands))


FIXED = {
    "access_law_sensitivity": ("scope", "frozen", "связь законов доступа"),
    "forecast_growth_robustness": ("scope", "frozen", "средний капитал и логарифм по доступным листьям"),
    "forecast_tail_robustness": ("scope", "не меняются", "хвостовые потери при смене закона"),
    "growth_regime_mass": ("book_scope", "замороженными", "доли режимов для роста"),
    "joint_market_access_sensitivity": ("scope", "Frozen", "совместная чувствительность режима и доступа"),
    "mark_tv_boundary": ("scope", "фиксированы", "граница расхождения законов при сдвиге оценки"),
    "nav_mark_tolerance": ("fixed_design", "фиксированными", "допуск терминальной оценки"),
    "regime_mass_sensitivity": ("design", "тот же денежный счет", "доли режимов для хвоста"),
}


def _annual(docs, events, finding):
    root = S09 + "annual_forecast_pair/"
    refs = [root + "protocol.json", root + "README.md"]
    p, text = json.loads(docs[refs[0]]), docs[refs[1]]
    _has(text, "умеренная политика Келли", "учет целых лотов", "заново считается",
         "неиспользуемого Марковица", "При отказе сертификата", "Параметры сценарного протокола не менялись",
         "Все шесть счетов завершили", "Из 30 книг", "завершились 24", "Все шесть книг второй разнесенной пары остановились")
    _has(p["cash_policy"], "3 bp per side")
    _check(p["decisions"] == 12 and p["forecast_roles"] == ["relative_fixed_blend", "relative_ml_joint"])
    families = p["optional_access"]["families"]
    _check(families == {"series": [[1, 2], [3, 4]], "separated": [[1, 3], [2, 4]]})
    masks = [f"{family}_{i}" for family, pairs in families.items() for i in range(len(pairs))]
    primary = len(p["market_weights"]) * len(p["forecast_roles"])
    total = primary * (1 + len(masks))
    _check((primary, total) == (6, 30))
    hp = S09 + "hp_carry_sensitivity/protocol.json"
    h = json.loads(docs[hp])
    _has(h["scope"], "six incomplete separated_1", "Same frozen", "nominal ledger")
    _has(h["validation"], "12 forecast target", "no eligible trade key")
    _check(set(h["variants"]) == {"price_only", "price_and_dividend"})
    book_key = "book_sha256_relative_to_s09_root"
    registry = S09 + "forecast_growth_robustness/protocol.json"
    books = json.loads(docs[registry])[book_key]
    access = S09 + "access_law_sensitivity/protocol.json"
    _check(books == json.loads(docs[access])[book_key])
    _check(len(set(books.values())) == len(books) == total - primary + primary * len(h["variants"]) == 36)
    # На каждом прогнозе видны три режима на исходном доступе, трех
    # полных масках и двух редакциях незавершенной четвертой маски
    leaves = [p["primary_access"], *[m for m in masks if m != "separated_1"], *h["variants"]]
    for forecast in p["forecast_roles"]:
        for leaf in leaves:
            _check(sum(forecast in key and leaf in key for key in books) == len(p["market_weights"]))
    events.append(_event("annual_unused", "OUT", "ERROR", dict(method="markowitz"), refs,
                         "Численные попытки, отказ побочного расчета Марковица до подстановки целей пары. Нет отдельной политики Марковица"))
    spec = dict(method="kelly", shares="whole", fee_bp=3)
    for arm in ("fixed", "ml"):
        name = "annual_" + arm
        source = "Фиксированная смесь" if arm == "fixed" else "Совместный прогноз ML"
        if arm == "fixed":
            events.append(_event(name, "MAYBE", "ERROR", spec, refs,
                                 "Численные попытки, отказ сертификата Келли с фиксированной смесью. Повтор с иной точностью не меняет задачу", ".certificate"))
        events.append(_event(name, "MAYBE", "REPEAT" if arm == "fixed" else "RUN", spec, refs,
                             source + ", forecast_roles и decisions, пересчет риска и собственное состояние в трех режимах. Сценарный годовой риск, допуск S01 не установлен", ".primary"))
        for mask in masks:
            unit = name + "_" + mask
            stop = mask == "separated_1"
            reason = ("Остановка на пропуске свежей отметки" if stop else "Есть конечные отметки")
            events.append(_event(unit, "MAYBE", "ERROR" if stop else "RUN", spec, refs + [hp],
                                 source + ", optional_access.families, отдельная маска меняет возможность исполнения до следующего сигнала. " + reason + ". Только верхняя оценка на случай учета режима исполнения"))
            if stop:
                for variant in h["variants"]:
                    what = "с правом на дивиденд" if variant == "price_and_dividend" else "только цены"
                    events.append(_event(unit, "MAYBE", "REPEAT", spec, refs + [hp, registry],
                                         source + ", variants, дополнение оценок " + what + ". Те же прогнозы, ключи сделок и условия учета, восстановление покрытия, без нового правила", "." + variant))
    for study, (field, token, meaning) in FIXED.items():
        folder = S09 + study + "/"
        protocol, readme = folder + "protocol.json", folder + "README.md"
        _has(json.loads(docs[protocol])[field], token)
        _has(docs[readme], "36", "книг")
        events.append(_event("fixed_" + study, "OUT", "FIXED", {}, [protocol, readme],
                             f"{field}, {meaning}. Использованы готовые книги без новых решений на измененном счете"))
    finding.update(annual_forecasts=len(p["forecast_roles"]), annual_primary_books=primary,
                   annual_with_masks=total, annual_stopped=primary,
                   annual_completed=total - primary, hp_recoveries=primary * len(h["variants"]),
                   frozen_books=len(books), fixed_studies=len(FIXED))


def collect(docs):
    events, finding = [], {}
    _s07(docs, events, finding)
    _main(docs, events, finding)
    _equal(docs, events)
    _shape(docs, events, finding)
    _h22(docs, events, finding)
    _annual(docs, events, finding)
    feed.validate(events, docs)
    gaps = [
        "Нужна привязка условного денежного контроля к квоте S01 и исходная гамма Марковица S09. Значение со стенда S07 переносить нельзя",
        "Нужны поименные старты H22 до отказа загрузчика, включая каждое значение порога",
        "Для K01 нужны связь механистического опыта с сеткой S01, состав книг второй остановки и исходный запуск закрепленного контроля Марковица",
        "Для годовой пары нужны привязка сценарной проверки к сетке S01 и решение об учете внешних масок доступа как отдельных условий исполнения",
        "Для объединения с другими сериями требуются полные идентификаторы спецификаций и опись незавершенных попыток. Полнота по проекту не подтверждена",
    ]
    return dict(events=events, gaps=gaps, finding=finding)

"""Доказательства самостоятельных путей и проверок на заданных состояниях"""

from decimal import Decimal
import json
from pathlib import PurePosixPath
import re


_ROUNDS = "research/hq_reviews"
_POLICIES = {
    "H": ("kelly", "historical"),
    "B": ("kelly", "boosting"),
    "M": ("markowitz", "historical"),
    "E": ("equal", None),
}
_LOCAL = re.compile(
    r"одношагов|однопериодн|одн[аои] локальн|разов[а-я]+ (?:проб|замен|подстанов|контраст)"
    r"|один (?:проход по прежним|разбор четырех прежних)"
    r"|не (?:склеива[а-я]+|перенос[а-я]+ (?:решени|позици|состояни|конечн))"
    r"|(?:без|никаких|нет|ноль|не разреш|недопустим|запрещен)[^.!?\n]{0,100}"
    r"(?:нов[а-я]+ (?:полн[а-я]+|самостоятельн[а-я]+|последовательн[а-я]+|рыночн[а-я]+|траектор)"
    r"|запуск[а-я]* (?:связанного счета|полной политики|торгового движка)|полн[а-я]+ политик)"
    r"|прежн[а-я]+ (?:состояни[яеи]+|входящ[а-я]+ дол)|сохраненн[а-я]+ (?:счета|книги)"
    r"|без обратной связи|без переназначения весов|состояния не передаются",
    re.IGNORECASE,
)
_EXCEPTIONS = {
    134: ("LOCAL", r"четыре сохраненных счета", "Собственный счет упомянут в очереди дальнейших опытов"),
    141: ("FIXED", r"без переназначения весов", "Риск измерен по прежним долям и остаткам"),
    151: ("LOCAL", r"на зафиксированных состояниях", "Проверены прежние планы при диапазоне цен"),
    156: ("LOCAL", r"результат не переносим", "Внешнее вложение на окно не меняет следующий вход"),
    162: ("FIXED", r"это только переоценка расходов тех же целей", "Ставка меняет оборот и кассу при сохраненных целях"),
    163: ("FIXED", r"та же траектория долей", "Задержка выручки меняет финансирование при сохраненных долях"),
    166: ("LOCAL", r"никаких новых итоговых политик", "Допуск проверяется на прежних остановках"),
    167: ("LOCAL", r"масштабы последующих виртуальных портфелей при этом неизменны",
          "Накопленная экономия меняет кассу, цели обеих моделей закреплены"),
    171: ("LOCAL", r"один общий маршрут на состояние", "Порядок покупок меняется внутри одного сигнала"),
}


def _key(number, suffix):
    return f"{_ROUNDS}/r{number}/{suffix}"


def _find(text, pattern):
    return next((i for i, line in enumerate(text.splitlines(), 1)
                 if re.search(pattern, line, re.IGNORECASE)), None)


def _need(condition):
    if not condition:
        raise ValueError("Нарушена опора публичной описи")


def _decision_effect(line):
    if re.search(r"заново (?:определять|выбирать|находить).{0,110}(?:цели|решения)|"
                 r"новый проход.{0,100}с собственным состоянием", line, re.IGNORECASE):
        return "REDECIDE"
    if re.search(r"не меняя y|сохраняет целевую долю|заданных конечных долях", line, re.IGNORECASE):
        return "FIXED"
    return "UNKNOWN"


def _event(event, refs, why, status="LOCAL", scope="OUT", unit=None, spec=None):
    return dict(event=event, unit=unit or event, scope=scope, status=status,
                spec={} if spec is None else spec, refs=list(refs), why=why)


def _started(card):
    return bool(card["started_at"] and card["ended_at"] and card["outputs"])


def _method_spec(label, fee):
    method, forecast = _POLICIES[label]
    spec = dict(method=method, universe="low_volatility", shares="fractional", fee_bp=fee, rule="monthly")
    if forecast is not None:
        spec["forecast"] = forecast
    return spec


def _long_series(docs, cards):
    events = []
    p131, p132, p133 = (_key(n, "PLAN.md") for n in (131, 132, 133))
    c131, c132, c133 = (_key(n, "acceptance/CHAPTER.md") for n in (131, 132, 133))
    a131, a132, a133 = (_key(n, "acceptance/experiment.json") for n in (131, 132, 133))
    role_e = _key(131, "results/sol_2/experiment.json")
    feedback = _key(132, "results/sol_2/experiment.json")
    feedback_note = _key(132, "results/sol_2/README.md")
    tails = _key(132, "results/astra/experiment.json")
    tariff = _key(132, "results/sol_1/experiment.json")
    replay = _key(133, "results/sol_2/experiment.json")
    whole = _key(133, "results/sol_4/experiment.json")

    base = cards[a131]
    fee = Decimal(str(base["configuration"]["fee"])) * 10000
    labels = tuple(base["configuration"]["policies"])
    strict, flat = base["metrics"]["strict"], base["metrics"]["flat"]
    _need(
        _started(base) and labels == tuple(_POLICIES) and fee == fee.to_integral()
        and strict < flat and _find(docs[c131], r"использовал свои сложившиеся доли")
        and _find(docs[c131], r"по возрастанию 63-сессионной волатильности")
        and _find(docs[p131], r"Одинаковая ставка 3 б\.п\. на сторону")
        and all(base["configuration"][f"solve_{x}"] > 0 for x in ("H", "B", "M"))
    )
    specs = {label: _method_spec(label, int(fee)) for label in labels}
    units = {label: "r131_" + label.lower() for label in labels}
    e = cards[role_e]
    _need(_started(e) and e["configuration"]["policy"] == "E"
          and e["configuration"]["fee_bps_per_side"] == fee
          and (e["metrics"]["strict_months"], e["metrics"]["flat_months"]) == (strict, flat))
    _need(any("Повтор дал те же решения" in item for item in base["errors"]))

    for label in labels:
        refs = (a131, c131, p131, role_e) if label == "E" else (a131, c131, p131)
        events.append(_event(
            units[label], refs,
            f"configuration.policies и metrics.strict/flat подтверждают отдельный путь {label} "
            f"на собственных состояниях, {strict} исходов до пропуска и {flat} с условным FLAT. "
            "Охват, дробный счет и тариф 3 б.п. оставляют принадлежность к общей сетке S01 возможной",
            "RUN", "MAYBE", units[label], specs[label],
        ))
        events.append(_event(
            f"{units[label]}_correction_repeat", (a131,),
            "errors[1] фиксирует повтор с теми же решениями, календарем и капиталами. "
            "На правой границе ноль общей сессии заменен на UNKNOWN",
            "REPEAT", "MAYBE", units[label], specs[label],
        ))

    scenario_line = _find(docs[p132], r"^2\. \*\*Обратное влияние на решение")
    tariff_line = _find(docs[p132], r"^3\. \*\*Издержки")
    tails_line = _find(docs[p132], r"^4\. \*\*Хвосты")
    _need(scenario_line and tariff_line and tails_line)
    lines = docs[p132].splitlines()
    _need(
        _decision_effect(lines[scenario_line - 1]) == "REDECIDE"
        and _decision_effect(lines[tariff_line - 1]) == "FIXED"
        and _decision_effect(lines[tails_line - 1]) == "REDECIDE"
        and _find(docs[p132], r"механический опыт сохраняет целевую долю")
    )
    clip = cards[tails]
    clip_calls = clip["metrics"]["solve_calls"]
    _need(_started(clip) and set(clip_calls) == {"H", "B", "M"}
          and all(type(n) is int and n > 0 for n in clip_calls.values())
          and sum(clip_calls.values()) == cards[a132]["configuration"]["solves_astra"])
    for label in ("H", "B", "M"):
        events.append(_event(
            f"r132_limit_{label.lower()}", (p132, tails, c132, a132),
            f"PLAN.md, строка {tails_line}, metrics.solve_calls и таблица приема подтверждают "
            f"новый проход {label} от начала с ограничением рангов, {clip_calls[label]} вызовов. "
            "Меняется вход решения, прежний календарь сохраняется. "
            "Краткий spec не кодирует ограничение хвостов, поэтому выделена отдельная единица",
            "RUN", "MAYBE", spec=specs[label],
        ))
    events.append(_event(
        "r132_limit_equal_control", (p132, tails, c132),
        "PLAN.md о хвостах и metrics.solve_calls относят новое построение к H, B и M. "
        "E в сравнении служит прежним контролем равных долей", "FIXED",
    ))

    fb = cards[feedback]
    scenarios = tuple(fb["configuration"]["feedback_values"])
    signals = fb["configuration"]["feedback_new_signals_each"]
    calls = fb["metrics"]["feedback_solve_calls"]
    _need(
        _started(fb) and scenarios == (-1, 0, 1)
        and type(signals) is int and signals > 0 and calls == len(scenarios) * signals * len(clip_calls)
        and calls == cards[a132]["configuration"]["solves_sol2"]
        and fb["metrics"]["feedback_zero_status"] == "OK"
        and fb["metrics"]["feedback_max_error"]["zero_x"] == 0
        and {PurePosixPath(path).name for path in fb["outputs"]} >= {"feedback.csv", "feedback_pairs.csv"}
        and _find(docs[feedback_note], r"следующие цели из собственных дрейфовавших долей")
        and _find(docs[c132], r"H остается первым во всех трех вариантах")
    )
    for scenario, explanation in (
        ("loss", "Полная потеря в пропущенных исходах меняет вход в последующие решения"),
        ("flat", "Нулевой вариант сверяется с R131 и воспроизводит базовый результат"),
        ("double", "Удвоение в пропущенных исходах меняет вход в последующие решения"),
    ):
        for label in labels:
            events.append(_event(
                f"r132_feedback_{scenario}_{label.lower()}", (p132, feedback, feedback_note, c132),
                f"PLAN.md, строка {scenario_line}, feedback_values, feedback_solve_calls и feedback.csv "
                f"подтверждают пересчет целей {label} на {signals} следующих сигналах. "
                f"{explanation}. Исходный алгоритм и прогнозы сохранены, "
                "поэтому условное продолжение относится к прежней единице",
                "REPEAT", "MAYBE", units[label], specs[label],
            ))

    pricing = cards[tariff]
    vectors = fb["metrics"]["grid_vectors"]
    missing = base["configuration"]["missing"]
    levels = pricing["configuration"]["slip_bp_per_side"]
    costs = len(levels) + int(pricing["configuration"]["include_separate_zero_cost_case"])
    _need(
        type(missing) is int and missing > 0 and type(vectors) is int and vectors == len(scenarios) ** missing
        and vectors == cards[a132]["metrics"]["unknown_vectors"] and fb["metrics"]["book_results"] == vectors * len(labels)
        and _started(pricing) and 0 in levels and pricing["metrics"]["optimizer_calls"] == 0
        and pricing["metrics"]["accounts"] == costs * len(labels)
        and pricing["configuration"]["base_fee_bp"] == fee
        and _find(docs[p132], r"в продолжении только FLAT")
        and _find(docs[p132], r"контроль для затрат на каждой границе и для сетки 243")
    )
    events.extend((
        _event("r132_fixed_missing", (p132, feedback, c132),
               f"metrics.grid_vectors и book_results подтверждают {vectors} подстановок по четырем книгам. "
               "Состояние и капитал дрейфуют, целевые доли берутся из архива", "FIXED"),
        _event("r132_fixed_tariffs", (p132, tariff, c132),
               f"PLAN.md, строка {tariff_line}, configuration.slip_bp_per_side и optimizer_calls подтверждают "
               f"{costs} точек расходов с общим нулевым контролем подстановок. "
               "Иным ценам соответствуют другие суммы сделок, доли целей сохраняются", "FIXED"),
        _event("r132_cash_window_control", (p132, c132),
               "План о месяцах без допуска и глава о неполном покрытии описывают "
               "отдельные равные вложения по датам без общего перехода состояния"),
        _event("r132_acceptance", (a132, c132),
               "Журнал приемки и глава сводят результаты ролей. Исправление сверки статуса прав и минимума "
               "смены лидера не изменило расчетные выгрузки", "FIXED"),
    ))

    evidence = cards[replay]
    years = cards[a133]["metrics"]["wide_market_years"]
    cuts = cards[a133]["metrics"]["nominal_rows"]
    _need(
        _started(evidence) and evidence["configuration"]["new_orders"] == evidence["configuration"]["new_solves"] == 0
        and evidence["metrics"]["comparison"]["status"] == "OK"
        and type(years) is int and years >= 0 and type(cuts) is int and cuts > 0
        and cards[whole]["errors"][0]["reason"] == "NOMINAL_ENTRY_COVERAGE_STARTS_LATER"
        and _find(docs[c133], r"Непрерывный счет с целыми акциями")
    )
    events.append(_event(
        "r133_saved_replay", (p133, a133, c133, replay),
        "configuration.new_orders, new_solves и metrics.comparison подтверждают повтор сохраненного "
        "счета R131 и сверку R132 при исходных решениях", "FIXED",
    ))
    events.append(_event(
        "r133_whole_account_boundary", (c133, whole, a133),
        f"metrics.nominal_rows дает {cuts} отдельных номинальных срезов. "
        "errors[1] фиксирует отсутствие номинального входа на первом шаге непрерывного счета. "
        "Перенос лотов между отдельными срезами сам по себе не подтверждает связанный счет",
        "UNKNOWN",
    ))
    finding = dict(
        base_paths=len(labels), strict_months=strict, conditional_months=flat,
        rank_limit_new_paths=len(clip_calls), rank_limit_solve_calls=sum(clip_calls.values()),
        managed_continuations=len(scenarios), managed_book_continuations=len(scenarios) * len(labels),
        managed_new_signals_each=signals, managed_solve_calls=calls,
        managed_zero_matches_base=int(fb["metrics"]["feedback_zero_status"] == "OK"),
        managed_h_leads=len(scenarios), fixed_missing_vectors=vectors, fixed_cost_settings=costs,
        fixed_joint_settings=vectors + costs - 1, fixed_changes_from_control=vectors + costs - 2,
        nominal_slices=cuts, continuous_whole_market_years=years,
    )
    covered = {a131, a132, a133, role_e, feedback, tails, tariff, replay, whole}
    return events, finding, covered


def _late_series(docs, cards):
    events, gaps = [], []
    missing_times = 0
    for number in range(134, 174):
        plan = _key(number, "PLAN.md")
        card = _key(number, "acceptance/experiment.json")
        e = cards[card]
        missing_times += not e["started_at"] or not e["ended_at"]
        event = f"r{number}_protocol"
        why = ""
        if number in _EXCEPTIONS:
            status, pattern, why = _EXCEPTIONS[number]
            line = _find(docs[plan], pattern)
            _need(line)
        elif e["status"] == "TEST":
            status = "TEST"
            _need(e["configuration"]["scope"] == "TEST")
            line = _find(docs[plan], r"вымышлен|искусствен|только эти случаи")
            _need(line)
        else:
            status = "LOCAL"
            line = _find(docs[plan], _LOCAL.pattern)
        accepted = (
            e["run_id"] == f"R{number}-HQ" and e["status"] in ("DEVELOPMENT_CONDITIONAL", "TEST")
            and any(PurePosixPath(path).name == "joint.json" for path in e["outputs"])
        )
        if not (line and accepted):
            events.append(_event(event, (plan, card),
                                 "План и поля status/outputs не устанавливают границу попытки "
                                 "полной политики в этой описи", "UNKNOWN", "MAYBE"))
            gaps.append(f"R{number} - нужен паспорт старта и перехода к следующему решению")
            continue
        description = f"PLAN.md, строка {line}, и status/outputs паспорта подтверждают "
        if status == "TEST":
            description += "технический опыт на искусственном счете"
        elif status == "FIXED":
            description += "расчет на прежних целевых позициях"
        else:
            description += "локальную проверку с фиксированной областью допуска"
        if why:
            description += f". {why}"
        events.append(_event(event, (plan, card), description, status))

    found = dict(
        late_protocols=len(events), late_needing_clarification=len(gaps),
        late_without_start_or_end=missing_times,
        late_local=sum(event["status"] == "LOCAL" for event in events),
        late_fixed=sum(event["status"] == "FIXED" for event in events),
        late_test=sum(event["status"] == "TEST" for event in events),
    )
    followup = _key(134, "PLAN.md")
    line = _find(docs[followup], r"а затем на собственном счете|и затем на собственном счете")
    _need(line)
    events.append(_event(
        "r134_proposed_own_account", (followup, _key(134, "acceptance/experiment.json")),
        f"PLAN.md, строка {line}, ставит проверку на собственном счете в дальнейшую программу. "
        "Паспорт принятого опыта относится к диагностике сохраненных решений", "PLAN",
    ))
    return events, gaps, found


def _other_long_checks(cards, covered):
    for ref, card in sorted(cards.items()):
        if ref in covered or not re.search(r"/r13[1-3]/results/", ref):
            continue
        tag = ref.removeprefix(_ROUNDS + "/").removesuffix("/experiment.json").replace("/", "_")
        statuses = {"SYNTHETIC", "SYNTHETIC_PROTOTYPE"}
        attempts = card.get("attempts") or ([{"stage": "PUBLICATION"}] if _started(card) else [])
        for i, attempt in enumerate(attempts, 1):
            synthetic = attempt.get("stage") in statuses
            point = f"attempts[{i}]" if card.get("attempts") else "started_at и outputs"
            description = "искусственную техническую пробу" if synthetic else "отдельную проверку роли"
            yield _event(f"{tag}_{i}", (ref,), f"{point} описывает {description} без новой непрерывной политики",
                         "TEST" if synthetic else "LOCAL")


def _issues(cards):
    for ref, card in sorted(cards.items()):
        tag = ref.removeprefix(_ROUNDS + "/").removesuffix("/experiment.json").replace("/", "_")
        for i, issue in enumerate(card["errors"], 1):
            text = str(issue)
            if re.search(r"раскры|малой групп|вклад.{0,15}месяц|единственная комисси", text, re.IGNORECASE):
                kind = "публикация агрегатов"
            elif re.search(r"ModuleNotFound|NameError|модул|переменной", text, re.IGNORECASE):
                kind = "проверка кода или импорта"
            elif re.search(r"неизвест|UNKNOWN|пропуск|покрыти|NOMINAL", text, re.IGNORECASE):
                kind = "граница доступности входа или оценки"
            else:
                kind = "сверка и приемка результата"
            unknown = isinstance(issue, dict) and issue.get("status") in ("STOP", "UNKNOWN")
            yield _event(f"{tag}_issue_{i}", (ref,),
                         f"errors[{i}] фиксирует замечание по проверке. Область - {kind}. "
                         "Отдельный запуск полной спецификации этим полем не подтвержден",
                         "UNKNOWN" if unknown else "TEST")


def collect(docs):
    cards = {ref: json.loads(text) for ref, text in docs.items()
             if ref.endswith("/experiment.json") and re.search(r"/r(?:13[1-9]|1[4-6][0-9]|17[0-3])/", ref)}
    events, finding, covered = _long_series(docs, cards)
    late, unresolved, counts = _late_series(docs, cards)
    issues = list(_issues(cards))
    events.extend(_other_long_checks(cards, covered))
    events.extend(late)
    events.extend(issues)
    finding.update(counts, documented_issues=len(issues))
    gaps = [
        "Нужны полные паспорта запусков для связи условных дробных путей с сеткой S01, "
        "включая разные параметры хвостов, состав и алгоритм Марковица",
        "Нужна полная опись запусков и отказов по проекту, чтобы ограничить общий расход сверху",
        "Для непрерывного счета в целых акциях нужны наблюдаемые цены входа и выхода, "
        "перенос количества, подтверждение прав и денег от первой сессии",
        "В поздних паспортах без времени старта нет отдельного журнала полной политики. "
        "Предложения собственного счета в R134 относятся к дальнейшей программе",
        *unresolved,
    ]
    return dict(events=events, gaps=gaps, finding=finding)

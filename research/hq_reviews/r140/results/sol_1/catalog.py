"""Связь строк журналов с учетными единицами бюджета S01"""

from sources import EvidenceError, link


S01 = "research/stage_close/s01/README.md"
SCOPE = "research/hq_reviews/r136/SCOPE.md"
FEES = "research/hq_reviews/r73/FEES_SCOPE.md"
S09 = "research/stages/s09"
HQ = "research/hq_reviews"
BASE = "conditional_path_2020"
GUARD = "intramonth_guard"

S09_POLICIES = (
    ("S09_CASH", "Деньги", "Контроль без изменения позиций"),
    ("S09_M_MONTH", "Календарный Марковиц", "Исторический Марковиц, месячный календарь"),
    ("S09_H_MONTH", "Календарный Келли", "Исторический Келли, месячный календарь"),
    ("S09_M_SCALE", "Уменьшенный Марковиц", "Пропорциональное уменьшение целей Марковица"),
    ("S09_H_SCALE", "Уменьшенный Келли", "Пропорциональное уменьшение целей Келли"),
    ("S09_J_LOG", "Совместная, ожидаемый логарифм", "Совместное решение по ожидаемому логарифму"),
    ("S09_J_MEAN", "Совместная, средний конечный капитал", "Совместное решение по ожидаемому капиталу"),
    ("S09_H_SHARE", "Адаптивная доля Келли", "Адаптивный выбор доли акций на той же корзине"),
    ("S09_J_ID", "Совместная, отбор по идентификатору", "Замена способа отбора"),
    ("S09_J_QUARTER", "Совместная, календарь по кварталам", "Замена месячного календаря квартальным"),
    ("S09_J_RECENT", "Совместная, недавние средние доходности", "Замена оценки средних доходностей"),
)

# Ключи журнала фиксируют факт попытки, даже если повтора экономической настройки не было
JOURNALS = {
    BASE: (
        ("run", "failed_before_first_fit", "SAME_BATCH_ERROR", "Ошибка оболочки на денежном контроле до первой подгонки"),
        ("run", "complete", "POLICY_BATCH", "Основной проход одиннадцати объявленных вариантов"),
        ("check", "complete", "VERIFICATION", "Сверка файлов и квитанции"),
        ("run", "complete", "TEST_FIX_REPLAY", "Уточнение контрольной проверки, те же основные выдачи"),
        ("check", "complete", "VERIFICATION", "Сверка файлов, входов и кода"),
    ),
    GUARD: (
        ("run", "stopped_in_reconciliation", "SAME_BATCH_ERROR", "Остановка сверки, варианты прежнего плана"),
        ("run", "complete_with_shared_prefixes", "POLICY_BATCH", "Те же пороги и календарь, исправлена сверка"),
        ("check", "complete", "VERIFICATION", "Сверка базового допуска"),
    ),
    "intramonth_guard_finra": (
        ("collect_and_run", "complete_with_initial_source_coverage", "DATA_REPLAY", "Та же шестерка с первой версией доказательств"),
        ("offline_recompile_and_run", "complete_with_expanded_source_coverage", "DATA_REPLAY", "Повтор шести вариантов на расширенных свидетельствах"),
        ("check", "complete", "VERIFICATION", "Сверка, календарные контроли совпали"),
    ),
    "intramonth_guard_gis": (
        ("run", "complete_with_shared_prefix", "DATA_REPLAY", "Исправлено свидетельство выплаты, политика прежняя"),
        ("check", "complete", "VERIFICATION", "Сверка префикса и квитанции"),
    ),
}

ANNUAL = (
    ("r62/annual_record", "US_2020_PLAN_CLOSE_3_01", 13, "STOP", "ANNUAL_BATCH",
     "Первая попытка H, B и M, остановка до годового результата"),
    ("r64/year2", "US_2020_PLAN_CLOSE_3_MIXED_01", 14, "STOP", "PROOF_FIX_REPLAY",
     "Исправлен способ доказательства при прежних целях и учете"),
    ("r67/year3", "US_2020_PLAN_CLOSE_3_JOINT_01", 72, "OK", "PROOF_FIX_REPLAY",
     "Те же три экономические политики, нулевой сдвиг воспроизвел расчет"),
)

RECENT = {
    131: ("POLICY_BATCH", "Четыре самостоятельных счета на одной настройке",
          "Одна настройка опыта", "ADMISSION.md"),
    132: ("MIXED_EXPERIMENT", "Новые хвосты, управляемые сценарии пропусков и чувствительность фиксированных целей",
          "**Хвосты.**", "PLAN.md"),
    133: ("REUSE", "Сборка старых целей и отдельные примеры",
          "Разрешено только читать ранее подготовленные", "PLAN.md"),
    134: ("LOCAL", "Прогноз выбытия и локальное действие",
          "Это очередь вопросов", "PLAN.md"),
    135: ("LOCAL", "Оценка рангов и разовые решения из H",
          "Ни одного вызова оптимизатора", "PLAN.md"),
    136: ("LOCAL", "Ансамбль целей и тарифы на прежних состояниях",
          "Ноль новых полных политик", "PLAN.md"),
    137: ("LOCAL", "Три способа уменьшить пакет в разовой пробе",
          "## Бюджет", "PLAN.md"),
    138: ("LOCAL", "Резерв расходов и независимые срезы целых акций",
          "Никаких новых полных путей", "PLAN.md"),
    139: ("LOCAL", "Один кандидат по известным ценам без переноса",
          "Каждую дату рассматриваем отдельно", "PLAN.md"),
}


def require(ok, message):
    if not ok:
        raise EvidenceError(message)


def attempt_rows(src):
    rows = []

    def add(series, record, status, code, reason, reference, context=""):
        rows.append(dict(series=series, record=record, status=status, classification=code,
                         reason=reason, evidence=reference, context=context))

    for series, specs in JOURNALS.items():
        name = f"{S09}/{series}/attempts.jsonl"
        records = src.journal(name)
        require(len(records) == len(specs), "Число записей журнала расходится с каталогом")
        for ordinal, ((line, row), (mode, status, code, reason)) in enumerate(zip(records, specs), 1):
            require(row["attempt"] == ordinal and row["mode"] == mode and row["status"] == status,
                    "Запись журнала расходится с каталогом")
            add(series, ordinal, status, code, reason, link(name, line))

    for folder, trial, commands, status, code, reason in ANNUAL:
        round_name = folder.split("/")[0]
        stem = f"{HQ}/{folder}" if round_name != "r62" else f"{HQ}/{round_name}"
        name, doc = f"{stem}/record/record/attempt.json", f"{stem}/ANNUAL_RESULT.md"
        if round_name == "r62":
            name = f"{HQ}/{folder}/record/attempt.json"
        row = src.object(name)
        require((row["trial"], row["commands"], row["status"]) == (trial, commands, status),
                "Запись годового опыта расходится с каталогом")
        add(round_name, trial, status, code, reason, src.find(name, '"trial"')[1],
            src.find(doc, f"{commands} команд")[1] if commands < 15 else src.find(doc, "повторен весь путь")[1])

    for n, (code, reason, anchor, document) in RECENT.items():
        name = f"{HQ}/r{n}/acceptance/experiment.json"
        row = src.object(name)
        require(row["run_id"] == f"R{n}-HQ" and row["status"] == "DEVELOPMENT_CONDITIONAL",
                "Карточка цикла расходится с каталогом")
        if n == 131:
            require(row["configuration"]["policies"] == ["H", "B", "M", "E"]
                    and all(row["configuration"][f"solve_{x}"] > 0 for x in ("H", "B", "M")),
                    "В R131 не подтверждены четыре счета")
        if n == 132:
            require(row["configuration"]["ranks"] == [0.05, 0.95]
                    and row["configuration"]["solves_astra"] > 0 and row["configuration"]["solves_sol2"] > 0,
                    "В R132 не подтверждены расчеты обеих групп")
        add(f"r{n}", row["run_id"], row["status"], code, reason, src.find(name, '"run_id"')[1],
            src.find(f"{HQ}/r{n}/{document}", anchor)[1])
    return rows


def other_evidence(src):
    """Расчеты, которые не образуют самостоятельных новых настроек"""
    cases = (
        ("S07_TEST", FEES, "содержит 23 строки",
         "Искусственные стенды. Строки не списываются в бюджете полных счетов S01"),
        ("SHARED_CONTROLS", f"{S09}/{GUARD}/README.md", "контролей воспроизводят предыдущий пилот",
         "Два календарных контроля используют прежние конфигурации S09"),
        ("R131_PROBES", f"{HQ}/r131/ADMISSION.md", "на 235 одинаковых начальных состояниях",
         "Одноразовые пробы с нулевыми позициями. Самостоятельной цепочки нет"),
        ("R132_FIXED", f"{HQ}/r132/PLAN.md", "**Пропуски.**",
         "Сетка исходов при фиксированных долях. Настройки принятия решений сохранены"),
        ("R132_COST", f"{HQ}/r132/PLAN.md", "**Издержки.**",
         "Сетка издержек на прежних целях. Оборот пересчитан без нового правила выбора целей"),
        ("R132_CONTINUATIONS", f"{HQ}/r132/PLAN.md", "**Обратное влияние на решение.**",
         "Собственные продолжения при трех подстановках. Настройки решателя сохранены, FLAT - контроль"),
    )
    return [dict(classification=code, reason=reason, evidence=src.find(path, anchor)[1])
            for code, path, anchor, reason in cases]


def charge_rows(src):
    rows = []

    def add(quota, key, confirmed, description, *refs):
        rows.append(dict(quota=quota, unit=key, classification="CONFIRMED" if confirmed else "DISPUTED",
                         description=description, evidence=" | ".join(refs)))

    base = f"{S09}/{BASE}/README.md"
    guard = f"{S09}/{GUARD}/README.md"
    annual = f"{HQ}/r67/year3/ANNUAL_RESULT.md"
    r131, r132 = (f"{HQ}/r{n}/PLAN.md" for n in (131, 132))
    for key, label, description in S09_POLICIES:
        add("policies", key, key != "S09_CASH", description, src.find(base, f"| {label} |")[1])

    guard_ref = src.find(guard, "еженедельная проверка просадки и ежедневная проверка")[1]
    guard_anchor = src.find(guard, "Защитное правило меняет достижимые заявки")[1]
    for book in ("H", "M"):
        for period, label in (("WEEK", "еженедельный"), ("DAY", "ежедневный")):
            add("policies", f"S09_{book}_{period}", True, f"{book}, {label} контроль просадки",
                guard_ref, guard_anchor, link(f"{S09}/{GUARD}/attempts.jsonl", 2))
    annual_ref = src.find(annual, "Келли с бустингом B")[1]
    annual_mode = src.find(annual, "единый календарь")[1]
    for book in ("H", "B", "M"):
        add("policies", f"ANNUAL_R25_{book}", book == "B",
            ("Бустинг на программе R25" if book == "B"
             else f"{book} программы R25, требуется сверка настройки с календарным S09"),
            annual_ref, annual_mode, src.find(base, "В каждом сигнале доступные по S04 и S02")[1])
    r131_ref = src.find(r131, "По 100 000 USD на каждую политику")[1]
    r131_formula = src.find(r131, "E берет равные доли")[1]
    for book in ("H", "B", "M", "E"):
        add("policies", f"R131_{book}", True, f"{book}, непрерывный счет в долях и новые входы",
            r131_ref, r131_formula)
    tail_ref = src.find(r132, "**Хвосты.**")[1]
    tail_result = src.find(f"{HQ}/r132/acceptance/CHAPTER.md", "заново находим решения в собственных состояниях")[1]
    for book in ("H", "B", "M"):
        add("policies", f"R132_{book}_TAIL", True, f"{book}, заново рассчитанные решения с иными хвостами",
            tail_ref, tail_result)

    add("rebalance", "MONTH", True, "Календарный пересмотр раз в месяц",
        src.find(base, "Сделки по кварталам вместо ежемесячных")[1])
    add("rebalance", "QUARTER", True, "Календарный пересмотр раз в квартал",
        src.find(base, "Сделки по кварталам вместо ежемесячных")[1])
    add("rebalance", "WEEK_GUARD", True, "Еженедельный контроль просадки поверх месячных решений",
        guard_ref, src.find(guard, "Еженедельная версия проверяет пороги")[1])
    add("rebalance", "DAY_GUARD", True, "Ежедневный контроль просадки поверх месячных решений",
        guard_ref, src.find(guard, "Еженедельная версия проверяет пороги")[1])
    add("rebalance", "RISK_SCALE", False, "Уменьшение целей, если лимит риска считать отдельным правилом",
        src.find(base, "пропорционально уменьшенных целевых весов")[1])
    add("rebalance", "ADAPTIVE_SHARE", False, "Адаптивная доля, если изменение цели считать отдельным правилом",
        src.find(base, "| Адаптивная доля Келли |")[1])
    add("rebalance", "NO_INPUT_EXIT", False, "Уход в деньги при недопуске, если допуск считать отдельным правилом",
        src.find(r131, "При недопуске по данным на сигнале")[1])
    require(len({(r["quota"], r["unit"]) for r in rows}) == len(rows), "В реестре повторена учетная единица")
    return rows

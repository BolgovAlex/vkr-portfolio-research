"""Подготовка воспроизводимых таблиц и ссылок на численные утверждения"""

from dataclasses import asdict, dataclass
from decimal import Decimal, localcontext
from fractions import Fraction

from calculations import archive_scale, mechanism, opening, yearly
from sources import (ARCHIVE_YEARS, CASES, MODELS, PAIR, REVISION, ROLE, ROLE_DIR, SYNTH_YEARS,
                     EvidenceError, Issue, source_path)


OPENING = ("year", "model", "signal", "case", "security_id", "status", "reason", "start_usd", "fee_bp",
           "cap_after_fee_pct", "gamma", "scenario_count", "mean_bp", "variance", "kelly_slope", "max_inactive", "weight_q",
           "weight_pct", "capital_q", "signal_price_usd", "continuous_shares_q", "target_shares",
           "submitted_shares", "filled_shares", "first_date", "first_price_usd", "first_fee_usd", "next_signal",
           "next_held_shares", "next_target_shares", "next_submitted_shares", "next_filled_shares", "next_date",
           "proof_key", "lot_key", "order_key", "next_lot_key", "next_order_key")
MECHANISM = ("year", "pair", "security_id", "status", "reason", "first_date", "accrual_date", "pay_close",
             "available_open", "first_cash_signal", "qty_h", "qty_m", "qty_gap", "first_price_usd", "accrual_price_usd",
             "accrual_rate_usd", "earned_h_usd", "earned_m_usd", "earned_diff_usd", "first_fee_h_usd", "first_fee_m_usd",
             "negative_first_fee_diff_usd", "first_stock_diff_usd", "first_cash_diff_usd", "first_nav_diff_usd",
             "accrual_price_move_diff_usd", "accrual_nav_diff_usd",
             "pay_day_earned_diff_usd", "paid_diff_usd", "claim_source", "first_control_source", "accrual_control_source",
             "pay_trace_source", "first_trace_source")
YEAR = ("year", "pair", "through", "status", "reason", "closings", "quantity_days", "composition_days", "rights_days",
        "cash_days", "observed_signals", "later_target_days", "later_order_days", "price_move_diff_usd", "earned_diff_usd",
        "paid_diff_usd", "open_diff_usd", "negative_fee_diff_usd", "nav_diff_usd", "h_nav_usd", "m_nav_usd", "residual_usd",
        "trace_key", "positions_key", "final_key", "channels_key")
ARCHIVE = ("year", "pair", "status", "reason", "mean_bp_per_month", "threshold_bp_per_month", "exact_block_low_bp",
           "exact_block_high_bp", "mc_block_low_bp", "mc_block_high_bp", "block_months", "positive_months",
           "accepted_status", "comparison_key", "interval_key")
CLAIMS = ("id", "scope", "period", "metric", "value", "unit", "source_path", "source_key", "limit")
SYNTH_LIMIT = "Вымышленные прогнозы, цены и исполнения, сравнение H-M на заданных учебных счетах"
ARCHIVE_LIMIT = "Отдельный год разработки прежней программы США, без вывода о будущих годах"


@dataclass(frozen=True)
class Section:
    data: dict | list | None
    issue: Issue | None = None

    @property
    def status(self) -> str:
        return "OK" if self.issue is None else self.issue.status


def compute(function, store, year) -> Section:
    try:
        return Section(function(store, year))
    except EvidenceError as error:
        return Section(None, error.issue)


@dataclass(frozen=True)
class Study:
    opening: dict[str, Section]
    mechanism: dict[str, Section]
    year: dict[str, Section]
    archive: dict[str, Section]
    source_issues: tuple[Issue, ...]
    hashes: dict[str, str]

    @property
    def issues(self) -> list:
        return [*self.source_issues, *(part.issue for group in (self.opening, self.mechanism, self.year, self.archive)
                                       for part in group.values() if part.issue)]

    @property
    def status(self) -> str:
        return "STOP" if any(issue.status == "STOP" for issue in self.issues) else "PARTIAL" if self.issues else "OK"


def study(store) -> Study:
    source_issues = []
    for name in ("synth_text", "archive_text"):
        try:
            store.raw(name)
        except EvidenceError as error:
            source_issues.append(error.issue)
    return Study(
        {year: compute(opening, store, year) for year in SYNTH_YEARS},
        {year: compute(mechanism, store, year) for year in SYNTH_YEARS},
        {year: compute(yearly, store, year) for year in SYNTH_YEARS},
        {year: compute(archive_scale, store, year) for year in ARCHIVE_YEARS},
        tuple(source_issues), store.seen.copy(),
    )


def plain(value, places: int = 18) -> str:
    if value is None:
        return ""
    if isinstance(value, Fraction):
        with localcontext() as ctx:
            ctx.prec = max(72, places + 16)
            decimal = Decimal(value.numerator) / Decimal(value.denominator)
            return format(decimal, f".{places}f").rstrip("0").rstrip(".") or "0"
    return str(value)


def csv_row(row: dict) -> dict:
    return {key: (str(value) if key.endswith("_q") and value is not None else plain(value)) for key, value in row.items()}


def available(section: Section) -> dict:
    return dict(status=section.status, reason=f"{section.issue.key} - {section.issue.reason}" if section.issue else "")


def opening_rows(result: Study):
    for year, part in result.opening.items():
        if part.data:
            yield from (row | available(part) for row in part.data)
        else:
            for model in MODELS:
                for case in CASES:
                    yield dict(year=year, model=model, case=case, **available(part))


def single_rows(group: dict[str, Section]):
    for year, part in group.items():
        yield (part.data or dict(year=year, pair=PAIR)) | available(part)


OPENING_CLAIMS = (
    ("weight_pct", "Непрерывная доля", "% исходного NAV"),
    ("continuous_shares_q", "Непрерывное количество", "акций"),
    ("target_shares", "Целое количество в первом решении", "акций"),
    ("submitted_shares", "Первая подача", "акций со знаком"),
    ("filled_shares", "Записанное первое исполнение", "акций со знаком"),
    ("next_target_shares", "Цель этого выпуска на втором сигнале", "акций"),
    ("next_submitted_shares", "Подача этого выпуска на втором сигнале", "акций со знаком"),
)
MECHANISM_CLAIMS = (
    ("qty_gap", "Разность количества на выбранном выпуске", "акций", "first_date"),
    ("first_price_usd", "Цена первого модельного исполнения", "USD/акция", "first_date"),
    ("negative_first_fee_diff_usd", "Вклад разности комиссий первого закрытия", "USD", "first_date"),
    ("first_stock_diff_usd", "Разность стоимости акций на первом закрытии", "USD", "first_date"),
    ("first_cash_diff_usd", "Разность свободной кассы на первом закрытии", "USD", "first_date"),
    ("first_nav_diff_usd", "Разность NAV на первом закрытии", "USD", "first_date"),
    ("accrual_price_usd", "Цена в дату начисления", "USD/акция", "accrual_date"),
    ("accrual_rate_usd", "Ставка учебного начисления", "USD/акция", "accrual_date"),
    ("earned_h_usd", "Право H на дату начисления", "USD", "accrual_date"),
    ("earned_m_usd", "Право M на дату начисления", "USD", "accrual_date"),
    ("earned_diff_usd", "Разность прав на дату начисления", "USD", "accrual_date"),
    ("accrual_price_move_diff_usd", "Накопленная разность переоценок на дату начисления", "USD", "accrual_date"),
    ("accrual_nav_diff_usd", "Разность NAV на дату начисления", "USD", "accrual_date"),
    ("pay_day_earned_diff_usd", "Разность новых начислений в день выплаты", "USD", "pay_close"),
    ("paid_diff_usd", "Разность условных выплат по выбранному праву", "USD", "pay_close"),
)
YEAR_CLAIMS = (
    ("closings", "Общие закрытия", "дней"),
    ("quantity_days", "Закрытия с разным количеством", "дней"),
    ("composition_days", "Закрытия с разным набором выпусков", "дней"),
    ("rights_days", "Закрытия с разными правами", "дней"),
    ("later_target_days", "Последующие сигналы с разными целями", "сигналов"),
    ("later_order_days", "Последующие сигналы с разными заявками", "сигналов"),
    ("price_move_diff_usd", "Годовой вклад разности переоценок", "USD"),
    ("earned_diff_usd", "Годовой вклад разности начислений", "USD"),
    ("negative_fee_diff_usd", "Годовой вклад разности комиссий", "USD"),
    ("nav_diff_usd", "Разность NAV в конце года", "USD"),
)
ARCHIVE_CLAIMS = (
    ("mean_bp_per_month", "Средняя разность логарифмического роста H-M", "б.п./месяц"),
    ("threshold_bp_per_month", "Ориентир практической величины", "б.п./месяц"),
    ("exact_block_low_bp", "Нижняя граница пересборки полугодовых блоков", "б.п./месяц"),
    ("exact_block_high_bp", "Верхняя граница пересборки полугодовых блоков", "б.п./месяц"),
    ("block_months", "Длина блока принятого сравнения", "месяцев"),
)


def claim(id_part: str, scope: str, period: str, metric: str, value, unit: str,
          source: str, key: dict, column: str, limit: str) -> dict:
    location = "|".join(f"{name}={item}" for name, item in key.items()) + f"|field={column}"
    return dict(id=f"{ROLE}-{id_part}", scope=scope, period=period, metric=metric,
                value="UNKNOWN" if value is None else plain(value), unit=unit,
                source_path=(ROLE_DIR / "output" / f"{source}.csv").as_posix(), source_key=location, limit=limit)


def claims(result: Study):
    for row in opening_rows(result):
        if row["case"] != "separate/exact":
            continue
        year, model = row["year"], row["model"]
        key = dict(year=year, model=model, case=row["case"])
        for column, metric, unit in OPENING_CLAIMS:
            period = row.get("next_signal" if column.startswith("next") else "signal", year)
            yield claim(f"{year}-{model.lower()}-{column}", "SYNTHETIC", period, f"{metric}, {model}",
                        row.get(column), unit, "opening", key, column, SYNTH_LIMIT)
        if year == "2019":
            controls = (("start_usd", "Исходный капитал", "USD"), ("fee_bp", "Модельная комиссия", "б.п."),
                        ("cap_after_fee_pct", "Потолок отдельной доли после комиссии", "% капитала после комиссии"),
                        ("signal_price_usd", "Общая сигнальная отметка", "USD/акция"),
                        ("scenario_count", "Число равновероятных сценариев", "сценариев"),
                        ("mean_bp", "Средняя сценарная доходность выпуска", "б.п."), ("variance", "Сценарная дисперсия", "доля²"))
            if model == "H":
                controls += (("kelly_slope", "Краевая производная Келли", "на долю капитала"),)
            else:
                controls = (("gamma", "Коэффициент неприятия риска Марковица", "ед."),)
            for column, metric, unit in controls:
                yield claim(f"{year}-{model.lower()}-{column}", "SYNTHETIC", row.get("signal", year), metric,
                            row.get(column), unit, "opening", key, column, SYNTH_LIMIT)
    for row in single_rows(result.mechanism):
        year = row["year"]
        for column, metric, unit, date_field in MECHANISM_CLAIMS:
            yield claim(f"{year}-{column}", "SYNTHETIC", row.get(date_field, year), metric, row.get(column), unit,
                        "mechanism", dict(year=year, pair=PAIR), column, SYNTH_LIMIT)
    for group, scope, source, spec, limit in (
        (result.year, "SYNTHETIC", "year_balance", YEAR_CLAIMS, SYNTH_LIMIT),
        (result.archive, "ARCHIVE", "archive_scale", ARCHIVE_CLAIMS, ARCHIVE_LIMIT),
    ):
        for row in single_rows(group):
            year = row["year"]
            for column, metric, unit in spec:
                yield claim(f"{year}-{column}-{scope.lower()}", scope, year, metric, row.get(column), unit,
                            source, dict(year=year, pair=PAIR), column, limit)


def tables(result: Study):
    return (
        ("opening", OPENING, opening_rows(result)),
        ("mechanism", MECHANISM, single_rows(result.mechanism)),
        ("year_balance", YEAR, single_rows(result.year)),
        ("archive_scale", ARCHIVE, single_rows(result.archive)),
        ("claims", CLAIMS, claims(result)),
    )


def summary(result: Study) -> dict:
    synthetic = [part.data for part in result.year.values() if part.data is not None]
    return dict(role=ROLE, status=result.status, input_revision=REVISION, inputs=result.hashes,
                findings=dict(synthetic=[csv_row(row) for row in synthetic],
                              archive=[csv_row(part.data) for part in result.archive.values() if part.data is not None],
                              synthetic_quantity_day_count=sum(row["quantity_days"] for row in synthetic) if len(synthetic) == 2 else "UNKNOWN",
                              role_market_conclusion="UNKNOWN", new_market_run="STOP"),
                limits=[SYNTH_LIMIT, ARCHIVE_LIMIT, "Фактическое исполнение, рыночное преимущество и годовой риск не установлены"],
                issues=[asdict(issue) for issue in result.issues],
                text_sources=[source_path(name).as_posix() for name in ("synth_text", "archive_text")])

"""Последовательный прогон R89 по утвержденным входам"""

from collections import defaultdict
import csv
from datetime import timedelta
from hashlib import sha256
import json
from pathlib import Path

from replay import (
    AFTER_CLOSE, FORECAST_FIELDS, KEY, OUTCOME_FIELDS, PAIRS, PAIR_COUNT, SCORE_FIELDS, Evaluator, Refusal,
    aggregate, build_plan, delta_sign, iso, need,
)


SOURCE = "ba8a4c46742b74d2368c71a3e1b87d855b869bc3"
HQ = Path("research/hq_reviews")
R89 = HQ / "r89"
YEARS = ("2019", "2020", "2021")
OUTCOME_PATH = R89 / "shared/outcomes.csv"
CALENDAR_FIELDS = ("year", "date", "trading", "settlement", "signal")


def verify_file(root, name, expected):
    path = root / name
    need(path.is_file(), name, "Закрепленная проекция отсутствует", "UNKNOWN")
    need(sha256(path.read_bytes()).hexdigest() == expected, name, "Проекция расходится с SHA-256 описи")


def checked_manifest(root):
    """Проверить метаданные и прогнозы. Хеш исходов сверяется по окончании раскрытия"""
    hashes = {}
    manifest = root / R89 / "sol_2.sha256"
    for line in manifest.read_text(encoding="utf-8").splitlines():
        expected, file = line.split(maxsplit=1)
        if file != OUTCOME_PATH.as_posix():
            verify_file(root, file, expected)
        hashes[file] = expected
    return hashes


def read_rows(root, path, fields):
    with (root / path).open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        need(reader.fieldnames == list(fields), path.as_posix(), "Столбцы расходятся с описью")
        rows = list(reader)
        need(all(None not in row and None not in row.values() for row in rows), path.as_posix(), "Структура CSV нарушена")
        return rows


def load_forecast_plan(root):
    calendar = read_rows(root, HQ / "r80/panel/calendar.csv", CALENDAR_FIELDS)
    table = read_rows(root, R89 / "shared/forecasts.csv", FORECAST_FIELDS)
    forecasts = defaultdict(list)
    for row in table:
        forecasts[row["year"], row["signal"]].append(row)
    plans = {}
    for year in YEARS:
        days = [row for row in calendar if row["year"] == year]
        dates = [iso(row["date"], year) for row in days]
        terminal = "2020-12-30" if year == "2020" else f"{year}-12-31"
        need(dates and dates[0].isoformat() == f"{int(year)-1}-12-31" and dates[-1].isoformat() == terminal
             and all(right - left == timedelta(days=1) for left, right in zip(dates, dates[1:])),
             year, "Неполная или переставленная календарная шкала")
        need(all(row[flag] in ("0", "1") for row in days for flag in ("trading", "settlement", "signal")),
             year, "Неверный календарный признак")
        trading = [row["date"] for row in days if row["trading"] == "1"]
        signals = [row["date"] for row in days if row["signal"] == "1"]
        supplied = sorted(signal for yyyy, signal in forecasts if yyyy == year)
        need(len(trading) == 253 and len(signals) == 12 and signals == supplied, year,
             "Сетка сигналов расходится с прогнозами")
        plans[year] = build_plan(year, trading, signals)
    need(set(forecasts) == {(year, period.signal) for year, plan in plans.items() for period in plan.periods},
         "forecasts", "Прогноз другого старта")
    return plans, dict(forecasts)


class OutcomeArchive:
    """Чтение ровно одного ожидаемого срока. Файл открывается только по запросу"""

    def __init__(self, path, offset=0):
        self.path = path
        self.offset = offset

    def take(self, year, signal):
        label = f"{year}/{signal}/outcome"
        need(self.path.is_file(), label, "Файл исходов отсутствует", "UNKNOWN")
        with self.path.open("rb") as file:
            header = next(csv.reader([file.readline().decode("utf-8")]))
            need(header == list(OUTCOME_FIELDS), label, "Столбцы исходов расходятся с описью")
            if self.offset:
                file.seek(self.offset)
            rows = []
            for i, j in PAIRS:
                line = file.readline()
                need(bool(line), f"{label}/{i}/{j}", "Отсутствует ожидаемая строка исходов")
                values = next(csv.reader([line.decode("utf-8")]))
                need(len(values) == len(header) and tuple(values[:4]) == (year, signal, str(i), str(j)),
                     f"{label}/{i}/{j}", "Пропуск, повтор или чужой срок исходов")
                rows.append(dict(zip(header, values, strict=True)))
            self.offset = file.tell()
        return rows

    def audit_no_horizon(self, year, signal, forecasts):
        """На границе года проверить пустые строки последнего сигнала"""
        rows = self.take(year, signal)
        for actual, expected in zip(rows, forecasts, strict=True):
            need(all(actual[key] == expected[key] for key in KEY)
                 and actual["status"] == "NO_HORIZON"
                 and not any(actual[key] for key in ("entry", "exit", "sessions", "y_i", "y_j", "winner")),
                 f"{year}/{signal}/NO_HORIZON", "Последний сигнал содержит чужой ключ или исход")

    def check_end(self):
        with self.path.open("rb") as file:
            file.seek(self.offset)
            need(file.read(1) == b"", "outcomes", "Строки после последнего известного ключа")


def replay(evaluator, forecasts, archive, through=None):
    if through is not None:
        need(through in evaluator.plan.trading, evaluator.plan.year, "Граница вне календаря")
    for day in evaluator.plan.trading[evaluator.closed:]:
        if through is not None and day > through:
            break
        offset = archive.offset
        try:
            step = evaluator.advance(day, AFTER_CLOSE, lambda y, s: forecasts.get((y, s), []), archive.take)
        except Refusal:
            archive.offset = offset
            raise
        yield step


def summarize_periods(plan, scores):
    timeline, dates, last = [], [], []
    for period in plan.periods:
        common = dict(year=plan.year, signal=period.signal, entry=period.entry, exit=period.exit)
        score = scores.get(period.signal)
        row = dict(common, forecast_pairs=PAIR_COUNT, known=score["known"] if score else 0,
                   unknown=score["unknown"] if score else 0, no_horizon=0 if score else PAIR_COUNT,
                   available_after=period.exit, status="MATURED" if score else "NO_HORIZON")
        timeline.append(row)
        if score is not None:
            stats = aggregate([score])
            fields = ("h_brier", "b_brier", "delta", "h_direction", "b_direction")
            dates.append(dict(common, **{key: score[key] for key in SCORE_FIELDS},
                              **{key: stats[key] for key in fields}, sign=delta_sign(stats["delta"])))
        else:
            last.append(row)
    return timeline, dates, last


def compare_timing(plan, by_close, scores):
    """Ретроспективный зачет предыдущего срока на его новом сигнале"""
    rows = []
    for index, period in enumerate(plan.periods):
        actual = by_close[period.signal]
        early = aggregate(scores[other.signal] for other in plan.periods[:index])
        old_sign, early_sign = actual["sign"], delta_sign(early["delta"])
        if old_sign == early_sign:
            status = "NO_EVALUATION" if old_sign == "UNKNOWN" else "UNCHANGED"
        elif old_sign == "UNKNOWN":
            status = "FIRST_EVALUATION_EARLY"
        elif {old_sign, early_sign} == {"B", "H"}:
            status = "STRICT_FLIP"
        else:
            status = "ZERO_BOUNDARY"
        ahead = plan.periods[index - 1] if index else None
        rows.append(dict(
            year=plan.year, signal=period.signal, actual_dates=actual["evaluated_dates"],
            early_dates=early["evaluated_dates"], actual_pairs=actual["known"], early_pairs=early["known"],
            actual_delta=actual["delta"], early_delta=early["delta"],
            actual_sign=old_sign, early_sign=early_sign, status=status,
            premature_signal=ahead.signal if ahead and ahead.exit > period.signal else "",
            earliest_after=ahead.exit if ahead and ahead.exit > period.signal else "",
        ))
    return rows


def run_full(root, checkpoint=True):
    hashes = checked_manifest(root)
    plans, forecasts = load_forecast_plan(root)
    outcome_file = root / OUTCOME_PATH
    source = OutcomeArchive(outcome_file)
    daily, gaps, timeline, dates, last, timing = [], [], [], [], [], []
    checkpoints, scores_by_year = {}, {}
    for year, plan in plans.items():
        evaluator = Evaluator(plan)
        cut = plan.periods[6].signal
        if checkpoint:
            steps = list(replay(evaluator, forecasts, source, cut))
            saved = dict(day=cut, outcome_offset=source.offset, state=evaluator.snapshot())
            checkpoints[year] = saved
            restored = json.loads(json.dumps(saved, ensure_ascii=False))
            evaluator = Evaluator.restore(plan, restored["state"])
            source = OutcomeArchive(outcome_file, restored["outcome_offset"])
            steps.extend(replay(evaluator, forecasts, source))
        else:
            steps = list(replay(evaluator, forecasts, source))
        final = plan.periods[-1].signal
        source.audit_no_horizon(year, final, forecasts[year, final])
        for step in steps:
            gaps.extend(step.pop("gaps"))
        daily.extend(steps)
        by_close = {row["date"]: row for row in steps}
        t, d, l = summarize_periods(plan, evaluator.scores)
        timeline.extend(t)
        dates.extend(d)
        last.extend(l)
        timing.extend(compare_timing(plan, by_close, evaluator.scores))
        scores_by_year[year] = evaluator.scores
    source.check_end()
    verify_file(root, OUTCOME_PATH.as_posix(), hashes[OUTCOME_PATH.as_posix()])

    gaps.sort(key=lambda row: tuple(row[key] for key in KEY[:4]))
    combined = [score for scores in scores_by_year.values() for score in scores.values()]
    metrics = {year: aggregate(scores.values()) for year, scores in scores_by_year.items()}
    metrics["ALL"] = aggregate(combined)
    metrics["ALL_WITHOUT_2021_08_31"] = aggregate(
        score for year, scores in scores_by_year.items() for signal, score in scores.items()
        if (year, signal) != ("2021", "2021-08-31")
    )
    return dict(timeline=timeline, daily=daily, date_scores=dates, last_signals=last,
                timing=timing, gaps=gaps, checkpoints=checkpoints, metrics=metrics, hashes=hashes)

"""Ошибки передачи цены относительно однократного масштабирования."""

import re
from collections import Counter
from dataclasses import dataclass
from fractions import Fraction


REGIMES = ("0", "1", "2")
PHASES = ("signal", "close", "execution")
PRICE_FIELDS = ("source_cents", "m0_cents", "m1_cents", "m2_cents")
ERROR_KINDS = ("repeat", "nominal")
BP = 10_000
RATIONAL = re.compile(r"[+-]?[0-9]+(?:/[0-9]+)?")


@dataclass(frozen=True)
class Sample:
    regime: str
    phase: str
    signal: str
    date: str
    security_id: str
    scale: Fraction
    nominal_cents: int
    correct_cents: int
    repeated_cents: int

    def error_bp(self, kind):
        price = self.repeated_cents if kind == "repeat" else self.nominal_cents
        return Fraction(BP * (price - self.correct_cents), self.correct_cents)

    @property
    def order_key(self):
        return self.date, self.signal, self.security_id, self.phase


def _index_scales(scale_rows):
    scales = {}
    for row in scale_rows:
        regime, date = row["regime"], row["date"]
        key = regime, date
        if regime not in REGIMES or key in scales:
            raise ValueError(f"Недопустимый ключ шкалы {key}")
        raw = row["scale"]
        if not isinstance(raw, str) or not RATIONAL.fullmatch(raw):
            raise ValueError(f"Шкала не задана рациональной строкой {key}")
        try:
            scale = Fraction(raw)
        except (ValueError, ZeroDivisionError) as error:
            raise ValueError(f"Недопустимая дробь шкалы {key}") from error
        if scale <= 0:
            raise ValueError(f"Неположительная шкала {key}")
        scales[key] = scale
    return scales


def _cents(raw, key):
    if not isinstance(raw, str) or not raw.isascii() or not raw.isdecimal():
        raise ValueError(f"Недопустимая цена в центах {key}")
    cents = int(raw)
    if cents <= 0:
        raise ValueError(f"Неположительная цена в центах {key}")
    return cents


def _collect_samples(price_rows, scales):
    samples = {(regime, phase): [] for regime in REGIMES for phase in PHASES}
    unknown = Counter()
    seen = set()
    conditional = 0
    for row in price_rows:
        phase, signal, date, security_id = (
            row[name] for name in ("phase", "signal", "date", "security_id")
        )
        if phase == "conditional_close":
            conditional += 1
            continue
        key = phase, signal, date, security_id
        if phase not in PHASES or key in seen:
            raise ValueError(f"Недопустимый ключ обычной цены {key}")
        seen.add(key)
        if row["status"] == "UNKNOWN":
            if any(row[name] != "" for name in PRICE_FIELDS):
                raise ValueError(f"Цена указана на неизвестной строке {key}")
            unknown[phase] += 1
            continue
        if row["status"] != "OK":
            raise ValueError(f"Неизвестный статус обычной цены {key}")
        nominal = _cents(row["source_cents"], key)
        for regime in REGIMES:
            scale = scales.get((regime, date))
            if scale is None:
                raise ValueError(f"Отсутствует шкала для {regime}/{date}")
            correct = _cents(row[f"m{regime}_cents"], (regime, *key))
            if round(nominal * scale) != correct:
                raise ValueError(f"Опубликованная цена расходится с однократной шкалой {(regime, *key)}")
            samples[regime, phase].append(
                Sample(regime, phase, signal, date, security_id, scale, nominal, correct, round(correct * scale))
            )
    return samples, unknown, conditional


def _witness(sample, error_kind, witness_kind):
    return {
        "regime": sample.regime,
        "phase": sample.phase,
        "error_kind": error_kind,
        "witness": witness_kind,
        "signal": sample.signal,
        "date": sample.date,
        "security_id": sample.security_id,
        "scale": str(sample.scale),
        "nominal_cents": sample.nominal_cents,
        "correct_cents": sample.correct_cents,
        "repeated_cents": sample.repeated_cents,
        "error_bp": str(sample.error_bp(error_kind)),
        "repeat_error_bp": str(sample.error_bp("repeat")),
        "nominal_error_bp": str(sample.error_bp("nominal")),
    }


def _error_fields(samples, kind):
    errors = [(sample, sample.error_bp(kind)) for sample in samples]
    unchanged = [(sample, error) for sample, error in errors if error == 0]
    nonunit = [(sample, error) for sample, error in unchanged if sample.scale != 1]
    numeric = [error for _, error in errors]
    fields = {
        f"{kind}_unchanged": len(unchanged),
        f"{kind}_same_nonunit": len(nonunit),
        f"{kind}_unchanged_fraction": str(Fraction(len(unchanged), len(errors))) if errors else None,
        f"{kind}_min_bp": str(min(numeric)) if errors else None,
        f"{kind}_max_bp": str(max(numeric)) if errors else None,
        f"{kind}_max_abs_bp": str(max(map(abs, numeric))) if errors else None,
    }
    witnesses = []
    if errors:
        low, _ = min(errors, key=lambda pair: (pair[1], pair[0].order_key))
        high, _ = min(errors, key=lambda pair: (-pair[1], pair[0].order_key))
        witnesses.extend((_witness(low, kind, "MIN"), _witness(high, kind, "MAX")))
    if unchanged:
        same, _ = min(unchanged, key=lambda pair: pair[0].order_key)
        witnesses.append(_witness(same, kind, "UNCHANGED"))
    if nonunit:
        same, _ = min(nonunit, key=lambda pair: pair[0].order_key)
        witnesses.append(_witness(same, kind, "UNCHANGED_NONUNIT"))
    return fields, witnesses


def _summarize(samples, unknown):
    fields = {
        "known": len(samples),
        "unknown": unknown,
        "unit_scale_count": sum(sample.scale == 1 for sample in samples),
        "nonunit_scale_count": sum(sample.scale != 1 for sample in samples),
        "repeat_zero": sum(sample.repeated_cents == 0 for sample in samples),
    }
    witnesses = []
    for kind in ERROR_KINDS:
        error_fields, examples = _error_fields(samples, kind)
        fields.update(error_fields)
        witnesses.extend(examples)
    return fields, witnesses


def _summary_examples(samples):
    examples = {}
    for kind in ERROR_KINDS:
        candidates = [sample for sample in samples if sample.error_bp(kind)]
        if candidates:
            highest = min(
                candidates,
                key=lambda sample: (-abs(sample.error_bp(kind)), sample.regime, sample.order_key),
            )
            examples[f"{kind}_max_abs"] = _witness(highest, kind, "MAX_ABS")
    coincidences = [sample for sample in samples if sample.scale != 1
                    and sample.nominal_cents == sample.correct_cents == sample.repeated_cents]
    if coincidences:
        same = min(coincidences, key=lambda sample: (sample.regime, sample.order_key))
        examples["unchanged_nonunit"] = _witness(same, "repeat", "UNCHANGED_NONUNIT")
    return examples


def price_errors(price_rows, scale_rows):
    """Сверяет опубликованные цены и считает две ошибки выбора по фазам и режимам."""
    samples, unknown, conditional = _collect_samples(price_rows, _index_scales(scale_rows))
    summaries, witnesses, regimes = [], [], {}
    for regime in REGIMES:
        regime_samples = []
        for phase in PHASES:
            group = samples[regime, phase]
            fields, examples = _summarize(group, unknown[phase])
            summaries.append({"regime": regime, "phase": phase, **fields})
            witnesses.extend(examples)
            regime_samples.extend(group)
        regimes[regime], _ = _summarize(regime_samples, sum(unknown.values()))
    all_samples = [sample for group in samples.values() for sample in group]
    return {
        "summary": {
            "known_price_rows": regimes["0"]["known"],
            "unknown_price_rows": sum(unknown.values()),
            "excluded_conditional_rows": conditional,
            "known_regime_selections": len(all_samples),
            "regimes": regimes,
            "examples": _summary_examples(all_samples),
        },
        "rows": {"price_errors.csv": summaries, "price_error_examples.csv": witnesses},
    }

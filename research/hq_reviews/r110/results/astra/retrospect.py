"""Только после расчета на дату сигнала. Диагностика ошибок с использованием конца TEST"""

from fractions import Fraction


def mean(values):
    """Точное сложение дробей деревом для длинных рядов с разными знаменателями"""
    layer = list(values)
    size = len(layer)
    if not size:
        return None
    while len(layer) > 1:
        layer = [layer[j] + layer[j + 1] for j in range(0, len(layer) - 1, 2)] + (
            layer[-1:] if len(layer) % 2 else [])
    return layer[0] / size


def versions(tape, last):
    """Каждый изменившийся интервал один раз, включая записи вне обучающего набора"""
    result = []
    for i in tape.keys:
        for end in range(1, last + 1):
            values = [tape.ret(i, end, u) for u in range(end, min(end + 2, last) + 1)]
            if len(set(values)) < 2:
                continue
            result.append(dict(key=i, end=end, signal=end - 1,
                               change="DELAY" if values[0] is None else "REVISION",
                               first_change=next(end + d for d, v in enumerate(values) if v != values[0]),
                               at_end=values[0], after1=values[1], final=values[-1]))
    return result


def compare(h, mode, base, alternative, width):
    common = sorted(base.keys() & alternative.keys())
    diffs = {k: alternative[k] - base[k] for k in common if alternative[k] != base[k]}
    before, after = mean(base.values()), mean(alternative.values())
    if not common or before is None or after is None:
        raise ValueError("UNKNOWN comparison")
    shift = sum(diffs.values(), Fraction()) / len(common)
    biggest = max(diffs, key=lambda k: abs(diffs[k])) if diffs else None
    return dict(h=h, error=mode, original=len(base), result=len(alternative),
                common=len(common), added=len(alternative)-len(common), lost=len(base)-len(common),
                different_means=len(diffs), before=before, after=after, delta=after-before,
                common_shift=shift, composition=after-before-shift,
                max_abs_shift=abs(diffs[biggest]) if biggest else Fraction(),
                max_t=biggest[0] if biggest else None, max_key=biggest[1] if biggest else None,
                min_full60=width["min_full"], ready8=width["ready"], first_ready8=width["first_ready"],
                longest=width["longest"])


def diagnose(tape, frozen, h, last, sample, windows, report_window):
    """В каждом сравнении меняется одно правило, метка по-прежнему на u"""
    end_keys = {i for i in tape.keys if tape.member(i, last) == 1}
    base = {}
    revised = {}
    filtered = {}
    replaced = {}
    changes = []
    for t, signals in frozen.items():
        for i in tape.keys:
            history = signals.get(i)
            if history is not None:
                base[t, i] = sum(history, Fraction()) / h
                if i in end_keys:
                    filtered[t, i] = replaced[t, i] = base[t, i]
            elif i in end_keys and tape.member(i, t) != 1:
                hypothetical = sample(i, t, h, t, lambda key, date: 1, tape.ret)
                if hypothetical is not None:
                    replaced[t, i] = sum(hypothetical[0], Fraction()) / h

            if t < h or tape.member(i, t) != 1:
                continue
            # Заведомо ошибочная подмена прошлых доходностей поздними версиями
            ends = range(t - h + 1, t + 1)
            late = tuple(tape.ret(i, e, last) for e in ends)
            if None not in late:
                revised[t, i] = (base[t, i] if history == late else sum(late, Fraction()) / h)
            if history == late or (history is None and (t, i) not in revised):
                continue
            affected = [e for e, v in zip(ends, late) if tape.ret(i, e, t) != v]
            a, b = base.get((t, i)), revised.get((t, i))
            changes.append(dict(t=t, h=h, key=i, ends=affected,
                                change="ADDED" if a is None else "LOST" if b is None else "REVISED",
                                mean_signal=a, mean_late=b,
                                delta=None if a is None or b is None else b-a))

    results = []
    comparison = {u: dict(u=u, h=h) for u in range(h + 60, last + 1)}
    for mode, alternative in (("LATE_VERSIONS", revised), ("LAST_FILTER", filtered),
                              ("LAST_REPLACE", replaced)):
        by_signal = {t: [] for t in frozen}
        for t, i in alternative:
            by_signal[t].append(i)
        rows = windows(tape, by_signal, h)
        for row in rows:
            if row["u"] in comparison:
                comparison[row["u"]][mode + "_full60"] = row["full60"]
                comparison[row["u"]][mode + "_rows"] = row["rows"]
        results.append(compare(h, mode, base, alternative, report_window(rows)))
    return results, changes, comparison

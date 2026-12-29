"""Периоды управления и потребность в датах. Год определяется по return_month"""

from collections import defaultdict
from fractions import Fraction

from training import MASKS, block, shift


def runs(labels, ok):
    """Число серий и самая длинная серия, при равенстве первая"""
    count = length = best = 0
    start = end = ""
    for i, good in enumerate(ok):
        if not good:
            length = 0
            continue
        if not length:
            count += 1
        length += 1
        if length > best:
            best, start, end = length, labels[i-length+1], labels[i]
    return count, best, start, end


def by_mask(panel, mask):
    p = mask+"_"
    signal = [r["month"] for r in panel]
    years = defaultdict(list)
    passed = []
    overlap = []
    for r in panel:
        current = r[p+"status"] == "PASS"
        passed.append(current)
        years[r["return_month"][:4]].append(current)
        overlap.append(current and r[p+"common"] is not None and r[p+"common"] >= 16)
    full = [len(v) == 12 and all(v) for v in years.values()]
    n, longest, start, end = runs(signal, passed)
    ny, longest_y, start_y, end_y = runs(list(years), full)
    widths = [r[p+"current"] for r in panel if r[p+"current"] is not None]
    any60 = [r[p+"any60"] == "PASS" for r in panel]
    same_lag = [r[p+"any60_lag2"] == "PASS" for r in panel]
    own_years = defaultdict(list)
    for r, ok in zip(panel, overlap, strict=True):
        own_years[r["return_month"][:4]].append(ok)
    return dict(known_months=len(widths), keys=sum(widths) if widths else None,
                min_width=min(widths, default=None), max_width=max(widths, default=None),
                at_least_16=sum(v >= 16 for v in widths) if widths else None,
                at_least_200=sum(v >= 200 for v in widths) if widths else None,
                ready=sum(passed), fail=sum(r[p+"status"] == "FAIL" for r in panel),
                unknown=sum(r[p+"status"] == "UNKNOWN" for r in panel),
                first=signal[passed.index(True)] if any(passed) else "",
                any60=sum(any60), any60_first=signal[any60.index(True)] if any(any60) else "",
                any60_lag2=sum(same_lag), runs=n, longest=longest,
                longest_first=start, longest_last=end, full_years=sum(full), year_runs=ny,
                longest_years=longest_y, first_year=start_y, last_year=end_y,
                common16=sum(overlap), first_common16=signal[overlap.index(True)] if any(overlap) else "",
                common16_years=sum(len(v) == 12 and all(v) for v in own_years.values()))


def subset(panel, first, last):
    return [r for r in panel if str(first) <= r["return_month"][:4] <= str(last)]


def periods(panel, ranges):
    out = []
    for a, b in ranges:
        rows = subset(panel, a, b)
        for mask in MASKS:
            out.append(dict(first_year_managed=a, last_year_managed=b, mask=mask,
                            required=len(rows), **by_mask(rows, mask)))
    return out


def horizons(panel, sizes, short):
    windows, needs = [], []
    for years in sizes:
        rows = panel[-12*years:]
        first, last = rows[0]["month"], rows[-1]["month"]
        known = sum(r["source"] == "OK" for r in rows)
        stats = {mask: by_mask(rows, mask) for mask in MASKS}
        w = dict(years=years, required=len(rows), first_month=first, last_month=last,
                 market_status="UNKNOWN")
        for mask, label in short.items():
            w[label+"_ready"] = stats[mask]["ready"]
        w.update(key_months=known, missing_key_months=len(rows)-known, new_account_years=0)
        for mask, label in short.items():
            w.update({label+"_"+k: v for k, v in stats[mask].items()
                      if k not in ("ready", "known_months")})
        windows.append(w)
        # Первому решению предшествует 60 обучающих сигналов и месяц до него
        history = block(first)
        missing = [m for m in history if not any(r["month"] == m and r["source"] == "OK" for r in panel)]
        needs.append(dict(years=years, first_signal=first, first_training=history[0],
                          last_training=history[-1], lag_month=shift(first, -1), needed_training=60,
                          missing_training=len(missing), missing_dates="|".join(missing),
                          sessions_before_first_training=253, session_start="",
                          session_start_status="UNKNOWN", first_needed_signal=history[0],
                          last_needed_signal=last, total_signal_span=12*years+61,
                          missing_source_months=12*years+61-known, minimum_training_keys=16*60))
    return windows, needs


def compare_width(panel):
    """Цена дополнительных условий на одних и тех же доступных датах"""
    out = []
    for base, extra in (("price7", "market4"), ("market4", "full5"), ("price7", "full5")):
        for period in ("ALL_KEYS", "JOINT_READY"):
            rows = [r for r in panel if r[base+"_current"] is not None and r[extra+"_current"] is not None
                    and (period == "ALL_KEYS" or r[base+"_status"] == r[extra+"_status"] == "PASS")]
            if not rows:
                continue
            n = sum(r[base+"_current"] for r in rows)
            m = sum(r[extra+"_current"] for r in rows)
            out.append(dict(base=base, extra=extra, period=period, months=len(rows),
                            first=rows[0]["month"], last=rows[-1]["month"], base_keys=n,
                            extra_keys=m, lost_keys=n-m, share_lost=str(Fraction(n-m, n)) if n else None))
    return out


def supply(panel, windows, index):
    """Каждый учебный месяц один раз, при первом включении в обязательный блок"""
    out = []
    for window in windows:
        start = window["first_month"]
        rows = panel[-window["required"]:]
        cutoff = index.time(start)
        for mask in MASKS:
            history = index.select(cutoff, mask, month=start) if cutoff else None
            initial = {m: len(history.history[m]) if history and m in history.history
                       and m not in history.incomplete else None for m in block(start)}
            initial.update({r["block_end"]: r[mask+"_latest_block_examples"] for r in rows[1:]})
            absent = [m for m, n in initial.items() if n is None]
            thin = {m: 16-n for m, n in initial.items() if n is not None and n < 16}
            narrow = [r["month"] for r in rows
                      if r[mask+"_current"] is not None and r[mask+"_current"] < 16]
            out.append(dict(years=window["years"], mask=mask, origins=len(initial),
                            unknown_origins=len(absent), unknown_dates="|".join(absent),
                            thin_origins=len(thin), missing_examples_known=sum(thin.values()),
                            needed_by_date="|".join(f"{m}={n}" for m, n in thin.items()),
                            thin_current_dates="|".join(narrow)))
    return out

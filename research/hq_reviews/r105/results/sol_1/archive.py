"""Разложение потерь состава по опубликованным агрегатам, отдельно от TEST"""

import csv
from collections import defaultdict
from datetime import date
from fractions import Fraction
from statistics import mean


START_YEARS = (1997, 1987, 1982, 1972)
MONTHS = tuple(f"{year}-{month:02d}" for year in range(1972, 2022) for month in range(1, 13))
FIELDS = ("signal", "return_month", "members", "p", "continuous", "h60", "mask")


def read_funnel(path):
    out = []
    with path.open(newline="", encoding="utf-8") as file:
        reader = csv.DictReader(file)
        if tuple(reader.fieldnames or ()) != FIELDS:
            raise ValueError("STOP: неожиданные поля funnel")
        for raw in reader:
            month = raw["return_month"]
            try:
                signal = date.fromisoformat(raw["signal"])
                expected_year, month_index = divmod(signal.year * 12 + signal.month, 12)
                if month != f"{expected_year}-{month_index + 1:02d}":
                    raise ValueError(f"{month}: месяц не следует за сигналом")
                members, p, mask = (int(raw[key]) for key in ("members", "p", "mask"))
                continuous, h60 = (int(raw[key]) if raw[key] else None for key in ("continuous", "h60"))
            except (TypeError, ValueError) as error:
                raise ValueError(f"STOP: неверный формат funnel, месяц {month}") from error
            if members <= 0 or not 0 <= p <= members or mask not in (0, 1):
                raise ValueError(f"STOP: неверный состав или признак mask, месяц {month}")
            if (continuous is None) != (h60 is None):
                raise ValueError(f"STOP: непарные границы continuous и H60, месяц {month}")
            known = h60 is not None
            if known and not 0 <= h60 <= continuous <= p:
                raise ValueError(f"STOP: нарушена вложенность funnel, месяц {month}")
            out.append(dict(
                signal=raw["signal"], return_month=month, mask=mask, status="OK" if known else "UNKNOWN",
                members=members, p=p, continuous=continuous, h60=h60,
                p_loss=members - p, continuity_loss=p - continuous if known else None,
                h60_loss=continuous - h60 if known else None,
                continuity_loss_of_p=ratio(p - continuous, p) if known else None,
            ))
    if tuple(row["return_month"] for row in out) != MONTHS:
        raise ValueError("STOP: нарушена ось из 600 месяцев funnel")
    return out


def ratio(a, b):
    return Fraction(a, b) if b else None


def comparisons(rows, loss, source, full_weight):
    shares = [ratio(row[loss], row[source]) for row in rows if row[source]]
    pooled = ratio(sum(row[loss] for row in rows), full_weight) if rows else None
    average = mean(shares) if shares else None
    return pooled, average, pooled - average if average is not None else None


def aggregate(rows, period, mask=None):
    known = [row for row in rows if row["h60"] is not None]
    m, p, c, h = (sum(row[key] for row in known) for key in ("members", "p", "continuous", "h60"))
    raw_m, raw_p = (sum(row[key] for row in rows) for key in ("members", "p"))
    status = "OK" if len(known) == len(rows) else "UNKNOWN"
    result = dict(
        period=period, mask=mask, status=status,
        months=len(rows), known_months=len(known), unknown_months=len(rows) - len(known),
        members_all=raw_m, p_all=raw_p, p_loss_all=raw_m - raw_p,
        members_known=m if known else None, p_known=p if known else None,
        continuous=c if known else None, h60=h if known else None,
        p_loss=m-p if known else None, continuity_loss=p-c if known else None, h60_loss=c-h if known else None,
        total_loss=m-h if known else None,
        p_loss_pooled_all=ratio(raw_m - raw_p, raw_m),
        p_loss_month_mean_all=mean(ratio(row["p_loss"], row["members"]) for row in rows),
        continuity_loss_of_members=ratio(p-c, m),
        h60_loss_of_members=ratio(c-h, m),
        continuity_share_of_p_to_h60_loss=ratio(p-c, p-h),
        continuity_share_of_members_to_h60_loss=ratio(p-c, m-h),
        retained_h60_share_of_members=ratio(h, m),
    )
    for name, loss, src, total in (
        ("p_loss", "p_loss", "members", m),
        ("continuity_loss", "continuity_loss", "p", p),
        ("h60_loss", "h60_loss", "continuous", c),
    ):
        pooled, monthly, gap = comparisons(known, loss, src, total)
        result[f"{name}_pooled"] = pooled
        result[f"{name}_month_mean"] = monthly
        result[f"{name}_pooled_minus_month_mean"] = gap
    return result


def analyze(rows):
    by_year = defaultdict(list)
    for row in rows:
        by_year[row["return_month"][:4]].append(row)
    years = [aggregate(group, year) for year, group in by_year.items()]
    windows, mask_rows = [], []
    for start in START_YEARS:
        label = f"{start}-2021"
        group = [row for row in rows if row["return_month"][:4] >= str(start)]
        windows.append(aggregate(group, label))
        for flag in (0, 1):
            segment = [row for row in group if row["mask"] == flag]
            if segment:
                mask_rows.append(aggregate(segment, label, flag))
    return years, windows, mask_rows


def summarize(rows, years, windows, masks):
    known_months = [row for row in rows if row["h60"] is not None]
    known_years = [row for row in years if row["known_months"]]
    widest = windows[-1]["period"]
    wide_comparison = [row for row in masks if row["period"] == widest]
    return dict(
        years_covered=len(years), windows=windows, masks=masks,
        mask1_first_month=next(row["return_month"] for row in rows if row["mask"]),
        mask1_minus_mask0_widest_pooled=(
            wide_comparison[1]["continuity_loss_pooled"] - wide_comparison[0]["continuity_loss_pooled"]
        ),
        max_months=dict(
            count=max(known_months, key=lambda row: row["continuity_loss"]),
            share=max(known_months, key=lambda row: row["continuity_loss_of_p"]),
        ),
        max_years=dict(
            count=max(known_years, key=lambda row: row["continuity_loss"]),
            share=max(known_years, key=lambda row: row["continuity_loss_pooled"]),
        ),
        max_windows=dict(
            count=max(windows, key=lambda row: row["continuity_loss"]),
            share=max(windows, key=lambda row: row["continuity_loss_pooled"]),
        ),
        unknown_months=sum(row["status"] == "UNKNOWN" for row in rows),
    )

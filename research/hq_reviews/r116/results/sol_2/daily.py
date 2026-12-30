"""Поток собственных остатков по датам исходной панели."""

from collections import defaultdict
import csv
import gzip
from itertools import groupby


PATH_FIELDS = ("signal", "issue", "date", "old", "quote", "factor", "basis_failure", "cash_failure")
PATCH_FIELDS = ("issue", "date", "main", "cta_first", "reason", "aux_disagrees")
EVENT_FIELDS = ("signal", "issue", "date", "entry", "kind", "status", "factor", "basis_failure",
                "cash_failure", "cash", "due", "fix", "fix_due")
METHODS = ("old", "main", "cta_first")
CLASSES = ("READY", "PRICE", "UNIT", "PRICE_AND_UNIT")


def read(path, fields, through=None, ordered=False):
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8", newline="") as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != fields:
            raise ValueError(f"STOP заголовок {path.name}")
        for row in reader:
            if row["date"] is None:
                raise ValueError(f"STOP отсутствует дата {path.name}/{reader.line_num}")
            if through is not None and row["date"] > through:
                if ordered:
                    break
                continue
            if None in row or None in row.values():
                raise ValueError(f"STOP поля {path.name}/{reader.line_num}")
            yield row


def flag(raw):
    if raw not in ("0", "1"):
        raise ValueError("STOP неверный двоичный флаг")
    return raw == "1"


def _key(row, api):
    return api.day(row["date"]), api.issue_number(row["issue"])


def patches(path, api, through=None):
    records = {}
    for row in read(path, PATCH_FIELDS, through):
        key = _key(row, api)
        if key in records or not row["reason"]:
            raise ValueError(f"STOP конфликт поправки {key}")
        flag(row["aux_disagrees"])
        records[key] = row
    return records


def events(path, api, through=None):
    records = defaultdict(list)
    for row in read(path, EVENT_FIELDS, through):
        date, issue = _key(row, api)
        signal = api.day(row["signal"])
        if signal > date:
            raise ValueError(f"STOP будущее событие пути {signal}/{issue}/{date}")
        flag(row["entry"])
        flag(row["basis_failure"])
        flag(row["cash_failure"])
        if row["kind"] not in ("splits", "dividends") or not row["status"]:
            raise ValueError(f"STOP вид события {signal}/{issue}/{date}")
        if row["status"] == "quantity_split_with_document":
            if row["kind"] != "splits" or api.price(row["factor"]) is None:
                raise ValueError(f"STOP коэффициент документированного сплита {signal}/{issue}/{date}")
        records[signal, issue, date].append(row)
    return records


def unit_break(row, day_events, is_entry):
    if row["quote"] not in ("OK", "BASIS", "BAR"):
        raise ValueError("STOP неизвестный статус исходной цены")
    basis_failure = flag(row["basis_failure"])
    if any(flag(event["entry"]) != is_entry for event in day_events):
        raise ValueError("STOP события не согласованы с началом пути")
    if any(flag(event["basis_failure"]) or
           (event["kind"] == "splits" and event["status"] != "quantity_split_with_document")
           for event in day_events):
        return "UNIT_EVENT"
    if basis_failure:
        return "UNIT_ROW"
    if row["quote"] == "BASIS":
        return "UNIT_QUOTE"
    return None


def classify(priced, units_known):
    if units_known:
        return "READY" if priced else "PRICE"
    return "UNIT" if priced else "PRICE_AND_UNIT"


def stream(source, api, through=None):
    """Использовать поправку и события текущего ключа пути, сохраняя свой флаг единицы."""
    if through is not None:
        api.day(through)
    patch_index = patches(source / "overlay.csv", api, through)
    event_index = events(source / "events.csv.gz", api, through)
    paths = read(source / "paths.csv.gz", PATH_FIELDS, through, ordered=True)
    breaks = {}
    last_key = None
    for key, group in groupby(paths, key=lambda row: _key(row, api)):
        if last_key is not None and key <= last_key:
            raise ValueError(f"STOP нарушен порядок сессий {key}")
        last_key = key
        date, issue = key
        rows = list(group)
        patch = patch_index.pop(key, None)
        for row in rows:
            signal = row["signal"]
            path = signal, issue
            date_events = event_index.pop((*path, date), ())
            first_break = unit_break(row, date_events, path not in breaks)
            if path not in breaks or (breaks[path] is None and first_break is not None):
                breaks[path] = (date, first_break) if first_break is not None else None
            initial_failure = breaks[path]
            units_known = initial_failure is None
            result = api.carry(rows, patch, units_known)
            prices = api.price(row["old"]), result["main"], result["cta_first"]
            prices_known = tuple(price is not None for price in prices)
            if prices_known[0] != (row["quote"] == "OK"):
                raise ValueError(f"STOP исходная цена противоречит статусу {signal}/{issue}/{date}")

            classes = tuple(classify(priced, units_known) for priced in prices_known)
            if (classes[1] == "READY") != result["usable"] or (classes[2] == "READY") != result["usable_cta"]:
                raise ValueError("STOP признаки применимости не согласованы с ценой и единицей")
            if patch is not None:
                result_reason = patch["reason"]
            elif result["main"] is not None:
                result_reason = "PATH"
            else:
                result_reason = "PATH_CONFLICT" if any(item["old"] for item in rows) else "NO_MARK"
            causes = (
                row["quote"] if not prices_known[0] else "",
                result_reason if result["main"] is None else "",
                result_reason if result["cta_first"] is None else "",
            )
            yield dict(
                date=date, signal=signal, issue=issue, old_quote=row["quote"], unit_break=initial_failure,
                cash_failure=flag(row["cash_failure"]), event_rows=len(date_events),
                status=classes, prices=prices, price_known=prices_known, price_reasons=causes,
                units_known=units_known, overlay_reason=result_reason,
                has_patch=patch is not None, group_size=len(rows), first_in_group=row is rows[0],
            )
    if patch_index or event_index:
        raise ValueError("STOP есть поправка или событие вне строк исходного пути")

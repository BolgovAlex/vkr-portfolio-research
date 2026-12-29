"""Чистый разбор двух строк заголовка и выбор пары на переданных строках"""

import csv
import re
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import date
from fractions import Fraction

MONTHS = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
DATE_IN_TITLE = re.compile(
    r"\b([A-Z][a-z]{2}) (\d{1,2}),? "
    r"(?:\d{2}:\d{2}:\d{2}(?:\.\d+)? (?:[A-Z]{2,4} )?)?(\d{4})\b",
    re.ASCII,
)
CLOCK = re.compile(r"(\d{2}):(\d{2}):(\d{2})(?:\.(\d+))?", re.ASCII)
SEQUENCE = re.compile(r"[0-9]+(?:\.[0-9]+)*")
NUMBER = re.compile(r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)")

REQUIRED = {
    "legacy": (
        "Symbol", "MsgCat", "MsgType", "PartId", "Suffix", "Network",
        "OutputTime", "SeqNum", "LastPrice", "TotVolume", "PrClsDate",
    ),
    "pillar": (
        "Symbol", "instrumentType", "Msg Cat/Type", "partiId",
        "primaryListingMarketPartiId", "TransTime", "SeqNum", "lastClosePrice",
        "totalVolume", "prevClosePriceDate",
    ),
}
MODERN_KIND = {
    "ConsolidatedEODSummary": "cons",
    "ParticipantEODSummary": "part",
    "ConsEOD": "cons",
    "PartEOD": "part",
}
LEGACY_KIND = {"Con_EOD": "cons", "Part_EOD": "part"}
NYSE = {"N", "NYSE"}


@dataclass(frozen=True)
class Header:
    status: str
    reason: str = ""
    schema: str = ""
    layout: str = ""
    columns: tuple[str, ...] = ()


@dataclass(frozen=True)
class Message:
    version: tuple
    line: int
    suffix: str
    primary: str
    prior: str
    price: str
    volume: str


@dataclass(frozen=True)
class Pair:
    status: str
    reason: str = ""
    cons_line: int | None = None
    part_line: int | None = None
    price_usd: Fraction | None = None


def _matches_date(day: str, banner: str) -> bool:
    try:
        dt = date.fromisoformat(day)
    except ValueError:
        return False
    matches = DATE_IN_TITLE.findall(" ".join(banner.split()))
    if len(matches) != 1:
        return False
    month, number, year = matches[0]
    return (month, int(number), int(year)) == (MONTHS[dt.month - 1], dt.day, dt.year)


def _schema(columns: tuple[str, ...]) -> str:
    return "legacy" if "MsgCat" in columns else "pillar"


def _has_required(columns: tuple[str, ...], schema: str) -> bool:
    return all(columns.count(name) == 1 for name in REQUIRED[schema])


def r87_accepts(day: str, banner: str, fields: str) -> bool:
    if not banner.isascii() or not fields.isascii() or not _matches_date(day, banner):
        return False
    try:
        columns = tuple(next(csv.reader([fields])))
    except csv.Error:
        return False
    return _has_required(columns, _schema(columns))


def parse_header(day: str, banner: str, fields: str) -> Header:
    if not banner.isascii() or not fields.isascii():
        return Header("STOP", "HEADER_NOT_ASCII")
    if "\r" in banner or "\n" in banner or "\r" in fields or "\n" in fields:
        return Header("STOP", "HEADER_MULTILINE")
    if not _matches_date(day, banner):
        return Header("STOP", "HEADER_DATE")
    try:
        columns = tuple(next(csv.reader([fields], strict=True)))
    except csv.Error:
        return Header("STOP", "HEADER_CSV")
    schema = _schema(columns)
    if not _has_required(columns, schema):
        return Header("STOP", "REQUIRED_COLUMNS", schema=schema)
    if "" in columns or len(set(columns)) != len(columns):
        return Header("STOP", "AMBIGUOUS_COLUMNS", schema=schema)
    if schema == "legacy":
        layout = "LEGACY"
    else:
        layout = "PILLAR_WITH_TICK" if "tick" in columns else "PILLAR_WITHOUT_TICK"
    return Header("OK", schema=schema, layout=layout, columns=columns)


def _version(clock: str, sequence: str, line: int) -> tuple:
    match = CLOCK.fullmatch(clock.lstrip("_"))
    clean_seq = sequence.lstrip("_")
    if not match or not SEQUENCE.fullmatch(clean_seq):
        raise ValueError("Некорректное время или последовательность")
    hh, mm, ss = map(int, match.group(1, 2, 3))
    if hh > 23 or mm > 59 or ss > 59:
        raise ValueError("Недопустимое время")
    fractional = Fraction("0." + (match.group(4) or "0"))
    return (hh, mm, ss, fractional, tuple(int(part) for part in clean_seq.split(".")), line)


def select_pair(header: Header, symbol: str, lines: Iterable[str]) -> Pair:
    """Выбирает последние версии у двух потоков по одному символу

    lines начинается с третьей строки файла и обрабатывается без сети
    """

    if header.status != "OK":
        return Pair("STOP", header.reason)
    latest = {}
    legacy = header.schema == "legacy"
    for line, raw in enumerate(lines, start=3):
        try:
            values = next(csv.reader([raw], strict=True))
        except csv.Error:
            return Pair("STOP", "ROW_CSV")
        if len(values) != len(header.columns):
            return Pair("STOP", "ROW_WIDTH")
        row = dict(zip(header.columns, (value.strip() for value in values), strict=True))
        if row["Symbol"] != symbol:
            continue
        if legacy:
            if row["MsgCat"] != "Equity" or row["Network"] != "A":
                continue
            kind = LEGACY_KIND.get(row["MsgType"])
            time, participant = row["OutputTime"], row["PartId"]
            primary, suffix = "", row["Suffix"]
            prior, price, volume = row["PrClsDate"], row["LastPrice"], row["TotVolume"]
        else:
            if row["instrumentType"] != "Equity":
                continue
            kind = MODERN_KIND.get(row["Msg Cat/Type"])
            time, participant = row["TransTime"], row["partiId"]
            primary, suffix = row["primaryListingMarketPartiId"], ""
            prior = row["prevClosePriceDate"]
            price, volume = row["lastClosePrice"], row["totalVolume"]
        if kind is None or (kind == "part" and participant not in NYSE):
            continue
        try:
            order = _version(time, row["SeqNum"], line)
        except ValueError:
            return Pair("STOP", "ROW_VERSION")
        if kind not in latest or order > latest[kind].version:
            latest[kind] = Message(order, line, suffix, primary, prior, price, volume)
    return _compatible_pair(latest.get("cons"), latest.get("part"), legacy)


def _compatible_pair(cons: Message | None, part: Message | None, legacy: bool) -> Pair:
    if cons is None or part is None:
        return Pair(
            "UNKNOWN", "MISSING_STREAM",
            cons.line if cons else None, part.line if part else None,
        )
    evidence = (cons.line, part.line)
    if legacy and (cons.suffix != part.suffix or cons.suffix not in {"", "XD"}):
        return Pair("UNKNOWN", "SUFFIX", *evidence)
    if not legacy and cons.primary not in NYSE:
        return Pair("UNKNOWN", "PRIMARY", *evidence)
    if cons.prior.strip("_") or part.prior.strip("_"):
        return Pair("UNKNOWN", "CARRIED_CLOSE", *evidence)

    prices = (cons.price.lstrip("_"), part.price.lstrip("_"))
    if not all(NUMBER.fullmatch(value) for value in prices):
        return Pair("UNKNOWN", "PRICE", *evidence)
    con_price, part_price = map(Fraction, prices)
    if con_price <= 0 or con_price != part_price:
        return Pair("UNKNOWN", "PRICE", *evidence)

    volumes = (cons.volume.lstrip("_"), part.volume.lstrip("_"))
    if not all(NUMBER.fullmatch(value) for value in volumes):
        return Pair("UNKNOWN", "VOLUME", *evidence)
    con_volume, part_volume = map(Fraction, volumes)
    if part_volume <= 0 or con_volume < part_volume:
        return Pair("UNKNOWN", "VOLUME", *evidence)
    return Pair("OK", "", *evidence, con_price)

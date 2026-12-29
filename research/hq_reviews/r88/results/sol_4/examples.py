"""Искусственные примеры для проверки формата, без рыночных строк"""

from dataclasses import dataclass
from fractions import Fraction

from cta import Pair, parse_header, r87_accepts, select_pair

DATE = "2019-01-02"
BANNER = "Wed Jan  2 20:47:54 EST 2019 prod"
LEGACY = "MsgCat,MsgType,Network,SeqNum,OutputTime,Symbol,Suffix,PartId,PrClsDate,LastPrice,TotVolume"
MODERN = (
    "Msg Cat/Type,TransTime,SeqNum,Symbol,instrumentType,partiId,prevClosePriceDate,"
    "lastClosePrice,totalVolume,primaryListingMarketPartiId"
)


def old_row(kind, *, seq="_20.1", clock="_16:15:12.264", suffix="", party="N",
            prior="", price="100.00", volume="390", symbol="SYN"):
    return ",".join(("Equity", kind, "A", seq, clock, symbol, suffix, party, prior, price, volume))


def new_row(kind, *, party="NYSE", primary="N", price="100.000", volume="390", prior="",
            seq="_20.1", trailing=None):
    columns = [kind, "_16:15:12.264", seq, "SYN", "Equity", party, prior, price, volume, primary]
    if trailing is not None:
        columns.append(trailing)
    return ",".join(columns)


@dataclass(frozen=True)
class Case:
    name: str
    status: str
    reason: str = ""
    lines: tuple[str, ...] = ()
    banner: str = BANNER
    fields: str = LEGACY
    cons_line: int | None = None
    part_line: int | None = None

    def result(self) -> Pair:
        return select_pair(parse_header(DATE, self.banner, self.fields), "SYN", self.lines)


def cases():
    cons = old_row("Con_EOD")
    part = old_row("Part_EOD", volume="125")
    old_pair = (cons, part)
    return (
        Case("carried_close", "UNKNOWN", "CARRIED_CLOSE",
             (*old_pair, old_row("Con_EOD", seq="_20.2", prior="20181231")), cons_line=5, part_line=4),
        Case("duplicate_optional", "STOP", "AMBIGUOUS_COLUMNS", fields=LEGACY + ",Tick,Tick"),
        Case("duplicate_required", "STOP", "REQUIRED_COLUMNS", fields=LEGACY + ",LastPrice"),
        Case("empty_previous_day", "OK", lines=(old_row("Con_EOD", prior="________"), part),
             cons_line=3, part_line=4),
        Case("legacy_xd", "OK", lines=(old_row("Con_EOD", suffix="XD"), old_row("Part_EOD", suffix="XD")),
             cons_line=3, part_line=4),
        Case("long_row", "STOP", "ROW_WIDTH", (cons, part + ",extra")),
        Case("malformed_quoting", "STOP", "ROW_CSV", (cons, '"unterminated')),
        Case("mismatched_suffix", "UNKNOWN", "SUFFIX",
             (*old_pair, old_row("Part_EOD", suffix="XD", seq="_20.2")), cons_line=3, part_line=5),
        Case("modern_long_types", "OK", lines=(
            new_row("ConsolidatedEODSummary", trailing=""),
            new_row("ParticipantEODSummary", volume="125", trailing=""),
        ), fields=MODERN + ",tick", cons_line=3, part_line=4),
        Case("modern_short_types", "OK", lines=(
            new_row("ConsEOD"), new_row("PartEOD", volume="125"),
        ), fields=MODERN, cons_line=3, part_line=4),
        Case("numeric_sequence", "OK", lines=(
            old_row("Con_EOD", seq="_20.10"), old_row("Con_EOD", seq="_20.9", price="105.00"), part,
        ), cons_line=3, part_line=5),
        Case("short_row", "STOP", "ROW_WIDTH", (cons, part.rsplit(",", 1)[0])),
        Case("unsupported_suffix", "UNKNOWN", "SUFFIX",
             (old_row("Con_EOD", suffix="Z"), old_row("Part_EOD", suffix="Z")), cons_line=3, part_line=4),
        Case("wrong_date", "STOP", "HEADER_DATE", banner="Thu Jan 3 20:47:54 EST 2019 prod"),
    )


def parser_checks():
    rows = []
    for case in cases():
        result = case.result()
        expected = Pair(
            case.status, case.reason, case.cons_line, case.part_line,
            Fraction(100) if case.status == "OK" else None,
        )
        if result != expected:
            raise AssertionError(f"{case.name}: {result} != {expected}")
        rows.append({
            "case": case.name,
            "source": "SYNTHETIC_ONLY",
            "r87_accept": int(r87_accepts(DATE, case.banner, case.fields)),
            "status": result.status,
            "reason": result.reason,
            "cons_line": result.cons_line,
            "part_line": result.part_line,
            "price_usd": format(result.price_usd, ".6f") if result.price_usd is not None else "",
            "check": "PASS",
        })
    return rows

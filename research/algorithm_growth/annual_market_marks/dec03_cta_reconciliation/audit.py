"""Повтор CTA SPY, покрытия 149 provisional имен и NYSE IBM Auction Charts."""

from argparse import ArgumentParser
import ast
import csv
from datetime import date
from decimal import Decimal
import gzip
import hashlib
import importlib
import json
from pathlib import Path
import sys
import types
import zlib
import zipfile


HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]
ANNUAL = ROOT / "research/algorithm_growth/annual_market_marks"
SOURCE_URL = "https://ftp.nyse.com/cts_summary_files/CTA.Summary.EODSUM.20261202.csv"
PROVISIONAL = ANNUAL / "dec02_observations/corporate_actions_crosscheck/classified_marks.csv"
QUOTE_SNAPSHOT = ANNUAL / "dec02_observations/quote_snapshot/results.csv"


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def load_cta_module(parse_summary):
    """Загрузить функцию day_marks из cta.py без тяжелых зависимостей всего проекта."""
    aliases_path = ROOT / "research/stages/s02/public_window_2026/november_preflight/price_probe.py"
    tree = ast.parse(aliases_path.read_text(encoding="utf-8"))
    aliases = next(ast.literal_eval(node.value) for node in tree.body
                   if isinstance(node, ast.Assign)
                   and any(isinstance(target, ast.Name) and target.id == "CTA_ALIASES"
                           for target in node.targets))
    names = {
        "research.stages.s02.public_window_2026.november_preflight.price_probe": {"CTA_ALIASES": aliases},
        "tools.data_foundation.sources_cta_summary": {"parse_summary": parse_summary},
        "research.algorithm_growth.annual_market_marks.nocp": {
            "expected_sessions": lambda _: [], "reference_universe": lambda _: []},
    }
    for module_name, attributes in names.items():
        module = types.ModuleType(module_name)
        module.__dict__.update(attributes)
        sys.modules[module_name] = module
    return importlib.import_module("research.algorithm_growth.annual_market_marks.cta")


def parse_spy_row(day, body, receipt, spy_audit):
    if (receipt["day"] != day or sha256(body) != receipt["body_sha256"] or
            len(body) != receipt["file_bytes"] or body.count(b"\n") - 3 != receipt["messages"]):
        raise ValueError(f"CTA raw или квитанция не совпали за {day}")
    normalized = body.replace(b"\nFractionalConsolidatedEODSummary,", b"\nConsolidatedEODSummary,")
    normalized = normalized.replace(b"\nFractionalParticipantEODSummary,", b"\nParticipantEODSummary,")
    parsed, _, _, schema = spy_audit.parse_summary(normalized, {"SPY"}, date.fromisoformat(day))
    if len(parsed) != 1 or parsed[0]["source_symbol"] != "SPY":
        raise ValueError(f"Закрепленный парсер не вернул ровно одну строку SPY за {day}")
    mark = parsed[0]
    duplicates, _ = spy_audit.count_spy_keys(normalized)
    primary = mark["cta_primary_close_usd"]
    consolidated = mark["cta_consolidated_close_usd"]
    return {
        "date": day, "status": "verified", "raw_body_sha256": receipt["body_sha256"],
        "primary_listing_market": mark["cta_primary_listing_market"],
        "primary_close_usd": primary, "primary_open_usd": mark["cta_primary_open_usd"],
        "primary_time": mark["cta_primary_time"], "primary_source_line": mark["cta_primary_source_line"],
        "consolidated_close_usd": consolidated, "consolidated_time": mark["cta_consolidated_time"],
        "consolidated_source_line": mark["cta_consolidated_source_line"],
        "close_difference_usd": primary - consolidated,
        "close_difference_bps_vs_consolidated": (primary / consolidated - 1) * 10000,
        "duplicate_spy_message_keys": duplicates, "schema": schema,
    }


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--sources-zip", type=Path, required=True,
                        help="Сохраненный VKR_S08_DEC03_CTA_IBM_2026-12-03.zip")
    parser.add_argument("--out", type=Path, default=HERE / "result.json")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()

    raw_dir = HERE / "raw"
    body_gz_path = raw_dir / "CTA.Summary.EODSUM.20261202.csv.gz"
    body = gzip.decompress(body_gz_path.read_bytes())
    receipt = json.loads((raw_dir / "CTA.Summary.EODSUM.20261202.csv.json").read_text())
    if sha256(body) != receipt["body_sha256"] or len(body) != receipt["file_bytes"]:
        raise ValueError("CTA SHA или размер не совпал с квитанцией")
    if body.count(b"\n") - 3 != receipt["messages"]:
        raise ValueError("Число сообщений CTA не совпало с квитанцией")
    with zipfile.ZipFile(args.sources_zip) as archive:
        if archive.testzip() is not None:
            raise ValueError("CRC архива исходников не прошел")
        manifest = {line.split(maxsplit=1)[1].strip(): line.split(maxsplit=1)[0]
                    for line in archive.read("SHA256SUMS").decode("ascii").splitlines()}
        if (set(archive.namelist()) != manifest.keys() | {"SHA256SUMS"} or
                len(archive.namelist()) != len(manifest) + 1 or
                any(sha256(archive.read(name)) != digest for name, digest in manifest.items())):
            raise ValueError("SHA256SUMS исходников не прошел")
        old_gz = archive.read("source/CTA.Summary.EODSUM.20261201.csv.gz")
        old_receipt = json.loads(archive.read("source/CTA.Summary.EODSUM.20261201.csv.json"))
        packaged_new_body = archive.read("source/CTA.Summary.EODSUM.20261202.csv")
        auction_bodies = {
            day: archive.read(f"source/NYSE_auction_charts_IBM_{day}.json")
            for day in ("2026-12-01", "2026-12-02")
        }
    if sha256(packaged_new_body) != receipt["body_sha256"] or packaged_new_body != body:
        raise ValueError("CTA 02.12 в ZIP исходников не совпал с локальным снимком")
    old_body = gzip.decompress(old_gz)
    with PROVISIONAL.open(encoding="utf-8", newline="") as stream:
        provisional = {row["symbol"] for row in csv.DictReader(stream)
                       if row["observation_type"] == "provisional_regular_close"}
    if len(provisional) != 149:
        raise ValueError(f"Ожидалось 149 предварительных имен, получено {len(provisional)}")
    with QUOTE_SNAPSHOT.open(encoding="utf-8", newline="") as stream:
        exchange_counts = {}
        for row in csv.DictReader(stream):
            if row["symbol"] in provisional:
                exchange_counts[row["exchange"]] = exchange_counts.get(row["exchange"], 0) + 1
    if sum(exchange_counts.values()) != len(provisional):
        raise ValueError("Не все 149 имен найдены в исходном котировочном снимке")

    sys.path.insert(0, str(ROOT))
    spy_audit = importlib.import_module(
        "research.algorithm_growth.annual_market_marks.spy_close_comparison.audit")
    cta_module = load_cta_module(spy_audit.parse_summary)
    cta_slice, marks = cta_module.day_marks(raw_dir, "2026-12-02", provisional | {"SPY"})
    old = parse_spy_row("2026-12-01", old_body, old_receipt, spy_audit)
    new = parse_spy_row("2026-12-02", body, receipt, spy_audit)
    if old["primary_listing_market"] != "ARCA" or new["primary_listing_market"] != "ARCA":
        raise ValueError("SPY primary listing market ожидался ARCA")
    delta = Decimal(str(new["primary_close_usd"])) - Decimal(str(old["primary_close_usd"]))
    consolidated_delta = (Decimal(str(new["consolidated_close_usd"])) -
                          Decimal(str(old["consolidated_close_usd"])))
    relative_bps = (Decimal(str(new["primary_close_usd"])) /
                    Decimal(str(old["primary_close_usd"])) - 1) * Decimal(10000)
    coverage = {
        "provisional_denominator": len(provisional),
        "cta_primary_close_matches": sum(row["symbol"] in provisional and row["primary_close_usd"] is not None
                                          for row in marks),
        "cta_consolidated_close_matches": sum(row["symbol"] in provisional and row["cta_consolidated_close_usd"] is not None
                                              for row in marks),
        "cta_any_close_matches": sum(row["symbol"] in provisional and
                                     (row["primary_close_usd"] is not None or
                                      row["cta_consolidated_close_usd"] is not None) for row in marks),
    }
    result = {
        "source": receipt,
        "source_body_sha256": sha256(body),
        "source_body_bytes": len(body),
        "cta_day_marks": cta_slice,
        "provisional_149_coverage": coverage,
        "provisional_149_exchange_counts": exchange_counts,
        "spy": {
            "date_2026_12_01": old,
            "date_2026_12_02": new,
            "primary_minus_consolidated_usd_2026_12_02": Decimal(str(new["primary_close_usd"])) - Decimal(str(new["consolidated_close_usd"])),
            "primary_minus_consolidated_bps_2026_12_02": (Decimal(str(new["primary_close_usd"])) /
                                                           Decimal(str(new["consolidated_close_usd"])) - 1) * Decimal(10000),
            "change_usd_vs_2026_12_01": delta,
            "relative_change_pct_vs_2026_12_01": (Decimal(str(new["primary_close_usd"])) /
                                                   Decimal(str(old["primary_close_usd"])) - 1) * Decimal(100),
            "relative_change_bps_vs_2026_12_01": relative_bps,
            "primary_sign_vs_prior": 1 if delta > 0 else -1 if delta < 0 else 0,
            "consolidated_sign_vs_prior": 1 if consolidated_delta > 0 else -1 if consolidated_delta < 0 else 0,
            "parser_revision": spy_audit.PARSER_REVISION,
            "parser_source_sha256": spy_audit.PARSER_SHA256,
        },
        "sources_archive": {"file_name": args.sources_zip.name,
                            "sha256": sha256(args.sources_zip.read_bytes()),
                            "members_sha256_verified": len(manifest),
                            "crc_verified": True},
        "auction_charts": {},
        "limits": ["CTA EOD Summary охватывает Tape A/B, а не основную Tape C группу",
                   "149 provisional имен взяты из снимка 02.12 и не доказывают исторический состав портфеля",
                   "Дневное закрытие и аукционная цена не доказывают исполнение заявки или доступность цены до решения",
                   "Новые PIT и завершение рыночного года не заявляются"],
    }
    for day in ("12-01-2026", "12-02-2026"):
        day_iso = day[6:10] + "-" + day[:2] + "-" + day[3:5]
        payload_bytes = auction_bodies[day_iso]
        payload = json.loads(payload_bytes)
        expected_day = day[6:10] + "-" + day[:2] + "-" + day[3:5]
        row_dates = {row["tradeDate"][:10] for row in payload}
        times = [row["tradeDate"][11:] for row in payload]
        if (row_dates != {expected_day} or any((row["symbol"], row["mic"]) != ("IBM", "XNYS") for row in payload)
                or times != [f"15:{minute:02d}:00" for minute in range(55, 60)] + ["16:00:00"]):
            raise ValueError(f"Неожиданные даты или строки аукциона IBM {day}")
        last = payload[-1]
        result["auction_charts"][day] = {
            "url": f"https://www.nyse.com/api/auction-charts?symbol=IBM&tradeDate={day}&auctionType=closing",
            "rows": len(payload), "trade_dates": sorted(row_dates),
            "first": payload[0], "last_1600": last,
            "closingMatchedVolume_field_present": "closingMatchedVolume" in last,
            "quantity_api_field_at_1600": last["quantity"],
            "avgPairedQty_api_field_at_1600": last["avgPairedQty"],
            "avgImbalanceQty_api_field_at_1600": last["avgImbalanceQty"],
            "body_sha256": sha256(payload_bytes),
            "body_crc32": f"{zlib.crc32(payload_bytes) & 0xffffffff:08x}",
        }
    rendered = json.dumps(result, indent=2, ensure_ascii=False, default=str) + "\n"
    if args.check:
        if args.out.read_text(encoding="utf-8") != rendered:
            raise ValueError("Сохраненный результат сверки отличается")
    else:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(rendered, encoding="utf-8")
    print(json.dumps({"cta_messages": receipt["messages"], "cta_sha256": receipt["body_sha256"],
                      "spy_close_20261201": old["primary_close_usd"],
                      "spy_close_20261202": new["primary_close_usd"],
                      "spy_delta_usd": str(delta), "spy_delta_bps": str(relative_bps),
                      "coverage_149": coverage,
                      "ibm_rows": {day: result["auction_charts"][day]["rows"] for day in result["auction_charts"]}},
                     ensure_ascii=False))


if __name__ == "__main__":
    main()

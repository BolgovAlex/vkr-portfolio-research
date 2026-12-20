"""Извлечь только метаданные SEC из заранее закрепленных подач R16

Сначала проверяются четыре публичных входа и синтетически проверенный парсер
Путь к частным полным файлам передается только через --source
Полученное время относится к приему SEC, а не к публикации рыночных данных
Совпадение CIK в отчете не доказывает независимую связку выпуска и тикера
"""

import argparse
import collections
import csv
import hashlib
import io
import json
import os
import re
import stat
import sys
import tempfile
from datetime import date, datetime, timedelta
from pathlib import Path


HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]
CONTROL_FILES = {
    "queue": (REPO / "research/hq_reviews/r16/terra_a.csv", "99a59c469366d0c1ce740d65b0f67afd15be2382108668cc02f636df175249a2"),
    "mapping": (HERE / "target_map.csv", "86e1a957456dc2ed8b05b9403c5596216f1e836fa39b35ee472ce14acb3c1a3a"),
    "selection": (HERE / "filing_selection.csv", "9531149d8ac8ab18a135139bed9d049122d0a397150754e7a5a2fc2601838d9a"),
    "receipts": (HERE / "filing_pins.json", "e33b520649dced3b0eebeba42fde1825550051264befdcf1746fd2f6f11d1ddb"),
}
PARSER_SHA256 = "b91e24a6120316d3b60006911f76278bc3bd489eef05670dff46826ee047ffe9"
MAX_BYTES = 41943040
MAPPING_STATUS = "candidate_from_issuer_filing_not_independent_cusip_ticker_link"
QUEUE_FIELDS = ["year", "lag", "signal", "execution", "security_id", "prior_symbol", "group"]
MAP_FIELDS = ["symbol_hint", "target_security_id", "issuer_cik_candidate", "mapping_status"]
SELECTION_FIELDS = ["symbol_hint", "cik", "form", "filed_date", "filename", "source_quarter", "source_sha256", "selection_reason"]
OUTPUT_FIELDS = ["target_security_id", "symbol_hint", "issuer_cik_candidate", "form", "filed_date", "accession", "source_url", "selection_reason", "receipt_full_sha256", "metadata_status", "sec_acceptance_header_text", "acceptance_status", "publication_time_status", "mapping_status", "unknown_reason"]
GROUPS = {"critical_pair": 4, "critical_sale": 1, "outside_Q_positive": 74, "outside_Q_zero": 9, "no_nasdaq_row": 20}
BASE_RECEIPT_FIELDS = {"cik", "filed_date", "filename", "final_url", "form", "received_at_utc", "started_at_utc", "status", "symbol_hint", "url"}


class Stop(Exception):
    """Входы не прошли проверку, вывод исходных данных запрещен"""


class ReadFailure(Exception):
    """Содержимое частного файла недоступно или имеет неверный размер"""


def _require(condition):
    if not condition:
        raise Stop()


def _digest(raw):
    return hashlib.sha256(raw).hexdigest()


def _csv_rows(raw, fields):
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
    _require(reader.fieldnames == fields)
    rows = list(reader)
    _require(all(set(row) == set(fields) and all(isinstance(value, str) for value in row.values()) for row in rows))
    return rows


def _unique_json(pairs):
    result = {}
    for key, value in pairs:
        _require(key not in result)
        result[key] = value
    return result


def _date(value):
    _require(isinstance(value, str) and re.fullmatch(r"20(?:19|20|21)-[0-9]{2}-[0-9]{2}", value) is not None)
    parsed = date.fromisoformat(value)
    _require(parsed.isoformat() == value)
    return parsed


def _time(value):
    _require(isinstance(value, str))
    parsed = datetime.fromisoformat(value)
    _require(parsed.tzinfo is not None and parsed.utcoffset() == timedelta(0))
    return parsed


def _hex(value):
    return isinstance(value, str) and re.fullmatch(r"[0-9a-f]{64}", value) is not None


def _validate_controls(raw, expected):
    """Проверить все контрольные байты и связи до открытия частного каталога"""
    _require(set(raw) == set(expected) == set(CONTROL_FILES))
    for name in CONTROL_FILES:
        _require(isinstance(raw[name], bytes) and _hex(expected[name]) and _digest(raw[name]) == expected[name])
    queue = _csv_rows(raw["queue"], QUEUE_FIELDS)
    mapping = _csv_rows(raw["mapping"], MAP_FIELDS)
    selection = _csv_rows(raw["selection"], SELECTION_FIELDS)
    receipts = json.loads(raw["receipts"].decode("utf-8"), object_pairs_hook=_unique_json,
                          parse_constant=lambda unused: (_ for _ in ()).throw(Stop()))

    _require(len(queue) == 108 and len(mapping) == 29 and len(selection) == 65)
    _require(collections.Counter(row["group"] for row in queue) == GROUPS)
    _require(len({(row["signal"], row["security_id"]) for row in queue}) == 108)
    _require(len({(row["prior_symbol"], row["signal"]) for row in queue}) == 108)
    for row in queue:
        lag, signal, execution = (_date(row[name]) for name in ("lag", "signal", "execution"))
        _require(lag < signal < execution and row["year"] == str(execution.year))
        _require(re.fullmatch(r"CUSIP\.[0-9A-Z]{9}", row["security_id"]) is not None)
        _require(re.fullmatch(r"[A-Z]{1,6}", row["prior_symbol"]) is not None)

    by_symbol = {}
    for row in mapping:
        symbol, security, cik = row["symbol_hint"], row["target_security_id"], row["issuer_cik_candidate"]
        _require(re.fullmatch(r"[A-Z]{1,6}", symbol) is not None and symbol not in by_symbol)
        _require(re.fullmatch(r"CUSIP\.[0-9A-Z]{9}", security) is not None)
        _require(re.fullmatch(r"[1-9][0-9]{0,9}", cik) is not None and row["mapping_status"] == MAPPING_STATUS)
        by_symbol[symbol] = row
    _require(len({row["target_security_id"] for row in mapping}) == 29)
    _require(len({row["issuer_cik_candidate"] for row in mapping}) == 29)
    _require(set(by_symbol) == {row["prior_symbol"] for row in queue})
    for row in queue:
        _require(by_symbol[row["prior_symbol"]]["target_security_id"] == row["security_id"])

    by_filename = {}
    filenames = set()
    quarter_hashes = {}
    for row in selection:
        symbol = row["symbol_hint"]
        _require(symbol in by_symbol and row["cik"] == by_symbol[symbol]["issuer_cik_candidate"])
        filed = _date(row["filed_date"])
        _require(row["form"] in {"10-K", "10-Q"})
        match = re.fullmatch(r"edgar/data/([1-9][0-9]{0,9})/([0-9]{10}-(?:19|20|21)-[0-9]{6})\.txt", row["filename"])
        _require(match is not None and match.group(1) == row["cik"] and match.group(2)[11:13] == row["filed_date"][2:4])
        basename = match.group(2) + ".txt"
        _require(row["filename"] not in by_filename and basename not in filenames)
        filenames.add(basename)
        quarter = f"{filed.year}-Q{(filed.month + 2) // 3}"
        _require(row["source_quarter"] == quarter and _hex(row["source_sha256"]))
        quarter_hashes.setdefault(quarter, row["source_sha256"])
        _require(quarter_hashes[quarter] == row["source_sha256"])
        by_filename[row["filename"]] = row
    _require(len(filenames) == 65 and set(row["symbol_hint"] for row in selection) == set(by_symbol))

    # Отбор повторяется на закрепленном наборе кандидатов, каждое основание
    # связывается с конкретным выпуском и одной из трех дат очереди
    reasons = {name: set() for name in by_filename}
    for q in queue:
        candidates = [row for row in selection if row["symbol_hint"] == q["prior_symbol"]]
        prior = [row for row in candidates if row["filed_date"] <= q["lag"]]
        _require(bool(prior))
        latest = max(prior, key=lambda row: (row["filed_date"], row["filename"]))
        reasons[latest["filename"]].add("prior_to:" + q["signal"])
        for row in candidates:
            for stage in ("lag", "signal", "execution"):
                if row["filed_date"] == q[stage]:
                    reasons[row["filename"]].add("exact:" + stage + ":" + q[stage])
    for row in selection:
        _require(bool(reasons[row["filename"]]))
        _require(row["selection_reason"] == ";".join(sorted(reasons[row["filename"]])))

    _require(isinstance(receipts, dict) and set(receipts) == {"filings", "max_bytes", "selection_sha256"})
    _require(type(receipts["max_bytes"]) is int and receipts["max_bytes"] == MAX_BYTES)
    _require(receipts["selection_sha256"] == _digest(raw["selection"]))
    _require(isinstance(receipts["filings"], list) and len(receipts["filings"]) == 65)
    by_receipt = {}
    complete = partial = 0
    for pin in receipts["filings"]:
        _require(isinstance(pin, dict) and pin.get("filename") in by_filename and pin["filename"] not in by_receipt)
        selected = by_filename[pin["filename"]]
        _require(all(pin.get(field) == selected[field] for field in ("symbol_hint", "cik", "form", "filed_date", "filename")))
        url = "https://www.sec.gov/Archives/" + selected["filename"]
        _require(pin.get("url") == pin.get("final_url") == url and type(pin.get("status")) is int and pin["status"] == 200)
        _require(_time(pin.get("started_at_utc")) <= _time(pin.get("received_at_utc")))
        if set(pin) == BASE_RECEIPT_FIELDS | {"bytes", "sha256"}:
            _require(type(pin["bytes"]) is int and 0 < pin["bytes"] <= MAX_BYTES and _hex(pin["sha256"]))
            complete += 1
        elif set(pin) == BASE_RECEIPT_FIELDS | {"error", "partial_bytes", "partial_sha256"}:
            _require(pin["error"] == "body_exceeds_budget" and type(pin["partial_bytes"]) is int
                     and pin["partial_bytes"] == MAX_BYTES + 1 and _hex(pin["partial_sha256"]))
            partial += 1
        else:
            raise Stop()
        by_receipt[pin["filename"]] = pin
    _require(complete == 60 and partial == 5 and set(by_receipt) == set(by_filename))
    return [(row, by_symbol[row["symbol_hint"]], by_receipt[row["filename"]]) for row in selection]


def _load_pinned_parser():
    code = (HERE / "header_metadata_v3.py").read_bytes()
    _require(_digest(code) == PARSER_SHA256)
    namespace = {"__name__": "r16_pinned_header_metadata"}
    exec(compile(code, "header_metadata_v3.py", "exec"), namespace, namespace)
    _require(callable(namespace.get("metadata")))
    return namespace["metadata"]


class DirectoryReader:
    def __init__(self, path):
        # Каждый уровень проверяется при открытии относительно уже открытого
        # дескриптора, завершающий слеш не меняет обработку последнего уровня
        _require(os.sep == "/" and hasattr(os, "O_DIRECTORY") and hasattr(os, "O_NOFOLLOW")
                 and hasattr(os, "O_NONBLOCK") and os.open in os.supports_dir_fd)
        value = os.fspath(path)
        _require(isinstance(value, str) and value != "" and "\0" not in value and not value.startswith("//"))
        parts = value.split("/")
        _require(".." not in parts)
        flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
        fd = os.open("/" if value.startswith("/") else ".", flags)
        try:
            for part in parts:
                if part in ("", "."):
                    continue
                next_fd = os.open(part, flags, dir_fd=fd)
                old_fd, fd = fd, next_fd
                os.close(old_fd)
            if not stat.S_ISDIR(os.fstat(fd).st_mode):
                raise ReadFailure()
        except Exception:
            os.close(fd)
            raise
        self.fd = fd

    def read(self, name, size):
        _require(re.fullmatch(r"[0-9]{10}-(?:19|20|21)-[0-9]{6}\.txt", name) is not None)
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=self.fd)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_size != size or size > MAX_BYTES:
                raise ReadFailure()
            chunks, left = [], size + 1
            while left:
                block = os.read(fd, min(left, 1024 * 1024))
                if not block:
                    break
                chunks.append(block)
                left -= len(block)
            raw = b"".join(chunks)
            if len(raw) != size:
                raise ReadFailure()
            return raw
        finally:
            os.close(fd)

    def close(self):
        os.close(self.fd)


def _extract(scope, source, metadata):
    results = []
    for selected, mapping, pin in scope:
        accession = selected["filename"].rsplit("/", 1)[-1][:-4]
        result = {"target_security_id": mapping["target_security_id"], "symbol_hint": selected["symbol_hint"],
                  "issuer_cik_candidate": selected["cik"], "form": selected["form"],
                  "filed_date": selected["filed_date"], "accession": accession, "source_url": pin["url"],
                  "selection_reason": selected["selection_reason"], "receipt_full_sha256": pin.get("sha256", ""), "metadata_status": "UNKNOWN",
                  "sec_acceptance_header_text": "", "acceptance_status": "UNKNOWN",
                  "publication_time_status": "UNKNOWN", "mapping_status": MAPPING_STATUS,
                  "unknown_reason": ""}
        if "error" in pin:
            result["unknown_reason"] = "PARTIAL_RECEIPT_NO_FULL_DOCUMENT"
        elif source is None:
            result["unknown_reason"] = "SOURCE_DIRECTORY_UNAVAILABLE"
        else:
            try:
                raw = source.read(accession + ".txt", pin["bytes"])
            except (OSError, ReadFailure):
                result["unknown_reason"] = "SOURCE_FILE_UNAVAILABLE_OR_SIZE_MISMATCH"
            else:
                if not isinstance(raw, bytes) or len(raw) != pin["bytes"] or _digest(raw) != pin["sha256"]:
                    result["unknown_reason"] = "FULL_SIZE_OR_SHA256_MISMATCH"
                else:
                    try:
                        acceptance = metadata(raw, selected["cik"], accession, selected["form"], selected["filed_date"])
                        if not isinstance(acceptance, str) or (acceptance and not re.fullmatch(r"[0-9]{14}", acceptance)):
                            raise ValueError()
                        if acceptance:
                            parsed = datetime.strptime(acceptance, "%Y%m%d%H%M%S")
                            if parsed.date() != _date(selected["filed_date"]):
                                raise ValueError()
                    except Exception:
                        result["unknown_reason"] = "HEADER_PARSER_REJECTED"
                    else:
                        result["metadata_status"] = "HEADER_MATCHED"
                        result["sec_acceptance_header_text"] = acceptance
                        result["acceptance_status"] = "SEC_ACCEPTANCE_TEXT_ONLY" if acceptance else "UNKNOWN"
        results.append(result)
    return results


def _write_csv(rows, fields):
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=fields, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def _json_bytes(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("utf-8")


def _fixture():
    symbols = ["S" + chr(65 + i // 26) + chr(65 + i % 26) for i in range(29)]
    mapping = [{"symbol_hint": symbol, "target_security_id": "CUSIP." + str(300000000 + i),
                "issuer_cik_candidate": str(10001 + i), "mapping_status": MAPPING_STATUS}
               for i, symbol in enumerate(symbols)]
    windows = [("2021-02-01", "2021-02-02", "2021-02-03"), ("2021-03-01", "2021-03-02", "2021-03-03"),
               ("2021-03-31", "2021-04-01", "2021-04-02"), ("2021-04-30", "2021-05-01", "2021-05-02")]
    queue = []
    for i, item in enumerate(mapping):
        for lag, signal, execution in windows[:4 if i < 21 else 3]:
            queue.append({"year": "2021", "lag": lag, "signal": signal, "execution": execution,
                          "security_id": item["target_security_id"], "prior_symbol": item["symbol_hint"], "group": ""})
    groups = [name for name, count in GROUPS.items() for _ in range(count)]
    for row, group in zip(queue, groups):
        row["group"] = group
    selection = []
    serial = 1
    for i, item in enumerate(mapping):
        for filed in (["2021-01-15", "2021-02-15", "2021-03-31"] if i < 7 else ["2021-01-15", "2021-02-15"]):
            accession = f"{1000000000 + serial:010d}-21-{serial:06d}"
            selection.append({"symbol_hint": item["symbol_hint"], "cik": item["issuer_cik_candidate"],
                              "form": "10-Q" if serial % 2 else "10-K", "filed_date": filed,
                              "filename": f"edgar/data/{item['issuer_cik_candidate']}/{accession}.txt",
                              "source_quarter": "2021-Q1", "source_sha256": _digest(b"synthetic index"), "selection_reason": ""})
            serial += 1
    reasons = {row["filename"]: set() for row in selection}
    for q in queue:
        candidates = [row for row in selection if row["symbol_hint"] == q["prior_symbol"]]
        latest = max((row for row in candidates if row["filed_date"] <= q["lag"]), key=lambda row: (row["filed_date"], row["filename"]))
        reasons[latest["filename"]].add("prior_to:" + q["signal"])
        for row in candidates:
            for stage in ("lag", "signal", "execution"):
                if row["filed_date"] == q[stage]:
                    reasons[row["filename"]].add("exact:" + stage + ":" + q[stage])
    for row in selection:
        row["selection_reason"] = ";".join(sorted(reasons[row["filename"]]))
    selection_raw = _write_csv(selection, SELECTION_FIELDS).encode("utf-8")
    receipts, sources = [], {}
    for i, row in enumerate(selection):
        accession = row["filename"].rsplit("/", 1)[-1][:-4]
        stamp = row["filed_date"].replace("-", "")
        body = (f"<SEC-DOCUMENT>{accession}.txt : {stamp}\n<SEC-HEADER>{accession}.hdr.sgml : {stamp}\n"
                f"<ACCEPTANCE-DATETIME>{stamp}120000\nACCESSION NUMBER: {accession}\n"
                f"CONFORMED SUBMISSION TYPE: {row['form']}\nFILED AS OF DATE: {stamp}\nPUBLIC DOCUMENT COUNT: 1\n"
                f"FILER:\n\tCOMPANY DATA:\n\t\tCENTRAL INDEX KEY: {row['cik']}\n"
                f"</SEC-HEADER>\n<DOCUMENT>\n<TYPE>{row['form']}\n<SEQUENCE>1\n<TEXT>\nsynthetic\n</TEXT>\n</DOCUMENT>\n</SEC-DOCUMENT>\n").encode("ascii")
        url = "https://www.sec.gov/Archives/" + row["filename"]
        pin = {key: row[key] for key in ("symbol_hint", "cik", "form", "filed_date", "filename")}
        pin.update(url=url, final_url=url, status=200, started_at_utc="2021-12-30T00:00:00+00:00", received_at_utc="2021-12-30T00:00:01+00:00")
        if i < 60:
            pin.update(bytes=len(body), sha256=_digest(body))
            sources[accession + ".txt"] = body
        else:
            pin.update(error="body_exceeds_budget", partial_bytes=MAX_BYTES + 1, partial_sha256=_digest(b"synthetic partial"))
        receipts.append(pin)
    data = {"queue": _write_csv(queue, QUEUE_FIELDS).encode("utf-8"), "mapping": _write_csv(mapping, MAP_FIELDS).encode("utf-8"),
            "selection": selection_raw, "receipts": _json_bytes({"filings": receipts, "max_bytes": MAX_BYTES, "selection_sha256": _digest(selection_raw)})}
    return data, sources


class _MemoryReader:
    def __init__(self, contents):
        self.contents = contents
        self.reads = []

    def read(self, name, size):
        self.reads.append(name)
        if name not in self.contents:
            raise ReadFailure()
        return self.contents[name]


def _expected(raw):
    return {name: _digest(value) for name, value in raw.items()}


def _mutate_csv(raw, name, fields, change):
    changed = dict(raw)
    rows = _csv_rows(raw[name], fields)
    change(rows)
    changed[name] = _write_csv(rows, fields).encode("utf-8")
    return changed


def _mutate_selection(raw, change):
    changed = dict(raw)
    rows = _csv_rows(raw["selection"], SELECTION_FIELDS)
    old = rows[0]["filename"]
    change(rows[0])
    pin_data = json.loads(raw["receipts"].decode("utf-8"))
    pin = next(pin for pin in pin_data["filings"] if pin["filename"] == old)
    for name in ("symbol_hint", "cik", "form", "filed_date", "filename"):
        pin[name] = rows[0][name]
    pin["url"] = pin["final_url"] = "https://www.sec.gov/Archives/" + rows[0]["filename"]
    changed["selection"] = _write_csv(rows, SELECTION_FIELDS).encode("utf-8")
    pin_data["selection_sha256"] = _digest(changed["selection"])
    changed["receipts"] = _json_bytes(pin_data)
    return changed


def _test_directory_components():
    # Только синтетические каталоги и ссылки внутри временного TMPDIR
    temp_root = os.environ.get("TMPDIR") or tempfile.gettempdir()
    previous_fd = os.open(".", os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        with tempfile.TemporaryDirectory(prefix="r16-a23-synthetic-", dir=temp_root) as temporary:
            try:
                os.chdir(temporary)
                physical_root = os.getcwd()
                os.mkdir("actual")
                os.mkdir("actual/leaf")
                os.symlink("actual", "link_parent")
                os.symlink("leaf", "actual/link_last")
                good = ["actual/leaf", "./actual//leaf/", physical_root + "/actual/leaf",
                        physical_root + "/actual/./leaf/"]
                for path in good:
                    reader = DirectoryReader(path)
                    reader.close()
                bad = ["link_parent/leaf", physical_root + "/link_parent/leaf",
                       "actual/link_last", "actual/link_last/", physical_root + "/actual/link_last/",
                       "actual/../actual/leaf", physical_root + "/actual/../actual/leaf"]
                for path in bad:
                    try:
                        reader = DirectoryReader(path)
                    except (OSError, ReadFailure, Stop):
                        continue
                    reader.close()
                    raise AssertionError("принята синтетическая ссылка или компонент ..")
            finally:
                os.fchdir(previous_fd)
    finally:
        os.close(previous_fd)


def selftest():
    _test_directory_components()
    data, sources = _fixture()
    expected = _expected(data)
    scope = _validate_controls(data, expected)
    parser = _load_pinned_parser()
    reader = _MemoryReader(sources)
    calls = []
    def metadata(*args):
        calls.append(1)
        return parser(*args)
    rows = _extract(scope, reader, metadata)
    _require(len(rows) == 65 and sum(row["metadata_status"] == "HEADER_MATCHED" for row in rows) == 60)
    _require(sum(row["unknown_reason"] == "PARTIAL_RECEIPT_NO_FULL_DOCUMENT" for row in rows) == 5 and len(reader.reads) == len(calls) == 60)
    _require(set(reader.reads) == {row["filename"].rsplit("/", 1)[-1] for row, unused, pin in scope if "error" not in pin})
    _require(all(row["publication_time_status"] == "UNKNOWN" and row["mapping_status"] == MAPPING_STATUS for row in rows))
    bad_hashes = dict(data)
    bad_hashes["queue"] += b"\n"
    try:
        _validate_controls(bad_hashes, expected)
    except Stop:
        pass
    else:
        raise AssertionError("не отклонена подмена контрольного хеша")

    attacks = {
        "foreign_issue": _mutate_csv(data, "queue", QUEUE_FIELDS, lambda rows: rows[0].update(security_id="CUSIP.999999999")),
        "unknown_symbol": _mutate_selection(data, lambda row: row.update(symbol_hint="UNKNOWN")),
        "foreign_cik": _mutate_selection(data, lambda row: row.update(cik="9999999999")),
        "path_traversal": _mutate_selection(data, lambda row: row.update(filename="edgar/data/10001/../../outside.txt")),
        "future_date": _mutate_selection(data, lambda row: row.update(filed_date="2022-01-15")),
        "wrong_reason": _mutate_selection(data, lambda row: row.update(selection_reason="exact:lag:2021-01-15")),
    }
    for name, attack in attacks.items():
        try:
            _validate_controls(attack, _expected(attack))
        except (Stop, ValueError):
            continue
        raise AssertionError("принята синтетическая подмена " + name)

    name = next(iter(sources))
    changed_sources = dict(sources)
    value = changed_sources[name]
    changed_sources[name] = bytes([value[0] ^ 1]) + value[1:]
    calls.clear()
    bad_rows = _extract(scope, _MemoryReader(changed_sources), metadata)
    _require(sum(row["unknown_reason"] == "FULL_SIZE_OR_SHA256_MISMATCH" for row in bad_rows) == 1 and len(calls) == 59)

    altered = _mutate_selection(data, lambda row: row.update(filename=row["filename"][:-10] + "999999.txt"))
    altered_scope = _validate_controls(altered, _expected(altered))
    altered_sources = dict(sources)
    new_name = altered_scope[0][0]["filename"].rsplit("/", 1)[-1]
    altered_sources[new_name] = altered_sources.pop(name)
    altered_rows = _extract(altered_scope, _MemoryReader(altered_sources), metadata)
    _require(altered_rows[0]["unknown_reason"] == "HEADER_PARSER_REJECTED")
    print("PASS: каталоги и ссылки, 108 ключей, 29 выпусков, 65 квитанций, 60 полных и 5 частичных, подмены отклонены")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", help="каталог заранее полученных полных файлов")
    parser.add_argument("--selftest", action="store_true")
    args = parser.parse_args()
    if args.selftest:
        if args.source is not None:
            parser.error("--selftest не принимает --source")
        selftest()
        return
    if args.source is None:
        parser.error("нужно явно указать --source")
    raw = {name: path.read_bytes() for name, (path, unused) in CONTROL_FILES.items()}
    expected = {name: digest for name, (unused, digest) in CONTROL_FILES.items()}
    scope = _validate_controls(raw, expected)
    metadata = _load_pinned_parser()
    try:
        source = DirectoryReader(args.source)
    except (OSError, ReadFailure):
        source = None
    try:
        rows = _extract(scope, source, metadata)
    finally:
        if source is not None:
            source.close()
    sys.stdout.write(_write_csv(rows, OUTPUT_FIELDS))


if __name__ == "__main__":
    try:
        main()
    except Exception:
        print("STOP: контроль входов или синтетическая проверка не пройдены", file=sys.stderr)
        sys.exit(2)

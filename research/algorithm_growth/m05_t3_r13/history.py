"""Проверка последовательности P и остальных запусков по сохраненным журналам."""
import csv
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import re


LOGS = ("stage-p.log", "stage-bac.log")
REC = Path("research/algorithm_growth/m05_t2_r12/evidence")
QUEUE = Path("research/hq_reviews/r11/t2_queue.csv")
KEY = r"\d{4}-\d{2}-\d{2}/[0-2]/(?:kelly|markowitz)/(?:base|pair_\d\d)"
CALL = re.compile(rf"ledger_case (\d+) ({KEY})")
RESULT = re.compile(rf"result (\d+) ({KEY}) (PASS) *")
RESUME = re.compile(rf"resume ([12]) ({KEY}) (PASS)")
SAFE_LOG = re.compile(
    r"routes verified \{[0-9:' {},-]+\}|"
    r"Режим [0-2], расчет целей на \d{4}-\d{2}-\d{2}|"
    r"[0-2] conservative/(?:kelly|markowitz)/20 [\{\}:\x27a-z0-9_ .-]+"
)


def events(raw):
    result = []
    for line in raw.decode("utf-8").splitlines():
        for label, pattern in (("call", CALL), ("result", RESULT), ("resume", RESUME)):
            match = pattern.fullmatch(line)
            if match:
                result.append((label, int(match[1]), match[2]))
                break
        else:
            if not (line.startswith("routes verified {") and line.endswith("}")
                    and set(re.findall(r"[a-zA-Z]+", line))
                    <= {"routes", "verified", "LockedDividendTape", "RightsTape"}) and not SAFE_LOG.fullmatch(line):
                raise ValueError("Строка вне формата публичных метаданных T2")
    return result


def file_created(path):
    stamp = path.stat().st_birthtime
    return datetime.fromtimestamp(stamp, timezone.utc).isoformat(timespec="microseconds")


def capture(r12, out):
    out.mkdir()
    for name in LOGS:
        raw = (r12 / name).read_bytes()
        events(raw)
        (out / name).write_bytes(raw)
    p = {
        file.name.split("-")[0]: file / "attempt-001/result.json"
        for file in (r12 / "run").glob("0[12]-*")
    }
    third = next((r12 / "run").glob("03-*")) / "attempt-001/call.json"
    files = {
        "p1_result": p["01"], "p2_result": p["02"], "continuation_log": r12 / LOGS[1],
        "first_b_call": third, "saved_p_review": r12 / "reviewer/independent-p.json",
    }
    stamps = {name: file_created(path) for name, path in files.items()}
    stamps["saved_p_review_sha256"] = sha256(files["saved_p_review"].read_bytes()).hexdigest()
    (out / "file_times.json").write_text(json.dumps(stamps, indent=2, sort_keys=True) + "\n",
                                       encoding="utf-8")


def compute(history, hq, sol):
    manifest = json.loads((sol / REC / "inputs.json").read_bytes())
    with (hq / QUEUE).open(encoding="utf-8", newline="") as file:
        queue = list(csv.DictReader(file))
    expected = [(number, row["key"]) for number, row in enumerate(queue, 1)]
    logs = []
    for name in LOGS:
        raw = (history / name).read_bytes()
        if sha256(raw).hexdigest() != manifest["run_log_sha256"][name]:
            raise ValueError(f"Хеш журнала {name}")
        logs.append(events(raw))
    first = [(event, n, key) for n, key in expected[:2] for event in ("call", "result")]
    rest = [("resume", n, key) for n, key in expected[:2]]
    rest.extend((event, n, key) for n, key in expected[2:] for event in ("call", "result"))
    if len(expected) != 87 or logs != [first, rest]:
        raise ValueError("Порядок P → B → A → C или счетчик вызовов")
    stamps = json.loads((history / "file_times.json").read_bytes())
    sequence = [datetime.fromisoformat(stamps[name]) for name in
                ("p1_result", "p2_result", "continuation_log", "first_b_call", "saved_p_review")]
    if not all(item.utcoffset() is not None for item in sequence) or sequence != sorted(set(sequence)):
        raise ValueError("Временные метки этапов P и B")
    if stamps["saved_p_review_sha256"] != manifest["checksums"]["independent-p.json"]:
        raise ValueError("SHA квитанции P")
    return {"calls": len(expected), "resumed": 2, "p_results_preceded_b": True,
            "approval_time_proven_by_files": False, "local_file_times": stamps}

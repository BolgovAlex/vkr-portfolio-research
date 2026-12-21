"""Загрузка закрепленных входов и сверка сохраненных подач через R20"""

import csv
from dataclasses import dataclass
from hashlib import sha256
from io import StringIO
import json
from pathlib import Path
import subprocess
import sys

from decision import HOLDINGS, ISSUE_KEY, MODELS, Refusal, exact, require


HQ = "research/hq_reviews/r26"
R25 = "research/hq_reviews/r25"
PILOT = f"{R25}/pilot/nominal"
SOL1 = f"{R25}/results/sol_1/output"
SOL2 = f"{R25}/results/sol_2/output/pilot_state.csv"
R20 = "research/hq_reviews/r20/results/sol_1/run.py"
EARLY = ("2019-12-31", "2020-01-31")
STATE_KEY = ("model", "signal")
BALANCES = (*STATE_KEY, "nav_usd", "settled_usd")
TARGETS = (*ISSUE_KEY, "rule_status", "target_shares")
SIGNALS = (*HOLDINGS, "rule", "target", "raw", "sent", "limit_usd")
ORDERS = ("model", "signal", "execution", "security_id", "held_at_signal",
          "signed_order", "signal_mark_usd", "order_limit_usd")
ORDER_KEY = ORDERS[:4]


@dataclass(frozen=True)
class Cut:
    window: dict
    universe: tuple[dict, ...]
    marks: tuple[dict, ...]


def csv_rows(raw, source):
    reader = csv.DictReader(StringIO(raw.decode("utf-8"), newline=""), strict=True)
    header = reader.fieldnames or []
    require(header and len(header) == len(set(header)), (source,), "пустой заголовок или повтор поля")
    rows = list(reader)
    for line, row in enumerate(rows, 2):
        require(None not in row and None not in row.values(), (source, str(line)), "неверная форма строки")
    return rows


class LockedInputs:
    def __init__(self, root, manifest, digest):
        self.root = root.resolve()
        raw = manifest.read_bytes()
        require(sha256(raw).hexdigest() == digest, (manifest.name,), "изменен замороженный манифест")
        self.hashes = json.loads(raw)["sha256"]
        self.verified = set()

    def read(self, name):
        require(name in self.hashes, (name,), "файл вне описи роли")
        try:
            data = (self.root / name).read_bytes()
        except FileNotFoundError:
            raise Refusal("UNKNOWN", (name,), "нет закрепленного входа") from None
        require(sha256(data).hexdigest() == self.hashes[name], (name,), "SHA-256 отличается от закрепленного")
        self.verified.add(name)
        return data

    def table(self, path, *columns):
        return index(csv_rows(self.read(path), path), columns, path)


def index(rows, columns, source):
    result = {}
    for row in rows:
        key = tuple(row.get(col) for col in columns)
        require(all(key) and key not in result, key, f"пустой или повторный ключ в {source}")
        result[key] = row
    return result


def write_table(path, fields, rows):
    with path.open("x", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(file, fieldnames=fields, lineterminator="\n", extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def load_market(inputs):
    windows = inputs.table(f"{R25}/inputs/windows.csv", "signal")
    summary = inputs.table(f"{HQ}/inputs/windows.csv", "signal")
    source = inputs.table(f"{R25}/inputs/universe.csv", "signal", "security_id")
    marks = inputs.table(f"{SOL1}/marks.csv", "signal", "security_id")
    require(len(windows) == 12 and windows.keys() == summary.keys(), ("windows.csv",), "сетки окон расходятся")
    require(len(source) == 490 and source.keys() == marks.keys(), ("marks.csv",), "состав ключей отличается от сетки")
    require({signal for signal, _ in source} == {key[0] for key in windows},
            ("universe.csv",), "сигналы выпусков отличаются от окон")
    cuts = {}
    for key, window in sorted(windows.items()):
        signal = key[0]
        audit = summary[key]
        group = [k for k in source if k[0] == signal]
        require(all(audit[field] == window[field] for field in ("execution", "end", "active"))
                and len(group) == int(window["known"]) == int(audit["pairs"]),
                key, "окно и сводка штаба расходятся")
        rows = tuple(marks[k] for k in group)
        require(sum(row["admission"] != "CONDITIONAL" for row in rows) == int(audit["missing_marks"]),
                key, "число пропусков отметок отличается от сводки")
        cuts[signal] = Cut(window, tuple(source[k] for k in group), rows)
    return cuts


def load_snapshot(inputs):
    states = inputs.table(f"{PILOT}/prefix/state.csv", *STATE_KEY)
    holdings = inputs.table(f"{PILOT}/prefix/holdings.csv", *ISSUE_KEY)
    books = {(model, signal) for model in MODELS for signal in EARLY}
    require(states.keys() == books and {key[:2] for key in holdings} == books and len(holdings) == 106,
            ("prefix",), "опись короткого опыта не подтверждает шесть полных состояний")
    # Вход решения получает количество, а не сохраненную в описи цену
    positions = {key: tuple({name: row[name] for name in HOLDINGS[:-1]} for k, row in holdings.items() if k[:2] == key)
                 for key in books}
    return states, positions


def run_submission(inputs, packet, work):
    model, signal = (packet.state[col] for col in STATE_KEY)
    key = model, signal
    target_file = f"{PILOT}/decisions/{model}_{signal}/targets.csv"
    targets = inputs.table(target_file, *ISSUE_KEY)
    expected = index(packet.holdings, ISSUE_KEY, "holdings.csv")
    require(targets.keys() == expected.keys(), key, "ключи доказанных целей отличаются от входа")
    active = {row["security_id"] for row in packet.marks if row["active"] == "1"}
    for issue_key, target in targets.items():
        if issue_key[2] not in active:
            require(exact(target["target_shares"], issue_key, "target_shares") == 0,
                    issue_key, "доказанная цель не обнуляет остаток к выходу")

    work.mkdir()
    write_table(work / "instruments.csv", HOLDINGS, packet.holdings)
    write_table(work / "balances.csv", BALANCES, (packet.state,))
    write_table(work / "expected_targets.csv", TARGETS, targets.values())
    code = work / "r20.py"
    code.write_bytes(inputs.read(R20))
    result = subprocess.run([sys.executable, "-I", "-B", str(code), str(work), str(work / "out")],
                            capture_output=True, text=True, check=False)
    reason = result.stderr.strip() or "R20 остановился"
    require(result.returncode == 0, key, reason, "UNKNOWN" if reason.startswith("UNKNOWN") else "STOP")
    raw = (work / "out/expected_orders.csv").read_bytes()
    sent = index(csv_rows(raw, "R20 expected_orders.csv"), ISSUE_KEY, "R20")
    require(sent.keys() == expected.keys(), key, "R20 не вернул все ключи")
    rows, orders = [], []
    execution_by_sid = {row["security_id"]: row["next_session"] for row in packet.marks}
    for k, order in sent.items():
        pos, target = expected[k], targets[k]
        row = dict(**pos, rule=target["rule_status"], target=target["target_shares"],
                   raw=order["control_raw_signed"], sent=order["published_control_sent_signed"],
                   limit_usd=order["published_control_limit_usd"])
        rows.append(row)
        if int(row["sent"]):
            orders.append(dict(model=model, signal=signal, execution=execution_by_sid[k[2]], security_id=k[2],
                               held_at_signal=row["held_shares"], signed_order=row["sent"],
                               signal_mark_usd=row["mark_usd"], order_limit_usd=row["limit_usd"]))
    return rows, orders


def compare_numbers(actual, archived, keys, numeric, source):
    result = index(actual, keys, source)
    require(result.keys() == archived.keys(), (source,), "ключи отличаются от сохраненных")
    for key, row in result.items():
        ref = archived[key]
        for field, value in row.items():
            saved = ref[field]
            if field in numeric and value != "" and saved != "":
                equal = exact(value, key, field) == exact(saved, key, field)
            else:
                equal = value == saved
            require(equal, key, f"{source}: {field} отличается от сохраненного")


def compare_archive(inputs, packet, rows, orders):
    model, signal = (packet.state[col] for col in STATE_KEY)
    key = model, signal
    control = inputs.table(SOL2, *STATE_KEY).get(key)
    require(control is not None, key, "нет принятой сверки сохраненного состояния", "UNKNOWN")
    ledger_checks = ("prefix_state_match", "positions_match", "marks_match", "cash_match", "pending_match",
                     "rights_match", "equity_match", "nav_match")
    require(control["status"] == "PASS" and int(control["positions"]) == len(packet.holdings)
            and all(control[field] == "1" for field in ledger_checks),
            key, "принятый контроль состава или состояния не совпал")

    archive_path = f"{PILOT}/{model}"
    ref_rows = inputs.table(f"{archive_path}/signals.csv", *ISSUE_KEY)
    ref_orders = inputs.table(f"{archive_path}/submitted.csv", *ORDER_KEY)
    compare_numbers(rows, {k: v for k, v in ref_rows.items() if k[:2] == key}, ISSUE_KEY,
                    ("held_shares", "mark_usd", "target", "raw", "sent", "limit_usd"), "signals.csv")
    compare_numbers(orders, {k: v for k, v in ref_orders.items() if k[:2] == key},
                    ORDER_KEY, ORDERS[4:], "submitted.csv")
    return True

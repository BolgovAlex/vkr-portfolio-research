"""Искусственная заморозка и подготовка сквозных проверок C4"""

import json
import subprocess
import sys
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution import (
    reproduce,
)
from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.j2 import (
    handoff,
)

CLI = Path(__file__).with_name("continue_c4.py")
CORE = reproduce.REPO
J2 = handoff.__package__
JOURNAL = handoff.JOURNAL
REPLAYED = (*handoff.FILES, JOURNAL)
FROZEN = (*REPLAYED, "attempt.json", "result.json")
FIRST, SECOND, TERMINAL = "2021-06-30", "2021-07-30", "2021-08-31"


def command(*args, env=None):
    return subprocess.run(
        [sys.executable, "-B", *map(str, args)],
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def require_success(process):
    if process.returncode:
        raise AssertionError(f"{process.args}\n{process.stdout}{process.stderr}")


def checksum(path):
    return sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, data):
    path.write_bytes(handoff.payload(data))


def prepare(c3):
    """Получить новый C21 комплект и независимую квитанцию на вымышленной ленте"""
    c3.mkdir()
    frozen = c3 / "frozen"
    proof = c3 / "independent.json"
    require_success(command("-m", f"{J2}.run", "--synthetic", "--out", frozen))
    require_success(
        command("-m", f"{J2}.review", "--synthetic", "--frozen", frozen, "--out", proof)
    )
    binding = read(proof)["binding"]
    if binding["source"] != handoff.SYNTHETIC:
        raise AssertionError("Ожидался искусственный источник C21")
    pin = {
        "format": "p37-c3-external-freeze-pins-v1",
        "launch_commit": binding["code"]["commit"],
        "files_sha256": {name: checksum(frozen / name) for name in FROZEN},
        "bytes_by_file": {name: (frozen / name).stat().st_size for name in FROZEN},
    }
    write(c3 / "frozen-external-pin.json", pin)
    return binding


@dataclass(frozen=True)
class Case:
    root: Path
    c3: Path

    @property
    def plan(self):
        return self.root / "plan.json"

    @property
    def approval(self):
        return self.root / "approval.json"

    @property
    def rehearsal(self):
        return self.root / "stop"

    @property
    def out(self):
        return self.root / "resume"

    def make_plan(self, *opts):
        self.root.mkdir()
        return command(
            CLI,
            "plan",
            "--core",
            CORE,
            "--c3",
            self.c3,
            "--out",
            self.out,
            "--write",
            self.plan,
            "--approval",
            self.approval,
            "--synthetic",
            "--pin-sha256",
            checksum(self.c3 / "frozen-external-pin.json"),
            "--proof-sha256",
            checksum(self.c3 / "independent.json"),
            *opts,
        )

    def stop(self):
        return command(
            CLI,
            "stop",
            "--plan",
            self.plan,
            "--plan-sha256",
            checksum(self.plan),
            "--out",
            self.rehearsal,
        )

    def approve(self):
        from continue_c4 import approval_payload

        checks = self.root / "fixture-review.json"
        write(checks, {"source": "synthetic", "observed": "stop_2021_07_30"})
        write(
            self.approval,
            approval_payload(
                self.plan,
                checksum(self.plan),
                self.rehearsal,
                "fixture-reviewer",
                checksum(checks),
            ),
        )

    def resume(self, *, env=None):
        return command(
            CLI,
            "synthetic",
            "--plan",
            self.plan,
            "--plan-sha256",
            checksum(self.plan),
            "--approval-sha256",
            checksum(self.approval),
            env=env,
        )


def access(out):
    path = out / "access.jsonl"
    if not path.exists():
        return []
    return [
        (entry["event"], entry["day"])
        for entry in map(json.loads, path.read_bytes().splitlines())
        if entry["event"] in {"requested", "issued"}
    ]


def book_through(book, day):
    """Извлечь из пересчитанной книги строки на дату сигнала включительно"""
    decisions = {}
    for key, row in book["decisions"].items():
        if key > day:
            continue
        decision = dict(row)
        execution = decision.get("after_trade")
        if execution and execution["execution_session"] > day:
            del decision["after_trade"]
        decisions[key] = decision
    return {
        "daily": [row for row in book["daily"] if row["date"] <= day],
        "fills": [row for row in book["fills"] if row[0] <= day],
        "decisions": decisions,
        "dated_rights": [row for row in book["dated_rights"] if row["date"] <= day],
        **{
            section: {key: value for key, value in book[section].items() if key <= day}
            for section in ("checkpoints", "cash_transitions")
        },
        "sales": {
            release: [row for row in rows if row["execution_day"] <= day]
            for release, rows in book["sale_proceeds_by_release"].items()
            if any(row["execution_day"] <= day for row in rows)
        },
    }

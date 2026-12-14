"""Проверенное продолжение четырех замороженных пакетов C3."""

import argparse
import importlib
import json
import os
import pickle
import re
import subprocess
import sys
from contextlib import contextmanager, redirect_stdout
from datetime import UTC, datetime
from decimal import localcontext
from functools import partial
from hashlib import file_digest, sha256
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

from threadpoolctl import threadpool_limits

AREA = Path(
    "research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution"
)
STAGE = ".".join(AREA.parts)
MODULE = Path(__file__).resolve()
CODE_ROOT = MODULE.parents[len(AREA.parts) + 2]
CORE_SHA = "3dccc0e80b4bf016c3c5bc487a6864156e1df8bc"
REPORT_SHA = "7a6e1c5ded2d37e1f98d1b4fd7dcd1352c9cca23"
HQ_SHA = "f10073deb87f0de5f1f57927752190a16e1adbab6c03807f19825570922410f1"
NATIVE_C3_PIN = "1d048d9138fa8ab76fa5439994770ac4a3b273a38d5b40b46e591eeab81bc992"
NATIVE_C3_REVIEW = "0f8f227b65d86350ac869fbeff6fca57c9cf83067a0487fde81f8ff648a250c2"
NATIVE_C3_JOURNAL = "e030937c0917296990d9518c9caddd21e4fcd914f0cc5064d508e72111397ec8"
NATIVE_C3 = Path("/Users/asbolgov/Documents/ChatGPT/вкр/output/P37_STORE/C3.zEnPkLb8")
C3_X_EXPECTED = "b89a9dfe4f52c61d4dd71d32d225e3e7ed9e014fd5ab0871fccae77815312778"
P23_LOG_SHA = "c28aa7feb908df7c0cb7cfb05136a661dcd1195e1b404a8b217926025622fb1a"
ARCHIVE = "p19-mode1-base"
SYNTHETIC = "synthetic"
SCHEMA = "p37-c4-plan-v1"
APPROVAL = "p37-c4-external-code-review-v1"
READY = "stopped_before_terminal"
EARLY = ["2021-06-30", "2021-07-30"]
LATE = "2021-08-31"
JOURNAL = "candidates.jsonl"
REPLAY_FILES = (
    "first-decision.json",
    "common-book.json",
    "second-decision.json",
    "second-admission.json",
    "second-inputs.json",
    "second-window.npy",
    JOURNAL,
)
SOURCE_FILES = {*REPLAY_FILES, "attempt.json", "result.json"}
PARAMETERS = {
    "mode": 1,
    "access": "base",
    "initial_cash_usd": "100000.00",
    "fee_bps_per_side": 3,
    "early": EARLY,
    "execution": "2021-08-02",
    "terminal": LATE,
    "design_seeds": [81179, 81180],
    "independent_seeds": [21769, 21869],
    "roles": ["J", "M", "S", "F"],
    "one_terminal": True,
}


class GateError(ValueError):
    """Условие продолжения не выполнено."""


class StopBeforeTerminal(Exception):
    """Проверка дошла до границы выдачи."""


def require(condition, label):
    if not condition:
        raise GateError(label)


def digest(path):
    with Path(path).open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def hex_sha(value):
    return isinstance(value, str) and re.fullmatch(r"[a-f0-9]{64}", value) is not None


def read_checked(path, expected, label):
    require(hex_sha(expected), f"Нет внешнего SHA: {label}")
    raw = Path(path).read_bytes()
    require(sha256(raw).hexdigest() == expected, f"Разошелся внешний SHA: {label}")
    value = json.loads(raw)
    require(isinstance(value, dict), f"Ожидался JSON-объект: {label}")
    return value


def private(path):
    path = Path(path).resolve()
    require(
        not any((parent / ".git").exists() for parent in (path, *path.parents)),
        "Артефакт должен лежать вне Git",
    )
    return path


def write_json(path, value):
    with path.open("x", encoding="utf-8") as stream:
        json.dump(value, stream, sort_keys=True, indent=2, allow_nan=False)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())


def now():
    return datetime.now(UTC).isoformat()


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args], text=True)


def clean(repo, expected=None):
    repo = Path(repo).resolve()
    commit = git(repo, "rev-parse", "HEAD").strip()
    require(expected is None or expected == commit, "Разошелся HEAD")
    require(
        not git(repo, "status", "--porcelain", "--untracked-files=no"),
        "Изменены отслеживаемые файлы",
    )
    return commit


def executable_identity(expected=None):
    commit = clean(CODE_ROOT, expected)
    relative = MODULE.relative_to(CODE_ROOT).as_posix()
    object_id = git(CODE_ROOT, "rev-parse", f"{commit}:{relative}").strip()
    require(
        git(CODE_ROOT, "hash-object", str(MODULE)).strip() == object_id,
        "Модуль C4 расходится с Git",
    )
    dependency = Path(importlib.import_module("threadpoolctl").__file__).resolve()
    return {
        "commit": commit,
        "file": relative,
        "blob": object_id,
        "sha256": digest(MODULE),
        "threadpoolctl": {"path": str(dependency), "sha256": digest(dependency)},
        "python": {"path": sys.executable, "sha256": digest(sys.executable)},
    }


def core_modules(core, expected=None, *, source):
    core = Path(core).resolve()
    clean(core, CORE_SHA)
    overlay = Path(os.environ["OVERLAY"]).resolve()
    pythonpath = [
        overlay,
        Path.cwd().resolve(),
        core / "research/algorithm_growth/annual_joint_caps",
        core,
    ]
    actual = [Path(key).resolve() for key in os.environ["PYTHONPATH"].split(os.pathsep)]
    require(actual == pythonpath, "Разошелся порядок PYTHONPATH")
    modules = {}
    for key, name in (("a2", "run"), ("j2", "j2.run"), ("handoff", "j2.handoff")):
        module = importlib.import_module(f"{STAGE}.{name}")
        require(
            Path(module.__file__).resolve()
            == (core / AREA / name.replace(".", "/")).with_suffix(".py"),
            f"Подменен импорт {name}",
        )
        modules[key] = module
    with redirect_stdout(StringIO()):
        identity = modules["handoff"].checked_identity()
    require(
        identity["commit"] == CORE_SHA
        and len(identity["sha256"]) == 22
        and len(identity["imports"]) == 18,
        "Привязка ядра C21",
    )
    require(
        expected is None or expected == identity, "Разошлись ядро, импорты или среда"
    )
    return SimpleNamespace(
        **modules,
        identity=identity,
        pythonpath=[str(key) for key in pythonpath],
        source=source,
    )


def check_journal(path, rows, size):
    require(path.stat().st_size == size, "Размер исходного перечня")
    with path.open("rb") as stream:
        actual = sum(
            block.count(b"\n") for block in iter(lambda: stream.read(1024 * 1024), b"")
        )
    require(actual == rows + 1, "Число строк исходного перечня")


def source_binding(plan, core):
    paths = plan["paths"]
    original = Path(paths["c3"])
    frozen, proof = original / "frozen", original / "independent.json"
    hashes = plan["source_sha256"]
    pin = read_checked(original / "frozen-external-pin.json", hashes["pin"], "пин C3")
    require(
        set(pin["files_sha256"]) == SOURCE_FILES, "Неполный комплект исходной попытки"
    )
    require(digest(proof) == hashes["proof"], "Разошелся внешний SHA квитанции C3")
    require(pin["files_sha256"][JOURNAL] == hashes["journal"], "Исходный SHA перечня")
    for name, value in pin["files_sha256"].items():
        require(
            hex_sha(value) and digest(frozen / name) == value,
            f"Разошелся исходный файл {name}",
        )
    bound = core.handoff.require_review(
        frozen, proof, core.identity, source=plan["source"]
    )
    require(
        bound["candidate_sha256"] == hashes["journal"],
        "Квитанция относится к другому перечню",
    )
    require(plan["source_attempt"] == bound["attempt_id"], "Чужой ID исходной попытки")
    require(
        plan["source_rows"] == bound["canonical_rows"]
        and plan["source_bytes"] == bound["canonical_bytes"],
        "Журнал иной формы",
    )
    if plan["source"] == ARCHIVE:
        require(
            bound["canonical_rows"] == 788352 and bound["canonical_bytes"] == 122566376,
            "Неполный исходный перечень C3",
        )
        check_journal(frozen / JOURNAL, 788352, 122566376)
    return frozen, proof, bound


def hq_check(plan, log, replay=None):
    if plan["source"] == SYNTHETIC:
        return
    paths = plan["paths"]
    launcher = Path(paths["hq"]) / "check_c3_release.py"
    require(digest(launcher) == HQ_SHA, "Разошелся SHA проверки штаба")
    args = [
        sys.executable,
        "-B",
        str(launcher),
        "--evidence",
        str(Path(paths["report"]) / AREA / "j2/c3/evidence"),
        "--core",
        str(Path(paths["core"]) / AREA),
        "--attempt",
        paths["c3"],
    ]
    if replay is not None:
        args.extend(("--replay", str(replay)))
    with log.open("x", encoding="utf-8") as stream:
        subprocess.run(args, stdout=stream, stderr=subprocess.STDOUT, check=True)


def validate_controls(plan):
    paths = plan["paths"]
    require(plan["parameters"] == PARAMETERS, "Разошлись параметры C4")
    if plan["source"] == SYNTHETIC:
        return
    require(
        plan["source"] == ARCHIVE
        and plan["mutation"] is None
        and plan["fault"] is None,
        "Архив с искусственными заменами",
    )
    require(
        Path(paths["c3"]) == NATIVE_C3.resolve(), "Подменен каталог оригинальной C3"
    )
    require(
        plan["source_sha256"]
        == {
            "pin": NATIVE_C3_PIN,
            "proof": NATIVE_C3_REVIEW,
            "journal": NATIVE_C3_JOURNAL,
        },
        "План относится к другой C3",
    )
    clean(paths["report"], REPORT_SHA)
    preflight = read_checked(
        paths["preflight"], plan["input_sha256"]["preflight"], "префлайт"
    )
    require(
        preflight["core_commit"] == CORE_SHA
        and preflight["inputs"] == 162
        and preflight["p23_sha256"]
        == preflight["log_sha256"]["p23.log"]
        == P23_LOG_SHA,
        "Префлайт P23 или C21",
    )
    require(
        preflight["pipe_passed"]
        and preflight["round10_sha256"]
        == "42168fed5f17d6be8e9ebe7a3e408c478ce13e09d4bd09ad8b53f7d4686ee9ab",
        "Префлайт Pipe или Round10",
    )
    for name in ("p23.log", "p23-pipe.log"):
        require(
            digest(Path(paths["preflight"]).parent / name)
            == preflight["log_sha256"][name],
            f"Изменен журнал {name}",
        )
    exact = read_checked(paths["exact"], plan["input_sha256"]["exact"], "C3-X")
    require(
        exact.get("machine_match") is True and exact.get("input_error") is False,
        "Не подтвержден машинный выбор C3",
    )
    require(
        exact.get("canonical_sha256") == NATIVE_C3_JOURNAL, "C3-X на другом перечне"
    )
    require(
        exact.get("machine_positive_counts") == {"F": 409, "H": 345, "J": 638},
        "C3-X: расходятся машинные счетчики",
    )
    require(
        exact.get("contract_sha256")
        == exact.get("externally_expected_sha256")
        == C3_X_EXPECTED,
        "Контракт C3-X без независимого пина",
    )


def command(plan, path):
    return [
        sys.executable,
        "-B",
        str(MODULE),
        "archive" if plan["source"] == ARCHIVE else "synthetic",
        "--plan",
        str(path),
        "--plan-sha256",
        "$C4_PLAN_SHA256",
        "--approval-sha256",
        "$C4_REVIEW_SHA256",
    ]


def prepare_plan(args):
    source = SYNTHETIC if args.synthetic else ARCHIVE
    c3 = private(args.c3)
    path = private(args.write)
    core = core_modules(args.core, source=source)
    if source == SYNTHETIC:
        require(
            args.pin_sha256 and args.proof_sha256,
            "Для синтетики нужны отдельные внешние SHA",
        )
        require(
            bool(args.mutation) == bool(args.cutoff),
            "Нужны одновременно вид мутации и отсечка",
        )
        pin_sha, proof_sha = args.pin_sha256, args.proof_sha256
    else:
        require(
            all((args.report, args.hq, args.preflight, args.exact)),
            "Архиву нужны отчет, штабные скрипты, префлайт и C3-X",
        )
        require(
            not any((args.pin_sha256, args.proof_sha256, args.mutation, args.fault)),
            "Архив использует только пины R8",
        )
        pin_sha, proof_sha = NATIVE_C3_PIN, NATIVE_C3_REVIEW
    pin = read_checked(c3 / "frozen-external-pin.json", pin_sha, "пин C3")
    proof = read_checked(c3 / "independent.json", proof_sha, "квитанция C3")
    plan = {
        "schema": SCHEMA,
        "source": source,
        "run_id": uuid4().hex,
        "code": executable_identity(args.code_sha),
        "core": core.identity,
        "pythonpath": core.pythonpath,
        "parameters": PARAMETERS,
        "source_sha256": {
            "pin": pin_sha,
            "proof": proof_sha,
            "journal": pin["files_sha256"][JOURNAL],
        },
        "source_attempt": proof["binding"]["attempt_id"],
        "source_rows": proof["binding"]["canonical_rows"],
        "source_bytes": proof["binding"]["canonical_bytes"],
        "paths": {
            "core": str(Path(args.core).resolve()),
            "c3": str(c3),
            "report": str(Path(args.report).resolve()) if args.report else None,
            "hq": str(Path(args.hq).resolve()) if args.hq else None,
            "preflight": str(private(args.preflight)) if args.preflight else None,
            "exact": str(private(args.exact)) if args.exact else None,
            "out": str(private(args.out)),
            "approval": str(private(args.approval)),
            "claim": str(c3.parent / f".p37-c4-terminal-{pin_sha}.json"),
        },
        "mutation": [args.mutation, args.cutoff] if args.mutation else None,
        "fault": args.fault,
        "input_sha256": {
            key: digest(value)
            for key, value in (("preflight", args.preflight), ("exact", args.exact))
            if value
        },
    }
    plan["command"] = command(plan, path)
    validate_controls(plan)
    source_binding(plan, core)
    require(
        not Path(plan["paths"]["out"]).exists(), "Каталог результата уже существует"
    )
    write_json(path, plan)
    print("C4 plan SHA-256", digest(path))


def load_plan(path, expected):
    plan = read_checked(path, expected, "манифест C4")
    require(
        plan["schema"] == SCHEMA and plan["command"] == command(plan, path),
        "Разошелась команда C4",
    )
    require(
        executable_identity(plan["code"]["commit"]) == plan["code"], "Разошелся код C4"
    )
    core = core_modules(plan["paths"]["core"], plan["core"], source=plan["source"])
    require(core.pythonpath == plan["pythonpath"], "Разошлась среда C4")
    validate_controls(plan)
    return plan, core


def replay_result(plan, plan_sha256, rehearsal):
    value = json.loads((rehearsal / "result.json").read_bytes())
    require(
        value["status"] == READY
        and value["requested_tape"] == value["received_tape"] == EARLY,
        "Ревью не подтвердило остановку до выдачи",
    )
    require(
        value["source"] == plan["source"] and value["plan_sha256"] == plan_sha256,
        "Репетиция другой попытки",
    )
    require(
        value["code_commit"] == plan["code"]["commit"]
        and value["core_commit"] == CORE_SHA,
        "Репетиция другого кода",
    )
    for name in REPLAY_FILES:
        require(
            digest(rehearsal / name) == value["replayed_sha256"][name],
            f"Разошелся проверенный повтор: {name}",
        )
    return value


def approval_payload(plan_path, plan_sha256, rehearsal, reviewer, checks_sha256):
    plan = read_checked(plan_path, plan_sha256, "манифест C4")
    rehearsal = private(rehearsal)
    replay_result(plan, plan_sha256, rehearsal)
    require(
        bool(reviewer.strip()) and hex_sha(checks_sha256),
        "Нет подтверждения синтетических проверок",
    )
    manifest = json.loads((rehearsal / "run-manifest.json").read_bytes())
    require(
        manifest["mode"] == "stop" and manifest["plan_sha256"] == plan_sha256,
        "Манифест другого режима",
    )
    return {
        "schema": APPROVAL,
        "decision": "approved",
        "reviewed_at": now(),
        "reviewer": reviewer,
        "plan_sha256": plan_sha256,
        "code_sha": plan["code"]["commit"],
        "core_sha": CORE_SHA,
        "source": plan["source"],
        "parameters": plan["parameters"],
        "command": plan["command"],
        "rehearsal": str(rehearsal),
        "rehearsal_manifest_sha256": digest(rehearsal / "result.json"),
        "rehearsal_run_manifest_sha256": digest(rehearsal / "run-manifest.json"),
        "rehearsal_command": manifest["actual_command"],
        "rehearsal_access_sha256": digest(rehearsal / "access.jsonl"),
        "synthetic_checks_sha256": checks_sha256,
    }


def approved(plan_path, plan_sha256, plan, approval_sha256, bound):
    value = read_checked(
        plan["paths"]["approval"], approval_sha256, "внешняя квитанция ревью кода"
    )
    rehearsal = private(value["rehearsal"])
    expected = approval_payload(
        plan_path,
        plan_sha256,
        rehearsal,
        value["reviewer"],
        value["synthetic_checks_sha256"],
    )
    timestamp = datetime.fromisoformat(value["reviewed_at"])
    require(
        timestamp.tzinfo is not None and timestamp <= datetime.now(UTC),
        "Дата внешнего ревью",
    )
    require(
        timestamp.timestamp() >= (rehearsal / "result.json").stat().st_mtime,
        "Ревью предшествует репетиции",
    )
    expected["reviewed_at"] = value["reviewed_at"]
    require(value == expected, "Ревью относится к другому коду или команде")
    result = replay_result(plan, plan_sha256, rehearsal)
    require(
        result["replayed_sha256"]
        == {**bound["files_sha256"], JOURNAL: bound["candidate_sha256"]},
        "Репетиция другого комплекта",
    )
    return value


@contextmanager
def execution_context(core, prepare, boundaries, journal):
    with (
        localcontext() as money,
        threadpool_limits(limits=1),
        core.j2.archive_dependencies()
        if core.source == ARCHIVE
        else core.j2.synthetic_dependencies(),
        core.j2.second_selector(journal),
        core.a2.archive_feed(prepare, boundaries=boundaries) as source,
        patch.object(core.a2, "handoff", core.handoff),
    ):
        money.prec = 40
        yield source


def source_factory(core, plan):
    if plan["source"] == ARCHIVE:
        return core.a2.prepare_archive
    from research.algorithm_growth.conditional_execution.holding_allocation_adaptive_replay.joint_lot_execution.test_joint import (
        artificial_archive,
    )

    if plan["mutation"] is None:
        return artificial_archive
    mutation, which = plan["mutation"]
    return partial(
        artificial_archive,
        mutation,
        core.a2.FIRST if which == "first" else core.a2.SECOND,
    )


class Access:
    def __init__(self, path):
        self.path = path
        self.requested = []
        self.received = []

    def record(self, action, day, **extra):
        if action == "requested":
            self.requested.append(str(day))
        if action == "issued":
            self.received.append(str(day))
        value = {"event": action, "day": str(day), "at_utc": now(), **extra}
        with self.path.open("a", encoding="utf-8") as stream:
            stream.write(json.dumps(value, sort_keys=True, allow_nan=False) + "\n")
            stream.flush()
            os.fsync(stream.fileno())


def save_terminal(path, view):
    with path.open("xb") as stream:
        pickle.dump(view, stream, pickle.HIGHEST_PROTOCOL)
        stream.flush()
        os.fsync(stream.fileno())
    return digest(path)


def execute(plan_path, plan_sha256, *, mode, output=None, approval_sha256=None):
    plan_path = private(plan_path)
    source_plan = read_checked(plan_path, plan_sha256, "манифест C4")
    allow_late = mode != "stop"
    out = private(source_plan["paths"]["out"] if allow_late else output)
    require(
        not out.is_relative_to(Path(source_plan["paths"]["c3"])),
        "Результат внутри исходной C3",
    )
    out.mkdir(mode=0o700)
    access = Access(out / "access.jsonl")
    journal_path = out / JOURNAL
    terminal_sha = None
    replayed = None
    try:
        plan, core = load_plan(plan_path, plan_sha256)
        require(
            not allow_late
            or plan["source"] == (ARCHIVE if mode == "archive" else SYNTHETIC),
            "Режим относится к другому источнику",
        )
        frozen, proof, bound = source_binding(plan, core)
        if allow_late:
            require(
                not Path(plan["paths"]["claim"]).exists(),
                "Однократная выдача уже зарезервирована",
            )
            approved(plan_path, plan_sha256, plan, approval_sha256, bound)
        hq_check(plan, out / "hq-before-keeper.log")
        write_json(
            out / "run-manifest.json",
            {
                "id": plan["run_id"] if allow_late else uuid4().hex,
                "plan_sha256": plan_sha256,
                "code": plan["code"],
                "core": plan["core"],
                "mode": mode,
                "source": plan["source"],
                "source_attempt": plan["source_attempt"],
                "source_sha256": plan["source_sha256"],
                "approval_sha256": approval_sha256,
                "parameters": PARAMETERS,
                "command": plan["command"],
                "actual_command": [sys.executable, *sys.orig_argv[1:]],
                "cwd": str(Path.cwd()),
            },
        )
        two_days = (core.a2.FIRST, core.a2.SECOND)
        boundaries = (*two_days, core.a2.TERMINAL) if allow_late else two_days
        prepare = source_factory(core, plan)
        with (
            journal_path.open("xb") as journal,
            execution_context(core, prepare, boundaries, journal) as source,
        ):

            def read(day):
                nonlocal terminal_sha, replayed
                position = len(access.requested)
                if day == core.a2.TERMINAL:
                    require(
                        position == 2 and access.received == EARLY,
                        "Повторный или преждевременный запрос терминала",
                    )
                    journal.flush()
                    os.fsync(journal.fileno())
                    if allow_late and plan["fault"] == "swap-journal":
                        require(
                            plan["source"] == SYNTHETIC,
                            "Искусственная подмена в архивном режиме",
                        )
                        with journal_path.open("ab") as stream:
                            stream.write(b"\n")
                    current, _ = load_plan(plan_path, plan_sha256)
                    require(current == plan, "Изменен манифест перед выдачей")
                    _, _, actual = source_binding(plan, core)
                    require(actual == bound, "Изменилась исходная квитанция")
                    if allow_late:
                        approved(plan_path, plan_sha256, plan, approval_sha256, actual)
                    core.handoff.verify_replayed_files(out, actual)
                    hq_check(plan, out / "hq-before-terminal.log", replay=out)
                    replayed = {name: digest(out / name) for name in REPLAY_FILES}
                    require(
                        replayed
                        == {
                            **actual["files_sha256"],
                            JOURNAL: actual["candidate_sha256"],
                        },
                        "Разошлись байты повторного построения",
                    )
                    if not allow_late:
                        raise StopBeforeTerminal
                    require(
                        digest(proof) == plan["source_sha256"]["proof"],
                        "Изменена внешняя квитанция перед выдачей",
                    )
                    require(
                        digest(plan["paths"]["approval"]) == approval_sha256,
                        "Изменено ревью перед выдачей",
                    )
                    require(
                        digest(plan_path) == plan_sha256,
                        "Изменен манифест перед выдачей",
                    )
                    claim = Path(plan["paths"]["claim"])
                    write_json(
                        claim,
                        {
                            "run_id": plan["run_id"],
                            "plan_sha256": plan_sha256,
                            "at_utc": now(),
                            "day": LATE,
                        },
                    )
                else:
                    require(
                        position < 2 and day == two_days[position],
                        "Недоступная граница раннего среза",
                    )
                access.record("requested", day)
                view = source(day)
                access.record("issued", day)
                if day == core.a2.TERMINAL:
                    if plan["fault"] == "terminal-save":
                        raise OSError("Искусственная ошибка сохранения терминала")
                    terminal_sha = save_terminal(out / "terminal.pkl", view)
                    access.record("saved", day, sha256=terminal_sha)
                if plan["source"] == ARCHIVE:
                    core.j2.check_prefix(view, day)
                    if day == core.a2.TERMINAL:
                        late_days = sorted(
                            key for key in view.tape[3] if key > core.a2.SECOND
                        )
                        require(
                            len(late_days) == 22
                            and late_days[0] == core.a2.SECOND_EXEC
                            and late_days[-1] == core.a2.TERMINAL,
                            "Не совпали 22 августовские сессии",
                        )
                return view

            try:
                result = core.a2.run_stages(
                    read, out, core.identity, reviewed=(frozen, proof)
                )
            except StopBeforeTerminal:
                result = {"status": READY}
        result.update(
            source=plan["source"],
            plan_sha256=plan_sha256,
            code_commit=plan["code"]["commit"],
            core_commit=CORE_SHA,
            requested_tape=access.requested,
            received_tape=access.received,
            replayed_sha256=replayed,
            terminal_sha256=terminal_sha,
        )
        core.a2.write_receipt(out, "result", result)
        return result
    except (
        ArithmeticError,
        AssertionError,
        KeyError,
        MemoryError,
        OSError,
        RuntimeError,
        TypeError,
        ValueError,
        pickle.PicklingError,
        subprocess.SubprocessError,
    ) as error:
        write_json(
            out / "error.json",
            {
                "type": type(error).__name__,
                "detail": str(error),
                "requested_tape": access.requested,
                "received_tape": access.received,
                "terminal_sha256": terminal_sha,
                "confirmed_through": EARLY[-1] if replayed is not None else None,
            },
        )
        raise


def parser():
    cli = argparse.ArgumentParser(description=__doc__)
    modes = cli.add_subparsers(dest="mode", required=True)
    spec = modes.add_parser("plan")
    for key in ("core", "c3", "out", "write", "approval"):
        spec.add_argument("--" + key, type=Path, required=True)
    for key in ("report", "hq", "preflight", "exact"):
        spec.add_argument("--" + key, type=Path)
    spec.add_argument("--code-sha")
    spec.add_argument("--synthetic", action="store_true")
    spec.add_argument("--pin-sha256")
    spec.add_argument("--proof-sha256")
    spec.add_argument("--mutation", choices=("prices", "statuses", "events"))
    spec.add_argument("--cutoff", choices=("first", "second"))
    spec.add_argument("--fault", choices=("swap-journal", "terminal-save"))
    for mode in ("stop", "archive", "synthetic"):
        cmd = modes.add_parser(mode)
        cmd.add_argument("--plan", type=Path, required=True)
        cmd.add_argument("--plan-sha256", required=True)
        if mode == "stop":
            cmd.add_argument("--out", type=Path, required=True)
        else:
            cmd.add_argument("--approval-sha256", required=True)
    validate = modes.add_parser("self-test")
    validate.add_argument("--out", type=Path, required=True)
    return cli


def main():
    args = parser().parse_args()
    os.umask(0o077)
    if args.mode == "plan":
        return prepare_plan(args)
    if args.mode == "self-test":
        root = private(args.out)
        root.mkdir(mode=0o700)
        env = os.environ | {"C4_TEST_ROOT": str(root)}
        subprocess.run(
            [sys.executable, "-B", str(MODULE.with_name("test_continue_c4.py")), "-v"],
            env=env,
            check=True,
        )
        return
    result = execute(
        args.plan,
        args.plan_sha256,
        mode=args.mode,
        output=getattr(args, "out", None),
        approval_sha256=getattr(args, "approval_sha256", None),
    )
    print(result["status"], json.dumps(result["requested_tape"]))
    if result["status"] not in (READY, "complete"):
        raise SystemExit(2)


if __name__ == "__main__":
    main()

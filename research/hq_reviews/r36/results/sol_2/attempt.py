"""Подготовить одну возможную попытку и сверить границу допуска R36"""

from contextlib import chdir
import csv
import json
from pathlib import Path
import platform
import re

from research.hq_reviews.r26.results.astra.intake import encode
from research.hq_reviews.r34.results.sol_2.inputs import ROOT, digest


HERE = Path(__file__).resolve().parent
HQ = Path("research/hq_reviews")
R36 = HQ / "r36"
PLAN = R36 / "inputs/attempt.json"
COMMANDS = HQ / "r34/results/astra/output/commands.json"
ENVIRONMENT = HQ / "r25/environment.json"
PRIOR = HQ / "r35/results/sol_2/output/result.json"
SCOPE = "PREPARATION_ONLY"
AUTH = "NOT_GRANTED"
SIGNAL = "2020-02-28"
ORDER = (("7", "H"), ("8", "B"), ("9", "M"))
COUNTS = {"H": 12, "B": 12, "M": 15}
MAXIMUM = dict(calls=3, kelly=8, markowitz=4, retries=0)
JOB_HASHES = {"packet_lock_sha256", "snapshot_sha256", "command_sha256", "workspace_sha256"}
JOB_KEYS = {"slot", "model", "signal"} | JOB_HASHES
PLAN_KEYS = {"attempt_id", "authorization", "available_searches", "jobs", "proposed_maximum",
             "records", "scope", "submission"}


class Refusal(ValueError):
    def __init__(self, reason, status="STOP"):
        super().__init__(reason)
        self.status = status


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def validate_jobs(jobs, signal):
    require(isinstance(jobs, list) and len(jobs) == len(ORDER), "job_count")
    for job, (slot, model) in zip(jobs, ORDER, strict=True):
        require(isinstance(job, dict) and set(job) == JOB_KEYS, "job_fields")
        require((job["slot"], job["model"], job["signal"]) == (slot, model, signal), "job_order_or_key")
        require(all(isinstance(job[key], str) and re.fullmatch(r"[a-f0-9]{64}", job[key])
                    for key in JOB_HASHES), "job_hash_format")


def workspace_files(directory):
    require(directory.is_dir() and not directory.is_symlink(), "workspace_missing")
    files = {}
    for path in sorted(directory.rglob("*")):
        require(not path.is_symlink(), "workspace_symlink")
        if path.is_file():
            raw = path.read_bytes()
            files[path.relative_to(directory).as_posix()] = (len(raw), digest(raw))
        else:
            require(path.is_dir(), "workspace_entry_not_regular")
    return files


def workspace_hash(files):
    return digest(encode({name: pin for name, (_, pin) in files.items()}))


def pins():
    return json.loads((HERE / "input_pins.json").read_bytes())


def verify_inputs(root):
    for name, pin in pins()["files"].items():
        path = root / name
        if not path.is_file():
            raise Refusal(f"input_missing: {name}", "UNKNOWN")
        require(not path.is_symlink() and digest(path.read_bytes()) == pin, f"input_hash: {name}")


def read_plan(root):
    value = json.loads((root / PLAN).read_bytes())
    require(isinstance(value, dict) and value.keys() == PLAN_KEYS, "attempt_fields")
    require((value["attempt_id"], value["scope"], value["authorization"], value["submission"])
            == ("US_20200228_DECISION_ONLY_01", SCOPE, AUTH, "STOP"), "attempt_scope_or_authorization")
    require(value["records"] == [] and type(value["available_searches"]) is int and value["available_searches"] == 0,
            "attempt_journal_or_budget")
    require(value["proposed_maximum"] == MAXIMUM, "attempt_proposed_maximum")
    validate_jobs(value["jobs"], SIGNAL)
    return value


def _csv(root, path):
    with (root / path).open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file, strict=True))


def _prepared_files(rows, job):
    files = {}
    for row in rows:
        if row["slot"] != job["slot"]:
            continue
        name = row["path"]
        require(row["model"] == job["model"] and name not in files, "workspace_manifest_key")
        files[name] = (int(row["size"]), row["sha256"])
    require(len(files) == COUNTS[job["model"]] and workspace_hash(files) == job["workspace_sha256"],
            "workspace_manifest_hash")
    return files


def check_command(job, command, files, raw_environment):
    require(digest(encode(command)) == job["command_sha256"], "command_hash")
    require((command["packet_lock_sha256"], command["authorization"], command["runtime_status"])
            == (job["packet_lock_sha256"], AUTH, "UNKNOWN") and command["executed"] is False,
            "command_input_binding")
    hashed = {**command["files_sha256"], **{f"input/{name}": pin for name, pin in command["input_sha256"].items()}}
    require(set(command["input_sha256"]) == {"forecast.json", "holdings.csv", "marks.csv", "state.csv"}
            and hashed == {name: pin for name, (_, pin) in files.items()}, "command_file_binding")
    threads = ("BLIS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS",
               "VECLIB_MAXIMUM_THREADS")
    required = dict(runtime=json.loads(raw_environment), threads=dict.fromkeys(threads, "1"))
    require(command["environment"] == required and command["environment_sha256"] == digest(raw_environment),
            "environment_contract")


def _stage_bytes(root, job, directory, prepare, coordinator):
    """Собрать байты входа и кода без запуска файлов из рабочей папки"""
    slot, handoff, bound = prepare(job["model"])
    require(tuple(slot[key] for key in ("slot", "model", "signal"))
            == tuple(job[key] for key in ("slot", "model", "signal"))
            and slot["authorization"] == AUTH and digest(bound.packet.lock) == job["packet_lock_sha256"]
            and handoff.previous["snapshot_sha256"] == job["snapshot_sha256"], "bound_snapshot_or_lock")
    require(not directory.exists() and not directory.is_symlink(), "workspace_already_exists")
    if job["model"] == "M":
        adapter = coordinator.adapter
        sources = adapter.Sources(root)
        adapter.stage(sources, adapter.bound(sources, bound), directory, for_search=True)
    else:
        kelly = coordinator.kelly
        sources, accepted = kelly._accept(root, bound)
        directory.mkdir()
        kelly.legacy._stage(sources, accepted, directory, False)


def _check_boundaries(root):
    prior = json.loads((root / PRIOR).read_bytes())
    require((prior["real_fe"], prior["real_last_close"], prior["third_decision"], prior["submission"],
             prior["authorization"], prior["real_accounts_advanced"])
            == ("STOP", SIGNAL, "UNKNOWN", "STOP", AUTH, 0), "prior_boundary")
    rows = _csv(root, R36 / "inputs/february.csv")
    wanted = [(model, case, step, status) for _, model in ORDER
              for case, step, status in (("MISSING", "EVIDENCE", "UNKNOWN"), ("JANUARY", "BINDING", "STOP"))]
    require([(r["model"], r["input_case"], r["step"], r["evidence"]) for r in rows] == wanted
            and all((r["signal"], r["consumer"], r["submission"], r["authorization"])
                    == (SIGNAL, r["evidence"], "STOP", AUTH) for r in rows), "february_gate")
    return prior, len(rows)


def _check(root, work):
    verify_inputs(root)
    plan = read_plan(root)
    prior, february_cases = _check_boundaries(root)

    from research.hq_reviews.r34.boundary import prepare
    from research.hq_reviews.r34.results.astra.preflight import coordinator
    from research.hq_reviews.r35.results.astra import source

    commands = json.loads(source.read(root, COMMANDS))
    rows = _csv(root, R36 / "inputs/workspaces.csv")
    require(len(rows) == sum(COUNTS.values()) and set(commands) == {slot for slot, _ in ORDER},
            "workspace_or_command_count")
    raw_environment = (root / ENVIRONMENT).read_bytes()
    environment = json.loads(raw_environment)
    expected = {job["slot"]: _prepared_files(rows, job) for job in plan["jobs"]}
    for job in plan["jobs"]:
        check_command(job, commands[job["slot"]], expected[job["slot"]], raw_environment)

    require(not work.is_symlink(), "work_symlink")
    work.mkdir(parents=True, exist_ok=True)
    prepared = []
    with chdir(root):
        for job in plan["jobs"]:
            directory = work / job["model"]
            _stage_bytes(root, job, directory, prepare, coordinator)
            files = workspace_files(directory)
            require(files == expected[job["slot"]] and workspace_hash(files) == job["workspace_sha256"],
                    "staged_workspace_hash")
            prepared.append(dict(job, files=len(files), binding="PASS", environment_sha256=digest(raw_environment),
                                 environment_requirements="PASS", runtime_status="UNKNOWN", scope=SCOPE,
                                 status=AUTH, authorization=AUTH, proof_status="UNKNOWN", submission="STOP", calls=0))

    # Показания процесса проверки сами по себе не подтверждают среду будущего вызова
    observed = dict(implementation=platform.python_implementation(), python=platform.python_version(),
                    os=platform.mac_ver()[0], arch=platform.machine())
    return dict(status=AUTH, reason="separate_hq_authorization_required", scope=SCOPE, authorization=AUTH,
                submission="STOP", proof_status="UNKNOWN", real_calls=0, plan=plan, prepared=prepared,
                environment_requirements="PASS", runtime_status="UNKNOWN",
                runtime_reason="solver_environment_unattested", runtime_observed=observed,
                runtime_observed_matches={key: value == environment[key] for key, value in observed.items()},
                february_cases=february_cases, fe_status=prior["real_fe"], fe_payment=prior["real_payment"],
                fe_cash_available=prior["real_cash_available"], last_close=prior["real_last_close"])


def check(root, work):
    """Вернуть сверку подготовки без права вызова. Работа ведется в текущей копии кода"""
    root = Path(root).resolve()
    work = Path(work).absolute()
    try:
        require(root == ROOT, "root_outside_loaded_checkout")
        return _check(root, work)
    except Refusal as error:
        status, reason = error.status, str(error)
    except FileNotFoundError:
        status, reason = "UNKNOWN", "required_input_missing"
    except (ValueError, KeyError, TypeError, OSError, ArithmeticError, csv.Error):
        status, reason = "STOP", "preparation_refused"
    return dict(status=status, reason=reason, scope=SCOPE, authorization=AUTH, submission="STOP",
                proof_status="UNKNOWN", runtime_status="UNKNOWN", real_calls=0)

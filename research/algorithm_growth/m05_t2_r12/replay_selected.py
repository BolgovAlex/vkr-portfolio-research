"""Повтор одной разрешенной книги М05 на каждый ключ очереди R12."""

import argparse
import fcntl
import importlib.metadata
import importlib.util
import json
import os
import platform
import subprocess
import sys
import traceback
from dataclasses import dataclass
from datetime import date
from fractions import Fraction
from hashlib import sha256
from pathlib import Path
from unittest.mock import patch

from research.algorithm_growth.m05_t1_r10.replay_selected import (
    AREA, NAV_PARTS, assert_file, digest_file, require, trace_bytes, verify_sources,
)


CODE = Path(__file__).resolve().parent
REPO = CODE.parents[2]
BASE_REVISION = "f434111fe22c259a61ba0f2f3e01042a452af96c"
SOL_REVISION = "f62921fa04165ba132eb959e0d14078082d054b9"
HQ_REVISION = "d15aa13789de712b615b144ec151d8fc67401ec6"
R12_REVISION = "bbfc72b8c42bb729b551f2a402bab7d10bea7a42"
ENGINE_REVISION = "a9fb83d17089554d701ec3c3ab2f560dc4c4a904"
LAYERS_REVISION = "0c7c2c52aa9abc3d62fdd56d566e9d5654e2126d"
QUEUE = Path("research/hq_reviews/r11/t2_queue.csv")
QUEUE_SHA = "8c65aa808663171e0185d4a519df7e498a2e0a2daad75961c27bba0b7c93eec2"
ROUTE = Path("research/hq_reviews/r12/t2_route.py")
ROUTE_SHA = "59a7d35ca4a6092bf4977e1f13f49056113ecc0f8375c293b2c7908e0063a014"
T1 = Path("research/algorithm_growth/m05_t1_r10")
T1_ENV_SHA = "ee686767d3db21fec8de292228fa55c1311a44ff2db3bac8290a638a71c34a32"
ORIGINS = ("2017-03-31", "2018-04-30", "2020-12-31")
RIGHTS = ("LockedDividendTape", "LockedDividendTape", "RightsTape")
PROFILE = "conservative"
CAP = 20
LOSS_LIMIT = 10000
STRESS = Fraction(26, 125)
REPORT_FIELDS = (
    "protocol_sha256", "mode", "market", "scheduled_exec", "initial_trade_keys",
    "common_issue_count", "common_issue_ids_sha256", "source_sha256",
)


def load_json(path):
    return json.loads(path.read_bytes())


def save(path, data):
    """Записать квитанцию только целиком, не заменяя прошлую попытку."""
    require(not path.exists(), f"Квитанция уже существует {path}")
    tmp = path.with_suffix(path.suffix + ".partial")
    with tmp.open("x", encoding="utf-8") as file:
        json.dump(data, file, indent=2, sort_keys=True, ensure_ascii=False, allow_nan=False)
        file.write("\n")
        file.flush()
        os.fsync(file.fileno())
    tmp.rename(path)


@dataclass(frozen=True)
class Target:
    ordinal: int
    group: str
    key: str
    trace_sha: str
    report: dict
    book: dict

    @property
    def selected(self):
        origin, mode, method, mask = self.key.split("/")
        return {
            "calendar_origin": origin, "mode": int(mode), "profile": PROFILE,
            "method": method, "ceiling_percent": CAP, "mask": mask,
        }

    @property
    def dirname(self):
        return f"{self.ordinal:02d}-{self.key.replace('/', '-')}"

    @property
    def binding(self):
        return {
            "ordinal": self.ordinal, "group": self.group, "key": self.key,
            "expected_trace_sha256": self.trace_sha,
            "protocol_sha256": self.report["protocol_sha256"], "selected": self.selected,
        }


def load_targets(base, hq, sol):
    assert_file(hq / ROUTE, ROUTE_SHA)
    assert_file(hq / QUEUE, QUEUE_SHA)
    spec = importlib.util.spec_from_file_location("hq_t2_route", hq / ROUTE)
    route = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(route)
    index, queue, records, receipt = route.load_data(base, hq, sol)
    route.audit(index, queue, records, receipt)
    return [
        Target(i, row["batch"], row["key"], row["trace_sha256"], *index[row["key"]])
        for i, row in enumerate(queue, 1)
    ]


def git_bytes(revision, file):
    return subprocess.check_output(
        ["git", "-C", str(REPO), "show", f"{revision}:{file.relative_to(REPO)}"]
    )


def adapter_files(commit):
    files = (CODE / "replay_selected.py", CODE / "ledger_witness.py")
    check = subprocess.check_output(["git", "-C", str(REPO), "rev-parse", commit], text=True)
    require(check.strip() == commit and len(commit) == 40, "Нужен полный SHA адаптера")
    for path in files:
        require(git_bytes(commit, path) == path.read_bytes(), f"Правка после фиксации {path}")
    pinned_t1 = REPO / T1 / "replay_selected.py"
    assert_file(pinned_t1, "d59e9ef96ae1eff4b819be8f9ae5a51212639d41938962ac620265923707d3f4")
    return {path.name: digest_file(path) for path in files}


def config_dispatch(base, origin):
    require(origin in ORIGINS, f"Календарь вне очереди {origin}")
    if origin == ORIGINS[2]:
        return {}
    return {"transfer_path": base / AREA / "transfer/protocol.json", "origin_override": origin}


def restrict(study_spec, base, target, requested_path, requested_origin):
    selection = target.selected
    origin = selection["calendar_origin"]
    route = config_dispatch(base, origin)
    require(
        (requested_path, requested_origin) == (route.get("transfer_path"), route.get("origin_override")),
        "Передан другой календарь",
    )
    plan, digest = study_spec(requested_path, requested_origin)
    method, mask, mode = selection["method"], selection["mask"], selection["mode"]
    require(
        digest == target.report["protocol_sha256"]
        and plan["origin"] == origin and plan["terminal"] == target.book["last_mark"],
        "Передан другой протокол",
    )
    require(
        method in plan["methods"] and mask in plan["access"] and mask in target.report["masks"]
        and CAP in plan["ceiling_percent"] and PROFILE in plan["profiles"]
        and mode in plan["regimes"] and mode == target.report["mode"],
        "Выбор за пределами исходного плана",
    )
    return {
        **plan, "profiles": {PROFILE: plan["profiles"][PROFILE]}, "methods": [method],
        "ceiling_percent": [CAP], "regimes": [mode], "access": {mask: plan["access"][mask]},
    }, digest


def startup(args, core, wide, targets, files, full):
    t1_env = args.sol / T1 / "evidence/inputs.json"
    assert_file(t1_env, T1_ENV_SHA)
    pins = load_json(t1_env)
    runtime = pins["runtime"]
    require(not sys.flags.optimize, "Python должен запускаться с проверками assert")
    require(Path.cwd().resolve() == args.engine, "Команда запускается из ENGINE")
    require(platform.python_version() == runtime["python"], "Версия Python расходится с T1")
    require(platform.platform() == runtime["system"], "Платформа расходится с T1")
    assert_file(Path(sys.executable), runtime["python_binary_sha256"])
    packages = {name: importlib.metadata.version(name) for name in runtime["packages"]}
    require(packages == runtime["packages"], f"Версии пакетов расходятся с T1 {packages}")
    import numpy as np
    import scipy

    for package, field in ((np, "numpy_blas"), (scipy, "scipy_blas")):
        blas = package.show_config(mode="dicts")["Build Dependencies"]["blas"]["name"]
        require(blas.casefold() == runtime[field].casefold(), f"Библиотека BLAS {blas}")
    require(
        Path(core.study_spec.__code__.co_filename).resolve() == args.base / AREA / "assess.py",
        "Физический импорт assess.py",
    )
    imports = verify_sources(args.base, args.engine, args.early, args.overlay, core, wide)
    for path, digest in pins["engine_input_sha256"].items():
        assert_file(args.engine / path, digest)
    for path, digest in pins["locked_inputs_sha256"].items():
        assert_file(args.base / AREA / path, digest)
    panel = "data/release_v1/prices/daily_panel.parquet"
    panel_sha = pins["nominal_layer_sha256"]["daily_panel_parquet"]
    assert_file(args.engine / panel, panel_sha)
    route_types = {}
    for origin, rights_type in zip(ORIGINS, RIGHTS, strict=True):
        target = next(item for item in targets if item.selected["calendar_origin"] == origin)
        route = config_dispatch(args.base, origin)
        plan, digest = restrict(core.study_spec, args.base, target, route.get("transfer_path"), route.get("origin_override"))
        row = {
            "protocol_sha256": digest, "route": sorted(route), "rights_type": rights_type,
            "terminal": plan["terminal"], "decisions": plan.get("scheduled_decisions", 12),
        }
        if full:
            settings, _, rule, gate = core.STRESS.annual.execution_settings(
                core.paired.load_json(core.STRESS.PROTOCOL)
            )
            supported, windows, rights, module = core.native_inputs(
                date.fromisoformat(origin), date.fromisoformat(plan["terminal"]), rule,
            )
            require(type(rights).__name__ == rights_type, f"{origin}: тип прав {type(rights)}")
            native, _ = core.GATE.through(
                supported, {**settings, "first_session": origin}, date.fromisoformat(plan["terminal"])
            )
            require(
                len(native[3]) == 253 and len(native[2]) == len(windows) == row["decisions"]
                and len(native[7]) == target.report["initial_trade_keys"]
                and gate["selection_seed"] == pins["selection_seed"]
                and gate["evaluation_seed"] == pins["evaluation_seed"],
                f"{origin}: календарь, торговые ключи или зерна",
            )
            row["source_sha256"] = digest_file(module.__file__)
            require(row["source_sha256"] == target.report["source_sha256"]["nominal_year"], origin)
        route_types[origin] = row
    return {
        "adapter_commit": args.adapter_commit, "adapter_files_sha256": files,
        "base_revision": BASE_REVISION, "sol_revision": SOL_REVISION, "hq_revision": HQ_REVISION,
        "r12_revision": R12_REVISION, "engine_revision": ENGINE_REVISION, "rounds_revision": LAYERS_REVISION,
        "queue_sha256": QUEUE_SHA, "route_checker_sha256": ROUTE_SHA, "route_types": route_types,
        "runtime": {**runtime, "python_executable": sys.executable,
                    "pyarrow": importlib.metadata.version("pyarrow")}, "imports": imports,
        "engine_input_sha256": {**pins["engine_input_sha256"], panel: panel_sha},
        "archived_input_sha256": pins["locked_inputs_sha256"],
    }


def terminal_metrics(trace, book):
    daily = trace["daily_common"]
    require(len(daily) == book["marks"] == 253 and not trace["stop"], "Неполная книга")
    require(len(trace["decisions"]) == book["signals"], "Число решений")
    last = daily[-1]
    journal = trace["accounting_full_own_trace"]
    nav = Fraction(last["nav_usd"])
    parts = {field: Fraction(last[field]) for field in NAV_PARTS}
    equity, rights = parts["marked_positions_usd"], parts["dividend_receivables_usd"]
    fee = Fraction(journal["fees_usd"])
    turnover = Fraction(journal["traded_notional_usd"])
    require(
        last["date"] == book["last_mark"] and sum(parts.values()) == nav == Fraction(book["nav_usd"])
        and equity == Fraction(book["retained_equity_usd"])
        and fee == Fraction(book["fees_usd"]) == Fraction(3, 10000) * turnover
        and rights == Fraction(journal["ending_receivables_usd"])
        and parts["unsettled_sales_usd"] == Fraction(journal["ending_unsettled_sales_usd"]),
        "Компоненты NAV, оборот или комиссия расходятся с архивом",
    )
    loss = 100000 - nav + STRESS * equity + rights
    return {
        "terminal": last["date"], "marks": len(daily), "transitions": len(daily) - 1,
        "decisions": len(trace["decisions"]), "nav_usd": last["nav_usd"],
        **{field: last[field] for field in NAV_PARTS},
        "orders": sum(len(orders) for _, orders in trace["orders_common"]),
        "fills": len(trace["fills_common"]), "fees_usd": str(fee), "turnover_usd": str(turnover),
        "paid_claims": journal["released_dividend_claims"],
        "paid_dividends_usd": journal["gross_distributions_usd"],
        "open_claims": last["receivable_count"], "loss_after_writeoff_usd": str(loss),
    }


def bind_mask(core, target, native, baseline, inputs):
    """Сверить точное множество запрещенных ключей до входа в ledger_case."""
    mask = target.selected["mask"]
    dates = [date.fromisoformat(day) for day in target.report["masks"][mask]["dates"]]
    if dates:
        all_dates = {
            date.fromisoformat(day)
            for meta in target.report["masks"].values() for day in meta["dates"]
        }
        common = set.intersection(*({issue for day, issue in native[7] if day == t} for t in all_dates))
    else:
        common = set()
    denied = {(day, issue) for day in dates for issue in common}
    require(len(denied) == target.report["masks"][mask]["keys"], f"Размер маски {mask}")
    if dates:
        require(core.digest(sorted(common)) == target.report["common_issue_ids_sha256"], "Состав маски")
    require(
        inputs[7] == baseline[7] - denied
        and all(left is right for i, (left, right) in enumerate(zip(inputs, baseline, strict=True)) if i != 7),
        f"Фактическая лента другой маски {mask}",
    )
    return core.digest(sorted((str(day), issue) for day, issue in denied))


def run_target(core, base, target, attempt, state):
    from ledger_witness import build_witness

    select = target.selected
    origin = select["calendar_origin"]
    method, mask = select["method"], select["mask"]
    native_inputs, market_inputs = core.native_inputs, core.price_model.replace_market
    ledger, pack, study_spec = core.GATE.ledger_case, core.paired.pack, core.study_spec
    rights_source, tapes, captured = [], [], []

    def restricted_plan(path=None, calendar=None):
        return restrict(study_spec, base, target, path, calendar)

    def remember_rights(first, last, rule):
        require((str(first), str(last)) == (origin, target.book["last_mark"]), "Границы ленты")
        prepared = native_inputs(first, last, rule)
        require(
            not rights_source and type(prepared[2]).__name__ == RIGHTS[ORIGINS.index(origin)]
            and digest_file(prepared[3].__file__) == target.report["source_sha256"]["nominal_year"],
            "Неверная версия прав",
        )
        rights_source.append(prepared[2])
        return prepared

    def remember_mask(native, *args, **kwargs):
        result = market_inputs(native, *args, **kwargs)
        require(not tapes, "Повторная подготовка рынка")
        tapes.extend((native, result[0][core.price_model.ACCESS[0]]))
        return result

    def calculate(book_method, inputs, *args):
        require(
            state["engine_calls"] == 0 and book_method == method and len(tapes) == 2,
            "Попытка повторного вызова или другой метод",
        )
        days = tuple(map(str, inputs[3]))
        require(len(days) == 253 and (days[0], days[-1]) == (origin, target.book["last_mark"]), "Границы книги")
        mask_sha = bind_mask(core, target, *tapes, inputs)
        save(attempt / "call.json", {**target.binding, "mask_sha256": mask_sha,
                                   "adapter_commit": state["adapter_commit"]})
        state.update(engine_calls=1, step="ledger_case", mask_sha256=mask_sha)
        print("ledger_case", target.ordinal, target.key, flush=True)
        account = ledger(book_method, inputs, *args)
        captured.extend((inputs, account))
        return account

    def take_pack(account, chronology, initial):
        require(len(captured) == 2 and captured[1] is account, "Пакет другой книги")
        state["step"] = "trace_sha256"
        packed = pack(account, chronology, initial)
        trace = packed["trace"]
        body = trace_bytes(trace)
        with (attempt / "trace.json").open("xb") as record:
            record.write(body)
        actual = sha256(body).hexdigest()
        state["trace_sha256"] = actual
        require(actual == core.digest(trace) == target.trace_sha,
                f"Ожидался SHA {target.trace_sha}, получен {actual}")
        state["step"] = "terminal_metrics"
        state["metrics"] = terminal_metrics(trace, target.book)
        state["step"] = "witness"
        witness = build_witness(captured[0], rights_source[0], trace)
        require(core.digest(trace) == actual, "Выгрузка изменила упаковку")
        witness.update(target.binding, trace_sha256=actual, adapter_commit=state["adapter_commit"])
        save(attempt / "witness.json", witness)
        state["witness_sha256"] = digest_file(attempt / "witness.json")
        return packed

    report_path = attempt / "native-report.json"
    with (
        patch.object(core, "study_spec", restricted_plan),
        patch.object(core, "native_inputs", remember_rights),
        patch.object(core.price_model, "replace_market", remember_mask),
        patch.object(core.GATE, "ledger_case", calculate),
        patch.object(core.paired, "pack", take_pack),
    ):
        core.run(select["mode"], report_path, **config_dispatch(base, origin))
    state["step"] = "native_report"
    report = load_json(report_path)
    for field in REPORT_FIELDS:
        require(report[field] == target.report[field], f"Архивная метаинформация {field}")
    require(
        state["engine_calls"] == 1 and len(captured) == 2 and report["prefix_checks"] == 0
        and report["masks"] == {mask: target.report["masks"][mask]}
        and report["results"] == {f"{PROFILE}/{method}/{CAP}": {mask: target.book}},
        "Итог или выбор расходятся с архивом",
    )
    require(load_json(attempt / "witness.json")["scheduled_exec"] == report["scheduled_exec"], "Даты решений")
    state["native_report_sha256"] = digest_file(report_path)
    loss = Fraction(state["metrics"]["loss_after_writeoff_usd"])
    state.update(status="PASS" if loss <= LOSS_LIMIT else "FAIL", step="complete")


def validate_attempt(attempt, target, adapter):
    record = load_json(attempt / "result.json")
    require(
        all(record[k] == value for k, value in target.binding.items())
        and record["adapter_commit"] == adapter,
        f"Подмена ключа или адаптера {attempt}",
    )
    if record["status"] in {"PASS", "FAIL"}:
        for file in ("trace", "witness", "native_report"):
            assert_file(attempt / (file.replace("_", "-") + ".json"), record[f"{file}_sha256"])
        call = load_json(attempt / "call.json")
        witness = load_json(attempt / "witness.json")
        metrics = terminal_metrics(load_json(attempt / "trace.json"), target.book)
        passes = Fraction(metrics["loss_after_writeoff_usd"]) <= LOSS_LIMIT
        require(
            record["engine_calls"] == 1 and record["trace_sha256"] == target.trace_sha
            and all(call[k] == witness[k] == value for k, value in target.binding.items())
            and record["mask_sha256"] == call["mask_sha256"]
            and witness["trace_sha256"] == record["trace_sha256"]
            and call["adapter_commit"] == witness["adapter_commit"] == adapter
            and record["metrics"] == metrics and passes == (record["status"] == "PASS"),
            f"Неполная привязка выписки {attempt}",
        )
    else:
        require(record["status"] == "UNKNOWN", f"Неизвестный статус {attempt}")
    return record


def prepare_attempt(root, target, adapter, retry):
    key_dir = root / target.dirname
    key_dir.mkdir(exist_ok=True)
    attempts = sorted(key_dir.glob("attempt-[0-9][0-9][0-9]"))
    if attempts:
        attempt = attempts[-1]
        if (attempt / "result.json").exists():
            record = validate_attempt(attempt, target, adapter)
            if record["status"] in {"PASS", "FAIL"} or not retry:
                return attempt, record
    next_number = int(attempts[-1].name[-3:]) + 1 if attempts else 1
    result = key_dir / f"attempt-{next_number:03d}"
    result.mkdir()
    return result, None


def run(args, core, targets):
    for target in targets[:args.through]:
        attempt, record = prepare_attempt(args.out, target, args.adapter_commit, args.retry == target.ordinal)
        if record:
            print("resume", target.ordinal, target.key, record["status"], flush=True)
            continue
        state = {
            **target.binding, "adapter_commit": args.adapter_commit,
            "command": [sys.executable, "-B", *sys.argv],
            "engine_calls": 0, "step": "route", "status": "UNKNOWN",
        }
        try:
            run_target(core, args.base, target, attempt, state)
        except Exception as error:
            state.update(status="UNKNOWN", error_type=type(error).__name__, reason=str(error))
            (attempt / "error.log").write_text(traceback.format_exc(), encoding="utf-8")
        save(attempt / "result.json", state)
        print("result", target.ordinal, target.key, state["status"], state.get("reason", ""), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "hq", "sol", "engine", "early", "overlay", "out"):
        parser.add_argument("--" + name, type=lambda s: Path(s).resolve(), required=True)
    parser.add_argument("--adapter-commit", required=True)
    parser.add_argument("--preflight", action="store_true")
    parser.add_argument("--through", type=int, default=2)
    parser.add_argument("--retry", type=int, default=None)
    args = parser.parse_args()
    require(1 <= args.through <= 87, "Граница очереди")
    require(args.retry is None or 1 <= args.retry <= args.through, "Номер повтора")
    os.umask(0o077)
    require(
        not any((path / ".git").exists() for path in (args.out, *args.out.parents)),
        "Результат должен лежать вне Git",
    )
    args.out.mkdir(exist_ok=True)
    with (args.out / "lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        targets = load_targets(args.base, args.hq, args.sol)
        files = adapter_files(args.adapter_commit)
        import replay as core
        from research.algorithm_growth.round10.m05 import replay as wide

        inputs_path = args.out / "inputs.json"
        inputs = startup(args, core, wide, targets, files, full=args.preflight or not inputs_path.exists())
        if inputs_path.exists():
            saved = load_json(inputs_path)
            for row in saved["route_types"].values():
                if not args.preflight:
                    row.pop("source_sha256")
            require(inputs == saved, "Среда отличается от зафиксированной")
        else:
            save(inputs_path, inputs)
        print("routes verified", {k: v["rights_type"] for k, v in inputs["route_types"].items()}, flush=True)
        if not args.preflight:
            run(args, core, targets)


if __name__ == "__main__":
    main()

"""Повтор отрицательных CLI C2.1 только на заново созданной синтетике."""

import argparse
import hashlib
import json
import os
import runpy
import subprocess
import sys
from pathlib import Path
from shutil import copytree

STAGE = (
    "research.algorithm_growth.conditional_execution."
    "holding_allocation_adaptive_replay.joint_lot_execution"
)
EARLY = ["2021-06-30", "2021-07-30"]
LATE = "2021-08-31"
JOURNAL = "candidates.jsonl"
FILES = (
    "first-decision.json",
    "common-book.json",
    "second-decision.json",
    "second-admission.json",
    "second-inputs.json",
    "second-window.npy",
)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def read(path):
    return json.loads(path.read_bytes())


def write(path, value):
    path.write_text(
        json.dumps(value, sort_keys=True, indent=2, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def guarded_main(log, module, options):
    """Блокировать вход в настоящий источник и записать попытку до выполнения."""
    source = Path(*STAGE.split(".")) / "run.py"
    mutate = os.environ.get("C21_FIXTURE_MUTATE")
    trigger = os.environ.get("C21_FIXTURE_TRIGGER")

    def profile(frame, event, result):
        nonlocal mutate
        fn = frame.f_code
        if (
            mutate is not None
            and event == "return"
            and result is not None
            and fn.co_name in {"reproduce_decision", "calculate"}
        ):
            file = Path(fn.co_filename)
            step = f"{file.parent.name}.{file.stem}.{fn.co_name}"
            if trigger == step:
                with Path(mutate).open("ab") as stream:
                    stream.write(b"\n")
                with log.open("a", encoding="utf-8") as stream:
                    stream.write("changed:before_output\n")
                mutate = None
        if event != "call":
            return
        if not fn.co_filename.endswith(str(source)):
            return
        if fn.co_name in {"prepare_archive", "archive_feed", "serve_archive", "read"}:
            boundary = frame.f_locals.get("boundary")
            with log.open("a", encoding="utf-8") as stream:
                stream.write(f"{fn.co_name} {boundary or ''}\n")
        if fn.co_name == "archive_feed":
            prepare = frame.f_locals.get("prepare")
            prepare = getattr(prepare, "func", prepare)
            if getattr(prepare, "__name__", "") != "synthetic_archive" or getattr(
                prepare, "__module__", ""
            ) not in {"__main__", STAGE + ".j2.run"}:
                raise RuntimeError(
                    "Независимый тест запрещает настоящий архив до запуска Pipe"
                )
        if fn.co_name == "prepare_archive":
            raise RuntimeError("Независимый тест запрещает настоящий архив")

    log.touch(exist_ok=False)
    sys.argv = [module, *options]
    sys.setprofile(profile)
    try:
        runpy.run_module(module, run_name="__main__", alter_sys=True)
    finally:
        sys.setprofile(None)


def command(
    scratch, label, step, *args, expected, shadow=None, mutation=None, watch=True
):
    module = f"{STAGE}.{step}"
    trace = scratch / f"{label}.source"
    env = os.environ.copy()
    if shadow is not None:
        env["PYTHONPATH"] = str(shadow) + os.pathsep + env["PYTHONPATH"]
    if mutation is not None:
        target, trigger = mutation
        env["C21_FIXTURE_MUTATE"] = str(target)
        env["C21_FIXTURE_TRIGGER"] = trigger
    if watch:
        invoke = (str(Path(__file__).absolute()), "guarded", str(trace), module)
    else:
        invoke = ("-m", module)
    result = subprocess.run(
        (sys.executable, "-B", *invoke, *map(str, args)),
        check=False,
        capture_output=True,
        env=env,
        timeout=120,
    )
    (scratch / f"{label}.log").write_bytes(result.stdout + result.stderr)
    ok = result.returncode == 0
    if ok != expected:
        raise AssertionError((label, result.returncode, result.stderr.decode()[-1500:]))
    seen = trace.read_text().splitlines() if watch else []
    blocked_actual = [
        line for line in seen if "prepare_archive" in line or LATE in line
    ]
    if blocked_actual:
        raise AssertionError((label, blocked_actual))
    return seen, result.stderr.decode().strip().splitlines()[-1:] or [""]


def check_git(repo, commit):
    for args, expected in (
        (("rev-parse", "HEAD"), commit),
        (("status", "--porcelain", "--untracked-files=no"), ""),
    ):
        result = subprocess.check_output(
            ("git", "-C", str(repo), *args), text=True
        ).strip()
        if result != expected:
            raise AssertionError((args, result))


def check_bundle(frozen, proof):
    attempt, result, external = (
        read(frozen / "attempt.json"),
        read(frozen / "result.json"),
        read(proof),
    )
    bound = result["handoff"]
    assert result["status"] == "awaiting_independent_review"
    assert result["requested_tape"] == EARLY
    assert attempt["source"] == "synthetic"
    assert bound["attempt_id"] == attempt["id"]
    assert set(bound["files_sha256"]) == set(FILES)
    assert all(sha(frozen / file) == bound["files_sha256"][file] for file in FILES)
    assert sha(frozen / JOURNAL) == bound["candidate_sha256"]
    assert sha(frozen / "attempt.json") == bound["attempt_sha256"]
    assert external["binding"] == {
        **bound,
        "result_sha256": sha(frozen / "result.json"),
    }
    rows = (frozen / JOURNAL).read_bytes().splitlines()
    assert len(rows) - 1 == bound["canonical_rows"]
    assert json.loads(rows[0])[0] == bound["canonical_version"]
    return attempt, bound, external


def verify(scratch, repo, commit):
    os.umask(0o077)
    scratch.mkdir(mode=0o700)
    check_git(repo, commit)
    frozen, proof = scratch / "frozen", scratch / "valid-review.json"
    command(scratch, "freeze", "j2.run", "--synthetic", "--out", frozen, expected=True)
    command(
        scratch,
        "review-ok",
        "j2.review",
        "--synthetic",
        "--frozen",
        frozen,
        "--out",
        proof,
        expected=True,
    )
    attempt, bound, external = check_bundle(frozen, proof)
    assert bound["code"]["commit"] == commit

    def reject(
        label,
        step,
        mode,
        root,
        receipt=proof,
        attempt_id=attempt["id"],
        shadow=None,
        mutation=None,
    ):
        target = scratch / (label + (".json" if step == "j2.review" else "-out"))
        switches = []
        if step == "h2.run":
            switches = ["--j2-review", receipt, "--attempt-id", attempt_id]
        trace, reason = command(
            scratch,
            label,
            step,
            mode,
            "--frozen",
            root,
            "--out",
            target,
            *switches,
            expected=False,
            shadow=shadow,
            mutation=mutation,
        )
        expect_trace = [] if mutation is None else ["changed:before_output"]
        assert trace == expect_trace, (label, trace)
        if step == "j2.review":
            assert not target.exists(), (label, reason)
        elif (target / "result.json").exists():
            assert read(target / "result.json")["status"] in {
                "blocked",
                "blocked_h_admission",
            }, (label, reason)
        return reason[0].replace(str(scratch), "$SCRATCH")

    h2 = scratch / "h2-ok"
    trace, _ = command(
        scratch,
        "h2-ok",
        "h2.run",
        "--synthetic",
        "--frozen",
        frozen,
        "--out",
        h2,
        "--j2-review",
        proof,
        "--attempt-id",
        attempt["id"],
        expected=True,
    )
    assert trace == []
    assert read(h2 / "result.json")["canonical_sha256"] == bound["candidate_sha256"]
    denied = {}
    raw = (frozen / JOURNAL).read_bytes()
    for mutation in ("missing", "truncated", "replaced"):
        changed = scratch / mutation
        copytree(frozen, changed)
        file = changed / JOURNAL
        if mutation == "missing":
            file.unlink()
        elif mutation == "truncated":
            file.write_bytes(raw[: len(raw) // 2])
        else:
            file.write_bytes(
                raw.replace(b"nearest_control", b"variance_rejected") + b"\n"
            )
        for step in ("j2.review", "h2.run"):
            label = f"{mutation}-{step}"
            denied[label] = reject(label, step, "--synthetic", changed)
            assert any(
                word in denied[label] for word in ("переч", "candidates", "журнал")
            ), (
                label,
                denied[label],
            )

    # Смена режима должна остановиться на происхождении целого комплекта
    for step in ("j2.review", "h2.run"):
        label = "archive-rejects-synthetic-" + step
        denied[label] = reject(label, step, "--archive", frozen)

    # После пересчета отпечатка attempt источник остается неподходящим режиму
    changed = scratch / "altered-source"
    copytree(frozen, changed)
    write(changed / "attempt.json", {**attempt, "source": "other-artificial-source"})
    result = read(changed / "result.json")
    result["handoff"]["attempt_sha256"] = sha(changed / "attempt.json")
    write(changed / "result.json", result)
    altered_proof = scratch / "rebound-source.json"
    write(
        altered_proof,
        {
            **external,
            "binding": {
                **result["handoff"],
                "result_sha256": sha(changed / "result.json"),
            },
        },
    )
    for step in ("j2.review", "h2.run"):
        label = "changed-source-" + step
        denied[label] = reject(label, step, "--synthetic", changed, altered_proof)

    for step, trigger in (
        ("j2.review", "joint_lot_execution.review.reproduce_decision"),
        ("h2.run", "h2.run.calculate"),
    ):
        label = "changed-before-output-" + step
        changed = scratch / f"race-{step}"
        copytree(frozen, changed)
        denied[label] = reject(
            label,
            step,
            "--synthetic",
            changed,
            mutation=(changed / JOURNAL, trigger),
        )
        assert any(
            word in denied[label] for word in ("переч", "candidates", "журнал")
        ), denied[label]

    old_proof = scratch / "old-review.json"
    write(old_proof, {**external, "kind": "p37-a2-independent-recalculation"})
    denied["old-review-h2"] = reject(
        "old-review-h2", "h2.run", "--synthetic", frozen, old_proof
    )
    denied["foreign-id-h2"] = reject(
        "foreign-id-h2",
        "h2.run",
        "--synthetic",
        frozen,
        attempt_id="0" * 32,
    )
    foreign = scratch / "wrong-bound-attempt.json"
    write(
        foreign,
        {**external, "binding": {**external["binding"], "attempt_id": "f" * 32}},
    )
    denied["foreign-receipt-h2"] = reject(
        "foreign-receipt-h2",
        "h2.run",
        "--synthetic",
        frozen,
        foreign,
    )
    shadow = scratch / "shadow"
    relative = Path(*STAGE.split(".")) / "j2" / "selection.py"
    fake = shadow / relative
    fake.parent.mkdir(parents=True)
    fake.write_bytes((repo / relative).read_bytes() + b"\n")
    for step in ("j2.review", "h2.run"):
        label = "module-" + step
        denied[label] = reject(label, step, "--synthetic", frozen, shadow=shadow)
        assert any(word in denied[label] for word in ("импорт", "модул")), denied[label]

    # У архивной первой фазы нет режима продолжения
    trace, reason = command(
        scratch,
        "archive-with-resume",
        "j2.run",
        "--archive-freeze",
        "--out",
        scratch / "illegal-archive",
        "--resume",
        frozen,
        "--review-receipt",
        proof,
        expected=False,
    )
    assert trace == []
    denied["archive-with-resume"] = reason[0]
    return {
        "commit": commit,
        "freeze": EARLY,
        "canonical": {
            "rows": bound["canonical_rows"],
            "sha256": bound["candidate_sha256"],
            "version": bound["canonical_version"],
            "bytes": len(raw),
        },
        "negative_probes": len(denied),
        "source_calls_in_rejected_probes": 0,
        "denied": dict(sorted(denied.items())),
    }


def main():
    if len(sys.argv) > 1 and sys.argv[1] == "guarded":
        guarded_main(Path(sys.argv[2]), sys.argv[3], sys.argv[4:])
        return
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--commit", required=True)
    args = parser.parse_args()
    print(
        json.dumps(
            verify(args.out, args.repo, args.commit), ensure_ascii=False, sort_keys=True
        )
    )


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Нужен запуск без -O")
    main()

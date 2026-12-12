"""Независимо проверить внешнюю привязку J2 и выдачу синтетической ленты."""

import json
import os
import re
import subprocess
import sys
from argparse import ArgumentParser
from hashlib import file_digest, sha256
from pathlib import Path
from shutil import copytree

STAGE = (
    "research.algorithm_growth.conditional_execution."
    "holding_allocation_adaptive_replay.joint_lot_execution"
)
EARLY = ["2021-06-30", "2021-07-30"]
LATE = "2021-08-31"
FILES = (
    "first-decision.json",
    "common-book.json",
    "second-decision.json",
    "second-admission.json",
    "second-inputs.json",
    "second-window.npy",
)


def hash_file(path):
    with path.open("rb") as stream:
        return file_digest(stream, "sha256").hexdigest()


def read(path, expected=None):
    body = path.read_bytes()
    if expected is not None:
        assert sha256(body).hexdigest() == expected, path.name
    return json.loads(body)


def payload(value):
    return (
        json.dumps(value, ensure_ascii=True, sort_keys=True, indent=2, allow_nan=False)
        + "\n"
    ).encode()


def command(label, scratch, module, *options, succeeds=True, environ=None):
    process = subprocess.run(
        (sys.executable, "-B", "-m", STAGE + "." + module, *map(str, options)),
        capture_output=True,
        check=False,
        env=environ,
    )
    (scratch / f"{label}.stdout").write_bytes(process.stdout)
    (scratch / f"{label}.stderr").write_bytes(process.stderr)
    assert (process.returncode == 0) == succeeds, (
        label,
        process.returncode,
        process.stderr[-1000:],
    )
    if succeeds:
        last_word = process.stdout.decode().split()[-1]
        assert re.fullmatch(r"[a-f0-9]{64}", last_word), label
        return last_word
    return None


def freeze_tests(scratch):
    frozen = scratch / "freeze"
    proof = scratch / "outside-review.json"
    freeze_sha = command("freeze", scratch, "j2.run", "--synthetic", "--out", frozen)
    result = read(frozen / "result.json", freeze_sha)
    assert result["status"] == "awaiting_independent_review"
    assert result["requested_tape"] == EARLY
    bound = result["handoff"]
    assert set(bound["files_sha256"]) == set(FILES)
    assert all(
        hash_file(frozen / name) == bound["files_sha256"][name] for name in FILES
    )
    assert hash_file(frozen / "attempt.json") == bound["attempt_sha256"]
    assert hash_file(frozen / "candidates.jsonl") == bound["candidate_sha256"]
    review_sha = command(
        "review",
        scratch,
        "j2.review",
        "--synthetic",
        "--frozen",
        frozen,
        "--out",
        proof,
    )
    external = read(proof, review_sha)
    assert external["binding"] == {**bound, "result_sha256": freeze_sha}

    def resume(label, source, review, success=False, environ=None):
        target = scratch / f"resume-{label}"
        digest = command(
            label,
            scratch,
            "j2.run",
            "--synthetic",
            "--out",
            target,
            "--resume",
            source,
            "--review-receipt",
            review,
            succeeds=success,
            environ=environ,
        )
        return read(
            target / ("result.json" if success else "error.json"), digest
        ), target

    # Тот же JSON со старой меткой и прежней попыткой отвергается до выдачи
    legacy = scratch / "legacy.json"
    legacy.write_bytes(
        payload({**external, "kind": "p37-a2-independent-recalculation"})
    )
    stale = scratch / "foreign-attempt.json"
    stale.write_bytes(
        payload(
            {**external, "binding": {**external["binding"], "attempt_id": "0" * 32}}
        )
    )
    denied = {}
    for label, bad_proof in (
        ("legacy", legacy),
        ("foreign", stale),
        ("missing", scratch / "absent.json"),
    ):
        failure, _ = resume(label, frozen, bad_proof)
        assert failure["requested_tape"] == [], label
        denied[label] = []
    for name in (*FILES, "attempt.json", "result.json", "candidates.jsonl"):
        changed = scratch / f"tampered-{name}"
        copytree(frozen, changed)
        with (changed / name).open("ab") as stream:
            stream.write(b"\n")
        failure, _ = resume("changed-" + name, changed, proof)
        assert failure["requested_tape"] == [], name
        denied[name] = []
    shadow = scratch / "shadow"
    source_name = Path(*STAGE.split(".")) / "j2" / "selection.py"
    copied_source = shadow / source_name
    copied_source.parent.mkdir(parents=True)
    original_source = Path(os.environ["REPO"]) / source_name
    copied_source.write_bytes(original_source.read_bytes() + b"\n")
    changed_imports = {
        **os.environ,
        "PYTHONPATH": f"{shadow}:{os.environ['PYTHONPATH']}",
    }
    failure, _ = resume("shadow-new-module", frozen, proof, environ=changed_imports)
    assert failure["requested_tape"] == []
    assert "импорт" in failure["detail"], failure
    denied["shadow-new-module"] = []

    # Перепривязанные внутренние хеши не могут подменить внешнюю квитанцию
    changed = scratch / "repinned"
    copytree(frozen, changed)
    updated_first = {
        **read(
            frozen / "first-decision.json", bound["files_sha256"]["first-decision.json"]
        ),
        "synthetic_change": 1,
    }
    (changed / "first-decision.json").write_bytes(payload(updated_first))
    changed_sha = hash_file(changed / "first-decision.json")
    update = {
        **bound,
        "files_sha256": {**bound["files_sha256"], "first-decision.json": changed_sha},
    }
    (changed / "result.json").write_bytes(
        payload(
            {
                **result,
                "handoff": update,
                "first_decision_sha256": changed_sha,
                "first": updated_first,
            }
        )
    )
    failure, _ = resume("internal-renewed", changed, proof)
    assert failure["requested_tape"] == []
    denied["internal-renewed"] = []

    # Даже новый внешний отпечаток не подменяет сверку шести файлов до поздней выдачи
    fake_proof = scratch / "renewed-both.json"
    fake_proof.write_bytes(
        payload(
            {
                **external,
                "binding": {
                    **update,
                    "result_sha256": hash_file(changed / "result.json"),
                },
            }
        )
    )
    failure, _ = resume("both-renewed", changed, fake_proof)
    assert failure["requested_tape"] == EARLY
    denied["both-renewed"] = EARLY

    carried, actual = resume("positive", frozen, proof, success=True)
    assert carried["status"] == "complete"
    assert carried["requested_tape"] == [*EARLY, LATE]
    assert all(
        hash_file(actual / name) == bound["files_sha256"][name] for name in FILES
    )

    h_dir = scratch / "h2"
    h_options = (
        "--synthetic",
        "--j2-review",
        proof,
        "--attempt-id",
        bound["attempt_id"],
    )
    h_digest = command(
        "h2", scratch, "h2.run", *h_options, "--frozen", frozen, "--out", h_dir
    )
    h = read(h_dir / "result.json", h_digest)
    assert h["source"] == external["binding"]
    assert h["canonical_sha256"] == bound["candidate_sha256"]
    assert h["status"] == "complete" and h["parity"]["status"] == "matched"
    assert h["H_admission"]["status"] == "admitted"
    assert hash_file(h_dir / "h2-masks.jsonl.gz") == h["masks"]["gzip_sha256"]
    incomplete = scratch / "h2-blocked"
    command(
        "h2-blocked",
        scratch,
        "h2.run",
        *h_options,
        "--frozen",
        scratch / "tampered-second-window.npy",
        "--out",
        incomplete,
        succeeds=False,
    )
    assert not incomplete.exists()
    return {
        "code": bound["code"]["commit"],
        "freeze": result["requested_tape"],
        "resume": carried["requested_tape"],
        "files_repeated": len(FILES),
        "denied": denied,
        "review_sha256": review_sha,
        "H2": {
            "parity": h["parity"]["status"],
            "admission": h["H_admission"]["source"],
            "masks_sha256": h["masks"]["sha256"],
        },
    }


if __name__ == "__main__":
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    options = parser.parse_args()
    options.out.mkdir(mode=0o700)
    print(json.dumps(freeze_tests(options.out), sort_keys=True))

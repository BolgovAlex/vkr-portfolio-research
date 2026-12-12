"""R6. Изолированная проверка наличия исходного перечня на C2.

Проверяются только binding, sealed, require_review и проверка повтора.
Работа с временными фиктивными метаданными, без команды запуска и хранителя.
Рабочие файлы C2 не изменяются. Внешние зависимости выбора не загружаются.
"""

from argparse import ArgumentParser
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import types
from importlib.util import module_from_spec, spec_from_file_location

ROOT = Path(
    "research/algorithm_growth/conditional_execution/holding_allocation_adaptive_replay/joint_lot_execution"
)
HASHES = {
    "handoff.py": "e7e7b5606f5bb739fea5067de812402581a84c7f08e8d9a299e8c7f1f6aaa1f7",
    "j2/handoff.py": "75a32d48deabb950a5131a06c5677e2cd63b8fc0ecaba84293b0d54e7aba17e2",
}


def checksum(p):
    return sha256(p.read_bytes()).hexdigest()


def dummy(name, **fields):
    module = types.ModuleType(name)
    module.__dict__.update(fields)
    sys.modules[name] = module
    return module


def modules(root):
    for name, value in HASHES.items():
        if checksum(root / name) != value:
            raise ValueError(f"Используйте исходный C2, отличается {name}")
    dummy("isolated_c2", __path__=[])
    dummy("isolated_c2.j2", __path__=[])

    def never():
        raise AssertionError("Искусственная проверка не обращается к архиву")

    dummy(
        "isolated_c2.reproduce",
        HERE=root,
        REPO=root,
        checksum=checksum,
        check_inputs=never,
    )
    dummy("isolated_c2.selection", ROLES=("J", "M", "S", "F"))
    dummy("isolated_c2.j2.selection", CANONICAL_VERSION="j2-candidates-v1")
    for path in HASHES:
        key = "isolated_c2." + path[:-3].replace("/", ".")
        spec = spec_from_file_location(key, root / path)
        mod = module_from_spec(spec)
        sys.modules[key] = mod
        spec.loader.exec_module(mod)
    return mod


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, default=Path.cwd())
    args = parser.parse_args()
    j = modules(args.repo / ROOT)
    with TemporaryDirectory() as tmp:
        f = Path(tmp)
        ident = {"commit": "test-only"}
        j.start_attempt(f, ident, "freeze")
        for name in ("first-decision", "common-book", "second-inputs"):
            j.write_receipt(f, name, {})
        (f / "second-window.npy").write_bytes(b"synthetic-only")
        journal = f / j.JOURNAL
        journal.write_bytes(
            b'["j2-candidates-v1",["q"]]\n[100,"1",[1],true,[1],"nearest_control"]\n'
        )
        digest = j.digest([])
        ids = dict.fromkeys(("J", "M", "S", "F"), digest)
        selection = dict(
            complete=True,
            status="selected",
            canonical_rows=1,
            enumerated_vectors=1,
            canonical_sha256=checksum(journal),
            canonical_version="j2-candidates-v1",
        )
        _, dec = j.write_receipt(
            f,
            "second-decision",
            dict(
                orders=dict.fromkeys(ids, []),
                order_sha256_by_role=ids,
                selection=selection,
            ),
        )
        j.write_receipt(
            f,
            "second-admission",
            dict(decision_sha256=dec, rejected={}, admitted={digest: {"orders": []}}),
        )
        j.write_receipt(
            f, "result", dict(status=j.AWAITING_REVIEW, handoff=j.binding(f, ident))
        )
        ref = j.sealed(f, ident)
        proof, _ = j.write_receipt(f, "external", j.review_receipt(ref))
        assert j.require_review(f, proof, ident) == ref
        journal.rename(f / "excluded.jsonl")
        assert j.sealed(f, ident) == ref
        assert j.require_review(f, proof, ident) == ref
        try:
            j.verify_replayed_files(f, ref)
        except FileNotFoundError as ex:
            if Path(ex.filename) != journal:
                raise
            print(
                "C2 synthetic metadata: original missing -> sealed, review accepted. Replay missing -> rejected."
            )
        else:
            raise AssertionError("Проверка повтора не заметила отсутствия перечня")


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("Нужен запуск без -O")
    main()

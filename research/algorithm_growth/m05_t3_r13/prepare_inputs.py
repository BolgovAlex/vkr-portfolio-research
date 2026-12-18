"""Собрать публичные входы М05-T3 из закрепленных ревизий."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha1, sha256
import json
import os
from pathlib import Path
import subprocess
from urllib.parse import quote
from urllib.request import urlopen


REPOSITORY = "https://raw.githubusercontent.com/BolgovAlex/vkr-portfolio-research"
BASE = "f434111fe22c259a61ba0f2f3e01042a452af96c"
T1 = "71870ae072f8fef4ba9203a6400d6c0b6693902b"
SOL = "b128e145b3b15314a91aa1e424b58bc69bde0749"
U4 = "f267714ac40734caf6be62d58956789464dbd89b"
HQ = "a1aa7dedb863aa4372de4b88729a8cc027fd5c9b"
R13 = "4247b681173b8b3b05be8c028727a2e0cf1245d0"
R11B = "9d223ecc097e8a56d1ee7a6b46221f5827195b49"
CTRL12 = "d15aa13789de712b615b144ec151d8fc67401ec6"
U4_MANIFEST = "M05_U4/inputs.json"
MANIFEST_SHA = "fa0528e64eb262e07bd3e87d66882642425f5762fed1ce53881041d734d36313"
ROOTS = {
    BASE: "base", T1: "t1", "77dbd56d1c421006c0354d3fedf044d20d549757": "ctrl",
    "f0a92a1a4d801b5cc19794c49a94156f731ea353": "hq",
    CTRL12: "ctrl12", "bbfc72b8c42bb729b551f2a402bab7d10bea7a42": "hq12",
    "d19fc5ac9bfb121df86186a9f8f06ae9e5bc984c": "u4",
    "b00c3833f540b2b4871ebe9b89a6e3ee0a4a8af0": "u4",
    "fe7918b9df374bbe62636bf80b83a93c59f53460": "u4",
}
H13 = "research/hq_reviews/r13"
EVIDENCE_T2 = "research/algorithm_growth/m05_t2_r12/evidence"
EVIDENCE_T1 = "research/algorithm_growth/m05_t1_r10/evidence"
QUEUE = "research/hq_reviews/r11/t2_queue.csv"
B_KEYS = "research/hq_reviews/r11b/b_keys.csv"
U4_RELEASE = (
    "PROTOCOL.md", "README.md", "REVIEW.md", "author.txt", "checks.json", "compare.py", "hq.txt",
    "interior.json", "nine.json", "result.json", "reviewer.py", "reviewer.txt", "solve.py", "tests.py",
)
HQ_CONTROLS = ("money.py", "bridge.py", "paired_review.py", "paired_mutations.py",
               "observed_9.json", "observed_85.json", "paired_review.txt")
T2_FILES = (
    "appendix_summary.json", "independent-p.json", "independent-review.json", "independent-settlement.json",
    "independent-terra.txt", "inputs.json", "law_bounds.json", "summary.json", "t2_status.csv",
)
T2 = "research/algorithm_growth/m05_t2_r12"
CAPS = "research/algorithm_growth/annual_joint_caps"
AUXILIARY = {
    (BASE, "base"): (
        f"{CAPS}/calibration.json", f"{CAPS}/transfer/evidence.json", f"{CAPS}/replay.py",
        "research/s04_next/trade_dates.csv",
    ),
    (CTRL12, "hq13"): ("research/hq_reviews/r12/t2_route.py",),
    (SOL, "sol"): (
        f"{T2}/replay_selected.py", f"{T2}/ledger_witness.py", f"{T2}/terra_appendix.py",
        f"{T2}/test_terra_appendix.py", f"{T2}/review/review_r12.py",
        f"{T2}/review/review_terra_r12.py", f"{T2}/review/verify_settlement.py",
        "research/algorithm_growth/m05_t2_r11b/evidence/t2_status.csv",
    ),
}


def github_bytes(revision, file, repo):
    result = subprocess.run(
        ["git", "-C", str(repo), "show", f"{revision}:{file}"],
        stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        env={**os.environ, "GIT_NO_LAZY_FETCH": "1"}, check=False,
    )
    if result.returncode == 0:
        return result.stdout
    with urlopen(f"{REPOSITORY}/{revision}/{quote(file)}", timeout=35) as response:
        return response.read()


def blob_hash(content):
    return sha1(f"blob {len(content)}\0".encode() + content).hexdigest()


def assemble(repo, stage, manifest=None):
    if (stage / "sources").exists():
        raise ValueError(f"Нужен новый каталог sources в {stage}")
    original = manifest.read_bytes() if manifest else github_bytes(U4, U4_MANIFEST, repo)
    if sha256(original).hexdigest() != MANIFEST_SHA:
        raise ValueError("SHA-256 манифеста U4")
    records = json.loads(original)
    expected = {(item["revision"], item["path"]): item for item in records}
    if len(records) != 42 or len(expected) != 42:
        raise ValueError("Ожидаются 42 разные привязки U4")

    # Один набор исходных байтов может использоваться в нескольких копиях
    destinations = {}

    def add(revision, path, directory):
        target = f"sources/{directory}/{path}"
        destinations.setdefault((revision, path), set()).add(target)

    for rev, path in expected:
        add(rev, path, ROOTS[rev])
    for name in U4_RELEASE:
        add(U4, f"M05_U4/{name}", "u4")
    add(U4, U4_MANIFEST, "u4")
    for name in HQ_CONTROLS:
        add(HQ, f"{H13}/{name}", "hq13")
    for name in ("HQ_REVIEW_R13.md", "CHECKS.md", "RESULTS_R13.md"):
        add(R13, f"{H13}/{name}", "hq13")
    for name in T2_FILES:
        add(SOL, f"{EVIDENCE_T2}/{name}", "sol")
    for (revision, directory), paths in AUXILIARY.items():
        for path in paths:
            add(revision, path, directory)
    for name in ("results.json", "independent-review.json", "inputs.json"):
        add(T1, f"{EVIDENCE_T1}/{name}", "sol")
    add(CTRL12, QUEUE, "hq13")
    add(R11B, B_KEYS, "hq13")

    def read(item):
        revision, path = item
        content = original if item == (U4, U4_MANIFEST) else github_bytes(revision, path, repo)
        digest, blob = sha256(content).hexdigest(), blob_hash(content)
        prior = expected.get(item)
        if prior and (digest, blob) != (prior["sha256"], prior["blob"]):
            raise ValueError(f"Хеш исходного файла {revision}:{path}")
        return item, content, digest, blob

    outputs = []
    with ThreadPoolExecutor(max_workers=8) as pool:
        for (revision, path), content, digest, blob in pool.map(read, sorted(destinations)):
            for location in sorted(destinations[revision, path]):
                target = stage / location
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as file:
                    file.write(content)
                outputs.append(dict(archive_path=location, revision=revision, path=path,
                                    sha256=digest, blob=blob, u4_input=(revision, path) in expected))
    (stage / "sources.json").write_text(json.dumps(outputs, sort_keys=True, indent=2) + "\n",
                                       encoding="utf-8")
    print(f"U4: {len(expected)} исходных привязки; файлов в архиве: {len(outputs)}")


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--repo", type=Path, required=True)
    cli.add_argument("--stage", type=Path, required=True)
    cli.add_argument("--u4-manifest", type=Path)
    options = cli.parse_args()
    assemble(options.repo, options.stage, options.u4_manifest)

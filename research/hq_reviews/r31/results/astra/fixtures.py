"""Поставщик примеров отделен от исполняемого шага"""
from .contract import PRIOR, ROOT, coordinator, read

read(ROOT, PRIOR / "samples.py")
from research.hq_reviews.r30.results.astra import samples


def recorded(root, slot):
    path = coordinator.ARCHIVE / "decisions" / (slot["model"]+"_"+slot["signal"])
    names = ("certificates.json",) if slot["model"] == "M" else ("candidate.json", "proof.json")
    return {name: read(root, path / name) for name in names}


def reply(request, files):
    return dict(attempt_sha256=request["attempt_sha256"], begin_sha256=request["begin_sha256"],
                exit_code=0, files=files)

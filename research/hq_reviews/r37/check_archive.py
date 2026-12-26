"""При получении январского входа проверять и свидетельства, и служебные файлы"""
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))

from research.hq_reviews.r37.bridge import ARCHIVE_SHA256, FILES, HERE, JAN, PILOT, ROOT, archive, digest, generate


def check():
    if digest(generate())!=ARCHIVE_SHA256:
        raise AssertionError("generated archive changed")
    original = Path.read_bytes
    total = 0
    for model,names in FILES.items():
        slot,bound,record,payload = archive(model)
        if tuple(payload)!=names or slot["model"]!=record["job"]["model"] or slot["model"]!=model:
            raise AssertionError("unexpected archive")
        directory = ROOT/PILOT/"decisions"/(model+"_"+JAN)
        tests = [(directory/name,"archive payload or receipt mismatch") for name in names]
        if model=="H":
            tests.append((HERE/"inputs/archive.json","archive manifest mismatch"))
        for target,reason in tests:
            def changed(path):
                return original(path)+(b"\n" if path==target else b"")
            with patch.object(Path,"read_bytes",changed):
                try:
                    archive(model)
                except ValueError as exc:
                    if str(exc)!=reason:
                        raise
                else:
                    raise AssertionError((model,target.name))
            total += 1
    print("MATCH 3 archive inputs,",total,"changed files rejected before handoff")


if __name__=="__main__":
    check()

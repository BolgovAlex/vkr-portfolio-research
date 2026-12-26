"""Ограничения запуска и тест однократной записи в локальный Git без решателя"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[3]))
from research.hq_reviews.r39 import short


class ClaimTest(unittest.TestCase):
    def setUp(self):
        stack = self.enterContext
        self.temp = Path(stack(tempfile.TemporaryDirectory()))
        stack(patch.dict(os.environ, GIT_ALLOW_PROTOCOL="file", GIT_CONFIG_GLOBAL=os.devnull,
                         GIT_CONFIG_NOSYSTEM="1", GIT_AUTHOR_NAME="TEST", GIT_COMMITTER_NAME="TEST",
                         GIT_AUTHOR_DATE="2000-01-01T00:00:00Z", GIT_COMMITTER_DATE="2000-01-01T00:00:00Z",
                         GIT_AUTHOR_EMAIL="test@example.invalid", GIT_COMMITTER_EMAIL="test@example.invalid"))
        self.remote = self.temp/"test.git"
        self.copy = self.temp/"first"
        self.other = self.temp/"second"
        subprocess.run(["git","init","-q","--bare","-b","main",self.remote],check=True)
        subprocess.run(["git","init","-q","-b","main",self.copy],check=True)
        stack(patch.multiple(short,ROOT=self.copy, REPO=str(self.remote), ATTEMPT="TEST",
                             CLAIM=Path("test.json"), PERMIT=Path("missing.json"), VERDICT=Path("absent.md")))
        short.git("commit","-q","--allow-empty","-m","test")
        self.base = short.git("rev-parse","HEAD")
        short.git("push","-q",str(self.remote),"HEAD:refs/heads/main")
        short.git("clone","-q",str(self.remote),str(self.other))
        stack(patch.object(short,"inventory",return_value="test"))

    def test_denied_before_preparation(self):
        with patch.object(short,"prepare") as prep, patch.object(short.once,"run_once") as execute:
            with self.assertRaisesRegex(ValueError,"NOT_GRANTED"):
                short.launch(self.temp/"absent")
            with self.assertRaisesRegex(ValueError,"NOT_GRANTED"):
                short.gate("test")
            prep.assert_not_called()
            execute.assert_not_called()
        self.assertEqual(short.remote(),self.base)

    def release(self,denied=False):
        note = short.admission(self.base,"test")
        if denied:
            note = ("STOP: independent review rejects "+self.base).encode()
        (self.copy/short.VERDICT).write_bytes(note)
        short.save(self.copy/short.PERMIT,dict(
            attempt_id="TEST",decision="ONE_DECISION_ONLY",reviewed=self.base,review="PASS",
            review_sha256=short.digest(note),lock_sha256="test",submission="STOP",
            annual="NOT_GRANTED",maximum=short.once.attempt.MAXIMUM))
        short.git("add","--",str(short.VERDICT),str(short.PERMIT))
        short.git("commit","-q","-m","test declaration")
        short.git("push","-q",str(self.remote),"HEAD:refs/heads/main")
        return short.git("rev-parse","HEAD")

    def test_failure_diagnostics(self):
        failed = subprocess.CompletedProcess(["TEST"],1,stdout=b"STOP\n",stderr=b"cause\xff")
        short.preserve(self.temp,"TEST",failed)
        self.assertEqual((self.temp/"TEST.stdout").read_bytes(),failed.stdout)
        self.assertEqual((self.temp/"TEST.stderr").read_bytes(),failed.stderr)
        with self.assertRaises(FileExistsError):
            short.preserve(self.temp,"TEST",failed)

    def test_denial_despite_matching_digest(self):
        rev = self.release(denied=True)
        with self.assertRaisesRegex(ValueError,"review verdict"):
            short.gate("test")
        self.assertEqual(short.remote(),rev)

    def test_rollback_between_gate_and_claim(self):
        rev = self.release()
        self.assertEqual(short.gate("test"),rev)
        short.git("--git-dir="+str(self.remote),"update-ref","refs/heads/main",self.base,rev)
        with self.assertRaises(subprocess.CalledProcessError):
            short.claim(rev,"test")
        self.assertEqual(short.remote(),self.base)

    def test_exclusive_publication(self):
        start = short.claim(self.base,"test")
        self.assertEqual(start,short.remote())
        with self.assertRaises(FileExistsError):
            short.claim(self.base,"test")
        with patch.object(short,"ROOT",self.other):
            with self.assertRaises(subprocess.CalledProcessError):
                short.claim(self.base,"test")
        self.assertEqual(start,short.remote())

    def test_lost_confirmation(self):
        with patch.object(short,"remote",return_value=self.base):
            with self.assertRaisesRegex(ValueError,"claim not confirmed"):
                short.claim(self.base,"test")
        self.assertNotEqual(short.remote(),self.base)

    def test_no_change_is_not_a_claim(self):
        short.claim(self.base,"test")
        nonce = json.loads((self.copy/"test.json").read_bytes())["owner"]
        with patch.object(short,"ROOT",self.other), patch.object(short.secrets,"token_hex",return_value=nonce):
            with self.assertRaisesRegex(ValueError,"not a new fast-forward"):
                short.claim(self.base,"test")


if __name__=="__main__":
    unittest.main()

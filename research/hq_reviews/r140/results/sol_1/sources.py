"""Чтение документальных свидетельств по закрепленной описи"""

from hashlib import sha256
import json


REV = "d602940ff736dc60b9d81b56e0f807dc8e615219"
HERE = "research/hq_reviews/r140"
MANIFEST_SHA = "d7e8be076092614281e78529a53dd7a001f560de8e323688b7a96d1c0b568108"
REPO = "https://github.com/BolgovAlex/vkr-portfolio-research/blob"


class EvidenceError(ValueError):
    """Документ не подтверждает предусмотренную запись"""


class Sources:
    def __init__(self, root):
        self.root = root
        self.content = {}
        raw = self.read_bytes(f"{HERE}/sol_1.sha256")
        if sha256(raw).hexdigest() != MANIFEST_SHA:
            raise EvidenceError("Опись не совпадает с закрепленной ревизией")
        entries = [line.split(maxsplit=1) for line in raw.decode().splitlines()]
        self.hashes = {name: digest for digest, name in entries}
        if len(entries) != 50 or len(self.hashes) != 50:
            raise EvidenceError("Нарушена опись документов")

    def read_bytes(self, name):
        path = self.root / name
        if path.resolve() != self.root.resolve() / name:
            raise EvidenceError("Ссылка за пределы закрепленного документа")
        return path.read_bytes()

    def lines(self, name):
        if name not in self.hashes:
            raise EvidenceError("Документ вне описи")
        if name not in self.content:
            raw = self.read_bytes(name)
            if sha256(raw).hexdigest() != self.hashes[name]:
                raise EvidenceError("Документ не совпадает с закрепленной ревизией")
            self.content[name] = raw.decode("utf-8").splitlines()
        return self.content[name]

    def find(self, name, anchor):
        for number, line in enumerate(self.lines(name), 1):
            if anchor in line:
                return line, link(name, number)
        raise EvidenceError("Опорная формулировка отсутствует в документе")

    def object(self, name):
        return json.loads("\n".join(self.lines(name)))

    def journal(self, name):
        return [(n, json.loads(line)) for n, line in enumerate(self.lines(name), 1) if line.strip()]


def link(name, first, last=None):
    end = f"-L{last}" if last is not None else ""
    return f"{REPO}/{REV}/{name}?plain=1#L{first}{end}"

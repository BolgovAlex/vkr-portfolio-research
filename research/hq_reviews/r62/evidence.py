"""Перенос сохраненного результата с заменой локального пути и сверкой обеих описей"""
import csv
from hashlib import sha256
import json
from pathlib import Path, PurePosixPath
import re
import sys
from tempfile import TemporaryDirectory

SIZE = 850_000
PRIVATE = re.compile(rb"/(?:Users/|private/tmp/|home/[a-z])|BEGIN [^\\n]*PRIV[A]TE KEY|gh[pousr]_[a-zA-Z0-9]{24}|github_pat_[A-Za-z0-9_]{24}")
FIELDS = ("file","raw","published","length","parts","replacements","stored_as")


def check(ok, label):
    if not ok:
        raise ValueError(label)


def checksum(data):
    return sha256(data).hexdigest()


def safe(name):
    path = PurePosixPath(name)
    check(not path.is_absolute() and ".." not in path.parts and path.as_posix()==name
          and re.fullmatch(r"[a-zA-Z0-9._/-]+",name),"PATH")
    return name


def chunks(data):
    if not data:
        return [b""]
    parts = []
    pos = 0
    while pos < len(data):
        end = min(len(data),pos+SIZE)
        if end<len(data):
            line = data.rfind(b"\n",pos,end)
            if line>=pos:
                end = line+1
            else:
                while data[end]&192==128:
                    end -= 1
        check(pos<end,"CHUNK")
        parts.append(data[pos:end])
        pos = end
    return parts


def part_name(target, index, length):
    return target if length==1 else f"{target}.part{index:04d}"


def pack(root, dest):
    root, dest = root.resolve(),dest.resolve()
    check(root.is_dir() and root not in dest.parents and (root/"attempt.json").is_file(),"SOURCE")
    dest.mkdir()
    entries = []
    for path in sorted(root.rglob("*")):
        check(not path.is_symlink() and (path.is_dir() or path.is_file()),"LINK")
        if path.is_dir():
            continue
        name = safe(path.relative_to(root).as_posix())
        original = path.read_bytes()
        original.decode("utf-8")
        prefix = str(root).encode()
        public = original.replace(prefix,b"ANNUAL_WORK")
        check(not PRIVATE.search(public),name+"/LOCAL")
        target = "source/"+checksum(public)+".txt" if name.endswith(".py") else "record/"+name
        pieces = chunks(public)
        for i,piece in enumerate(pieces):
            stored = dest/part_name(target,i,len(pieces))
            stored.parent.mkdir(exist_ok=True,parents=True)
            if stored.exists():
                check(name.endswith(".py") and stored.read_bytes()==piece,"DUPLICATE")
            else:
                stored.write_bytes(piece)
        entries.append(dict(file=name,raw=checksum(original),published=checksum(public),length=len(public),
                            replacements=original.count(prefix),parts=len(pieces),stored_as=target))
    with (dest/"files.csv").open("x",encoding="utf-8",newline="") as out:
        writer = csv.DictWriter(out,fieldnames=FIELDS,lineterminator="\n")
        writer.writeheader()
        writer.writerows(entries)
    return entries


def restore(dest, work):
    work.mkdir()
    used = {"files.csv"}
    with (dest/"files.csv").open(encoding="utf-8",newline="") as stream:
        table = csv.DictReader(stream)
        check(tuple(table.fieldnames)==FIELDS,"INDEX")
        rows = list(table)
    pins = {}
    for entry in rows:
        name = safe(entry["file"])
        target = safe(entry["stored_as"])
        count = int(entry["parts"])
        check(name not in pins and 0<count<10000 and
              target==("source/"+entry["published"]+".txt" if name.endswith(".py") else "record/"+name),
              name+"/INDEX")
        parts = [part_name(target,i,count) for i in range(count)]
        data = b"".join((dest/part).read_bytes() for part in parts)
        check(len(data)==int(entry["length"]) and checksum(data)==entry["published"]
              and not PRIVATE.search(data) and re.fullmatch("[0-9a-f]{64}",entry["raw"]),name+"/HASH")
        check((int(entry["replacements"])==0 and entry["raw"]==entry["published"]) or
              (int(entry["replacements"])>0 and data.count(b"ANNUAL_WORK")==int(entry["replacements"])),
              name+"/ROOT")
        file = work/name
        file.parent.mkdir(parents=True,exist_ok=True)
        with file.open("xb") as out:
            out.write(data)
        used.update(parts)
        pins[name] = entry["raw"]
    check(used=={f.relative_to(dest).as_posix() for f in dest.rglob("*") if f.is_file()},"EXTRA")
    for path in ("nominal","zero"):
        stamp = work/path/"status.json"
        if stamp.is_file():
            index = json.loads(stamp.read_bytes())["files_sha256"]
            check(index=={k[len(path)+1:]:v for k,v in pins.items()
                          if k.startswith(path+"/") and k!=path+"/status.json"},path+"/MANIFEST")
    return pins


def test():
    with TemporaryDirectory() as tmp:
        base = Path(tmp).resolve()
        src,archive,restored = base/"job",base/"pack",base/"check"
        src.mkdir()
        (src/"attempt.json").write_text('{"status":"STOP"}')
        for side in ("nominal","zero"):
            stage = src/side
            stage.mkdir()
            (stage/"solve.py").write_text("# Пример\n")
            (stage/"journal.jsonl").write_text(str(stage)+"\n"+"аб"*454_563+"\n")
            pins = {f.name:checksum(f.read_bytes()) for f in stage.iterdir()}
            (stage/"status.json").write_text(json.dumps(dict(files_sha256=pins)))
        entries = pack(src,archive)
        pins = restore(archive,restored)
        check(len(entries)==len(pins)==7 and
              (restored/"zero/journal.jsonl").read_text().startswith("ANNUAL_WORK/zero\n"),"TEST")
        (archive/"record/attempt.json").write_text("{}")
        try:
            restore(archive,base/"bad")
        except ValueError as e:
            check("HASH" in str(e),"WRONG_FAILURE")
        else:
            raise AssertionError("MUTATION")
    print("MATCH portable paths, split records, duplicate source, mutation")


if __name__=="__main__":
    if len(sys.argv)==2 and sys.argv[1]=="--test":
        test()
    elif len(sys.argv)==4 and sys.argv[1]=="--pack":
        records = pack(Path(sys.argv[2]),Path(sys.argv[3]))
        with TemporaryDirectory() as tmp:
            restore(Path(sys.argv[3]),Path(tmp)/"check")
        print("MATCH",len(records),"files")
    else:
        raise SystemExit("--test or --pack SOURCE DEST")

"""Retrieve only the pinned XML filings from the public 2021 IRS ZIP."""

from argparse import ArgumentParser
from hashlib import sha256
import io
import json
from pathlib import Path
from urllib.request import Request, urlopen
from zipfile import ZipFile


HERE = Path(__file__).resolve().parent


class ArchiveRanges(io.RawIOBase):
    def __init__(self, url, size, etag):
        self.url = url
        self.size = size
        self.etag = etag
        self.position = 0

    def seekable(self):
        return True

    def tell(self):
        return self.position

    def seek(self, offset, whence=io.SEEK_SET):
        origin = {io.SEEK_SET: 0, io.SEEK_CUR: self.position, io.SEEK_END: self.size}
        position = origin[whence] + offset
        if position < 0:
            raise OSError("Negative archive position")
        self.position = position
        return position

    def read(self, size=-1):
        start = self.position
        end = self.size if size < 0 else min(self.size, start + size)
        if end <= start:
            return b""
        if end - start > 100_000_000:
            raise ValueError("Byte range exceeds archive read limit")
        expected = f"bytes {start}-{end - 1}/{self.size}"
        headers = {
            "User-Agent": "VKR academic source verification",
            "Range": f"bytes={start}-{end - 1}",
            "If-Range": self.etag,
            "Accept-Encoding": "identity",
        }
        with urlopen(Request(self.url, headers=headers), timeout=80) as response:
            if (
                response.status != 206
                or response.headers.get("Content-Range") != expected
                or response.headers.get("ETag") != self.etag
            ):
                raise ValueError(f"IRS archive differs from the pinned response for {expected}")
            data = response.read(end - start + 1)
        if len(data) != end - start:
            raise ValueError(f"Incomplete IRS archive response for {expected}")
        self.position = end
        return data


def main():
    parser = ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    capture = json.loads((HERE / "teos_receipt.json").read_text())
    remote = ArchiveRanges(capture["archive"], capture["size"], capture["etag"])
    with ZipFile(remote) as archive:
        for name, metadata in capture["selected_members"].items():
            matches = [
                entry for entry in archive.infolist() if Path(entry.filename).name == name
            ]
            if len(matches) != 1:
                raise ValueError(f"Expected one IRS ZIP entry for {name}")
            info, = matches
            if (
                info.filename != metadata["path_in_archive"]
                or info.header_offset != metadata["header_offset"]
                or f"{info.CRC:08x}" != metadata["crc32"]
            ):
                raise ValueError(f"IRS ZIP entry metadata changed for {name}")
            data = archive.read(info)
            if sha256(data).hexdigest() != metadata["sha256"]:
                raise ValueError(f"IRS XML SHA-256 differs for {name}")
            (args.out / name).write_bytes(data)
            print(f"Verified {name}")


if __name__ == "__main__":
    main()

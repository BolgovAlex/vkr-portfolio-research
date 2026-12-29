"""Получить только служебные поля и два столбца ключей одного выпуска"""

import hashlib
import struct
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

REV = "70893a9868a772cb1f945b22545e59aee5b0fad1"
LFS = "ebf83007c3479738e4fbcc5b92111989e82801a331f2051356fe7b0dbc1dcc73"
SIZE = 1689628702
BUDGET = 256 * 1024 * 1024
BASE = "https://huggingface.co/datasets/OpenSourceAP/CrossSection"
NAME = "Firm%20Level%20Characteristics/Predictors.parquet"


def require(ok, where):
    if not ok:
        raise ValueError("STOP " + where)


def url(op):
    return f"{BASE}/{op}/{REV}/{NAME}"


def digest(b):
    return hashlib.sha256(b).hexdigest()


class HttpsOnly(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        target = urllib.parse.urlparse(newurl)
        require(
            target.scheme == "https"
            and target.hostname
            and (
                target.hostname == "huggingface.co"
                or target.hostname.endswith((".huggingface.co", ".hf.co"))
            ),
            "redirect",
        )
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class Store:
    def __init__(self, root, online):
        self.root = root
        self.online = online
        self.http = urllib.request.build_opener(HttpsOnly())
        self.size = 0
        self.parts = []
        root.mkdir(exist_ok=True, mode=0o700)

    def verify_pointer(self):
        file = self.root / "pointer"
        if not file.exists():
            require(self.online, "pointer cache")
            with self.http.open(url("raw"), timeout=25) as f:
                require(
                    f.status == 200
                    and int(f.headers.get("Content-Length", 0)) < 1024
                    and "text" in f.headers.get("Content-Type", ""),
                    "pointer response",
                )
                buf = f.read(1024)
            require(
                len(buf) < 1024
                and b"version https://git-lfs.github.com/spec/v1" in buf,
                "LFS pointer",
            )
            file.write_bytes(buf)
        raw = file.read_text().splitlines()
        require(f"oid sha256:{LFS}" in raw and f"size {SIZE}" in raw, "LFS metadata")

    def get(self, label, start, length):
        stop = start + length - 1
        require(0 <= start <= stop < SIZE and self.size + length <= BUDGET, "range")
        self.size += length
        part = self.root / f"{start}-{stop}.bin"
        if part.exists():
            data = part.read_bytes()
        else:
            require(self.online, "incomplete cache")
            req = urllib.request.Request(
                url("resolve"),
                headers={
                    "Range": f"bytes={start}-{stop}",
                    "Accept-Encoding": "identity",
                },
            )
            with self.http.open(req, timeout=60) as f:
                require(
                    f.status == 206
                    and f.headers.get("Content-Range")
                    == f"bytes {start}-{stop}/{SIZE}",
                    "Content-Range",
                )
                require(
                    not f.headers.get("Content-Encoding")
                    or f.headers["Content-Encoding"] == "identity",
                    "encoding",
                )
                data = f.read(length + 1)
            require(len(data) == length, "partial response")
            part.write_bytes(data)
        require(len(data) == length, "cache length")
        self.parts.append(
            {"kind": label, "offset": start, "length": length, "sha256": digest(data)}
        )
        return data

    def metadata(self):
        self.verify_pointer()
        require(self.get("header", 0, 4) == b"PAR1", "magic")
        last = self.get("end", SIZE - 8, 8)
        require(last[4:] == b"PAR1", "footer")
        n = struct.unpack("<I", last[:4])[0]
        require(0 < n < 32 * 1024 * 1024, "metadata length")
        meta = self.get("metadata", SIZE - n - 8, n)
        return meta + last


def chunk(meta, group, name):
    col = meta.row_group(group).column(meta.schema.names.index(name))
    require(
        col.path_in_schema == name
        and col.physical_type == "INT32"
        and not col.file_path,
        "key field",
    )
    start = (
        col.dictionary_page_offset if col.has_dictionary_page else col.data_page_offset
    )
    return start, col.total_compressed_size


def outside(groups):
    return sum(g.statistics.max > 202112 for g in groups)


def permitted(ym):
    import numpy as np

    require(
        ym.dtype == np.dtype("int32")
        and (
            (ym >= 100001) & (ym <= 999912) & (ym % 100 >= 1) & (ym % 100 <= 12)
        ).all(),
        "month format",
    )
    return (ym >= 196611) & (ym <= 202111)


def selected(table, group, name):
    val = table.read_row_group(group, columns=[name], use_threads=False)
    require(val.column_names == [name], "projection")
    return val.column(0)


def extract(store):
    """Фильтр не возвращает строки или даты за пределами разрешенной части"""
    import io
    import tempfile

    import numpy as np
    import pyarrow.parquet as pq

    footer = store.metadata()
    meta = pq.read_metadata(io.BytesIO(b"PAR1" + footer))
    require(
        meta.num_row_groups == 14
        and meta.schema.names[:2] == ["permno", "yyyymm"]
        and meta.num_columns == 206,
        "schema",
    )
    months = [meta.row_group(i).column(1) for i in range(meta.num_row_groups)]
    require(
        all(
            g.statistics and g.statistics.has_min_max and not g.statistics.null_count
            for g in months
        ),
        "month statistics",
    )
    require(outside(months) == 14, "metadata changed")
    parts = []
    with tempfile.TemporaryFile("w+b", buffering=0) as f:
        f.write(b"PAR1")
        f.seek(SIZE - len(footer))
        f.write(footer)
        table = pq.ParquetFile(f, pre_buffer=False, buffer_size=0)

        def project(i, name):
            start, length = chunk(meta, i, name)
            require(start >= 4 and start + length <= SIZE - len(footer), "chunk")
            f.seek(start)
            f.write(store.get(f"{name}-{i}", start, length))
            return selected(table, i, name)

        for i, col in enumerate(months):
            if col.statistics.max < 196611 or col.statistics.min > 202111:
                continue
            whole = project(i, "yyyymm")
            require(not whole.null_count, "month missing")
            dates = whole.to_numpy()
            use = permitted(dates)
            if not use.any():
                continue
            valid_dates = dates[use]
            ids = project(i, "permno").filter(use)
            require(not ids.null_count and len(ids) == len(valid_dates), "missing id")
            keys = ids.to_numpy()
            require((keys > 0).all(), "invalid id")
            parts.append((valid_dates, keys))
        table.close()
    require(bool(parts), "empty scope")
    return np.concatenate([p[0] for p in parts]), np.concatenate([p[1] for p in parts])


def monthly(dates, keys):
    import numpy as np

    require(len(dates) == len(keys), "shape")
    order = np.lexsort((keys, dates))
    dates, keys = dates[order], keys[order]
    require(
        not ((dates[1:] == dates[:-1]) & (keys[1:] == keys[:-1])).any(), "duplicate"
    )
    values = {}
    unique, start, count = np.unique(dates, return_index=True, return_counts=True)
    for ym, i, n in zip(unique, start, count, strict=True):
        require(196611 <= ym <= 202111, "scope")
        values[int(ym)] = keys[i : i + n]
    return values


def run(root, online):
    store = Store(root, online)
    dates, keys = extract(store)
    groups = monthly(dates, keys)
    print("OK", len(store.parts), store.size, len(groups))
    return groups, store.parts


if __name__ == "__main__":
    try:
        require(len(sys.argv) == 3 and sys.argv[2] in ("online", "offline"), "usage")
        run(Path(sys.argv[1]), sys.argv[2] == "online")
    except urllib.error.HTTPError as e:
        sys.exit(f"STOP transport {e.code}")
    except ValueError as e:
        sys.exit(str(e) if str(e).startswith("STOP ") else "STOP input")
    except Exception as e:  # noqa: BLE001
        sys.exit("STOP " + type(e).__name__)

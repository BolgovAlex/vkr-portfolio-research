"""Independent canonical byte streams for the two synthetic B8 series only."""
from hashlib import sha256

N = 472804
W = 2**18 + 1
S = 2**21
COST = tuple(106031800 if j in (2, 26) else 105031500 for j in range(27))


def position(rank):
    if rank == N - 1:                       # k
        return 22, 100, None
    if rank == 0:                           # q
        return 21, 102, None
    if rank == W:
        return 1, 101, None
    return 23, 101, rank - 1 - int(rank > W)


def encode(q, m):
    def array(vec):
        return "[" + ",".join(map(str, vec)) + "]"
    return ("[" + array(q) + "," + array(m) + "]\n").encode("ascii")


def canonical():
    previous = None
    fillers = N - 3
    for rank in reversed(range(N)):
        tag, shares, i = position(rank)
        q = [0] * 27
        q[tag] = q[0] = 1
        if i is not None:
            fillers -= 1
            assert fillers == i
            q[2:21] = map(int, format(i, "019b"))
        q[24] = shares - sum(q)
        m = [0] * 27
        m[26] = q[2]
        m[25] = shares - m[26]
        assert min(q) >= 0 and sum(q) == sum(m) == shares
        reserve = sum(x*p for x, p in zip(q, COST, strict=True))
        assert reserve == sum(x*p for x, p in zip(m, COST, strict=True))
        key = (-100*sum(q), reserve, q)
        assert previous is None or previous > key
        previous = key
        yield rank, i, encode(q, m)
    assert fillers == 0


def main():
    if not __debug__:
        raise RuntimeError("Run without -O")
    hashes = {k: sha256() for k in ("input", 2, 4)}
    sizes = dict.fromkeys(hashes, 0)
    counts = dict.fromkeys(hashes, 0)

    def add(k, data):
        hashes[k].update(data)
        sizes[k] += len(data)
        counts[k] += 1

    for rank, i, line in canonical():
        add("input", line)
        indexed = str(rank).encode("ascii") + b"\t" + line
        for level in (2, 4):
            # C=5, e=1. Each filler is affine, so testing its maximum at
            # the two endpoints suffices. q, w and k all reach C-e.
            if i is None or max(level*S+i, (level-1)*S-i) >= 4*S:
                add(level, indexed)
    assert counts == {"input": N, 2: 3, 4: N}
    for k in hashes:
        print(k, "rows", counts[k], "bytes", sizes[k], "SHA256", hashes[k].hexdigest())


if __name__ == "__main__":
    main()


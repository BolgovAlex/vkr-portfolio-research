(() => {
  // Independent P37-B3 calculation, on the two synthetic B2 worlds.
  const log = [];

  function gcd(a, b) {
    if (a < 0n) a = -a;
    while (b !== 0n) [a, b] = [b, a % b];
    return a;
  }

  class Fraction {
    constructor(numerator, denominator = 1n) {
      let n = BigInt(numerator);
      let d = BigInt(denominator);
      if (d === 0n) throw new RangeError("zero denominator");
      if (d < 0n) [n, d] = [-n, -d];
      const factor = gcd(n, d);
      this.n = n / factor;
      this.d = d / factor;
    }

    add(other) { return new Fraction(this.n * other.d + this.d * other.n, this.d * other.d); }
    sub(other) { return new Fraction(this.n * other.d - this.d * other.n, this.d * other.d); }
    mul(other) { return new Fraction(this.n * other.n, this.d * other.d); }
    div(other) { return new Fraction(this.n * other.d, this.d * other.n); }
    cmp(other) {
      const diff = this.n * other.d - this.d * other.n;
      return diff < 0n ? -1 : diff > 0n ? 1 : 0;
    }
    toString() { return this.d === 1n ? String(this.n) : this.n + "/" + this.d; }
  }

  const q = (n, d) => new Fraction(n, d);
  const ZERO = q(0);
  const ONE = q(1);
  const EPS = q(1, 1000000000);
  const IDS = [..."CDZAB"];
  const MASKS = ["-", ...IDS];
  const S = "CDZ";
  const CANDIDATES = ["CDA", "CDB"];
  const MARK = q(100);
  const LIMIT = q(105);
  const FEE_FACTOR = q(10003, 10000);
  const CASH = q(100000);

  function assert(test, description) {
    if (!test) throw new Error(description);
  }

  function tape(world) {
    const x = {"+": [104, 106], "-": [106, 104]}[world];
    const p21 = [{Z: 80, A: 102, B: 96}, {Z: 98, A: 96, B: 106}];
    const rows = [];
    for (let start = 0; start < 2; start++) {
      for (let tail = 0; tail < 2; tail++) {
        const neutral = [MARK, MARK.mul(FEE_FACTOR)];
        const row = {C: neutral, D: neutral};
        for (const name of "ZAB") row[name] = [q(x[start]), q(p21[start][name] * x[tail], 100)];
        rows.push(row);
      }
    }
    return rows;
  }

  function treasury(pack, mask, row, scale, t) {
    let cash = CASH;
    let terminal = ZERO;
    for (const name of pack) {
      if (name === mask) continue;
      const [x, y] = row[name];
      const hWeight = ONE.sub(t).mul(scale[name]);
      const jWeight = x.cmp(LIMIT) <= 0 ? t : ZERO;
      const weight = hWeight.add(jWeight);
      cash = cash.sub(weight.mul(FEE_FACTOR).mul(x));
      terminal = terminal.add(weight.mul(y));
    }
    return cash.add(terminal);
  }

  function allMaskScores(world, t) {
    const rows = tape(world);
    const scale = {};
    for (const name of IDS) {
      const prices = rows.map(row => row[name][0]);
      const total = prices.reduce((sum, x) => sum.add(x), ZERO);
      const filled = prices.filter(x => x.cmp(LIMIT) <= 0).reduce((sum, x) => sum.add(x), ZERO);
      scale[name] = filled.div(total);
    }

    const values = {CDA: {}, CDB: {}};
    for (const mask of MASKS) {
      const control = rows.map(row => treasury(S, mask, row, scale, t));
      for (const pack of CANDIDATES) {
        const differences = rows.map((row, i) => treasury(pack, mask, row, scale, t).sub(control[i]));
        values[pack][mask] = differences.reduce((sum, value) => sum.add(value), ZERO).div(q(rows.length));
      }
    }
    return values;
  }

  function minimum(values) {
    // At equality prefer no cancellation, then the first ID in B2 order.
    let mask = MASKS[0];
    for (const next of MASKS.slice(1)) {
      if (values[next].cmp(values[mask]) < 0) mask = next;
    }
    return [values[mask], mask];
  }

  function preference(a, b) {
    const total = MARK.mul(q(b.length)).cmp(MARK.mul(q(a.length)));
    if (total) return total;
    const reserve = LIMIT.mul(FEE_FACTOR).mul(q(a.length)).cmp(LIMIT.mul(FEE_FACTOR).mul(q(b.length)));
    if (reserve) return reserve;
    for (const name of IDS) {
      const difference = Number(a.includes(name)) - Number(b.includes(name));
      if (difference) return difference;
    }
    return 0;
  }

  function choose(scores) {
    const eligible = CANDIDATES.filter(pack => scores[pack].cmp(EPS) > 0);
    if (!eligible.length) return S;
    const best = eligible.reduce((left, right) => scores[right].cmp(scores[left]) > 0 ? right : left);
    return eligible.filter(pack => scores[best].sub(scores[pack]).cmp(EPS) <= 0).sort(preference)[0];
  }

  function direct(world, t) {
    const maskScores = allMaskScores(world, t);
    const minima = Object.fromEntries(CANDIDATES.map(pack => [pack, minimum(maskScores[pack])]));
    const scores = Object.fromEntries(CANDIDATES.map(pack => [pack, minima[pack][0]]));
    return {winner: choose(scores), minima, maskScores};
  }

  function crossing(left, right, valueLeft, valueRight, level) {
    const change = valueRight.sub(valueLeft);
    if (change.cmp(ZERO) === 0) return null;
    const point = left.add(right.sub(left).mul(level.sub(valueLeft)).div(change));
    return left.cmp(point) < 0 && point.cmp(right) < 0 ? point : null;
  }

  function partition(world) {
    const points = new Map([["0", ZERO], ["1", ONE]]);
    const add = point => { if (point) points.set(String(point), point); };
    const exactSort = () => [...points.values()].sort((a, b) => a.cmp(b));
    const endpoints = [allMaskScores(world, ZERO), allMaskScores(world, ONE)];
    for (const pack of CANDIDATES) {
      for (const [i, first] of MASKS.entries()) {
        for (const second of MASKS.slice(i + 1)) {
          const [h, j] = endpoints.map(values => values[pack][first].sub(values[pack][second]));
          add(crossing(ZERO, ONE, h, j, ZERO));
        }
      }
    }

    // Inside every mask interval, both candidate minima are affine.
    const maskPoints = exactSort();
    for (const [i, left] of maskPoints.slice(0, -1).entries()) {
      const right = maskPoints[i + 1];
      const [u, v] = [left, right].map(t => direct(world, t).minima);
      for (const pack of CANDIDATES) add(crossing(left, right, u[pack][0], v[pack][0], EPS));
      const dLeft = u.CDA[0].sub(u.CDB[0]);
      const dRight = v.CDA[0].sub(v.CDB[0]);
      for (const level of [ZERO.sub(EPS), ZERO, EPS]) add(crossing(left, right, dLeft, dRight, level));
    }
    return exactSort();
  }

  function checkWorld(world) {
    const plus = world === "+";
    const below = q(504399999, 2120000000);
    const above = q(535600001, 2070000000);
    const switchB = q(6539, 10375);
    const zeroGap = q(104, 419);
    const points = partition(world);
    for (const point of plus ? [below, zeroGap, above] : [switchB]) {
      assert(points.some(t => t.cmp(point) === 0), "missing boundary " + point);
    }

    const samples = points.map(t => [t, "point"]);
    samples.push([q(1, 4), "quarter"]);
    for (const [i, left] of points.slice(0, -1).entries()) {
      samples.push([left.add(points[i + 1]).div(q(2)), "open"]);
    }
    samples.sort(([a], [b]) => a.cmp(b));
    log.push([world, "world", points.length, "boundary points"].join(" "));
    for (const [t, kind] of samples) {
      const {winner, minima, maskScores} = direct(world, t);
      const clipped = q(57356, 10000).add(t.mul(plus ? q(428, 100) : q(-517, 100)));
      const single = {
        CDA: q(-5356, 10000).add(t.mul(plus ? q(207, 100) : q(-108, 100))),
        CDB: q(5044, 10000).add(t.mul(plus ? q(-212, 100) : q(313, 100))),
      };
      assert(clipped.cmp(ZERO) > 0, "control loss sign");
      const signature = [];
      for (const pack of CANDIDATES) {
        const name = pack.at(-1);
        for (const mask of MASKS) {
          const wanted = mask === "Z" ? single[pack] : mask === name ? clipped : single[pack].add(clipped);
          assert(maskScores[pack][mask].cmp(wanted) === 0, [world, t, pack, mask].join(" "));
        }
        const [score, selected] = minima[pack];
        const order = single[pack].cmp(clipped);
        const wantedMin = order <= 0 ? single[pack] : clipped;
        const wantedMasks = order < 0 ? "Z" : order > 0 ? name : "Z" + name;
        const ties = MASKS.filter(mask => maskScores[pack][mask].cmp(score) === 0).join("");
        assert(score.cmp(wantedMin) === 0 && ties === wantedMasks && selected === ties[0],
          "minimum for " + pack + " at " + t);
        signature.push(pack + "=" + score + ":" + ties);
      }

      const expected = !plus || t.cmp(below) < 0 ? "CDB" : t.cmp(above) > 0 ? "CDA" : S;
      assert(winner === expected, "winner at " + world + " " + t);
      if (plus && t.cmp(q(1, 4)) === 0) {
        assert(minima.CDA[0].cmp(q(-181, 10000)) === 0 && minima.CDB[0].cmp(q(-256, 10000)) === 0,
          "quarter checkpoint");
      }
      if (plus && (t.cmp(below) === 0 || t.cmp(above) === 0)) {
        const touching = t.cmp(below) === 0 ? "CDB" : "CDA";
        assert(minima[touching][0].cmp(EPS) === 0, "threshold equality");
      }
      if (plus && t.cmp(zeroGap) === 0) {
        assert(minima.CDA[0].cmp(minima.CDB[0]) === 0 && minima.CDA[0].cmp(EPS) < 0,
          "tie below threshold");
      }
      if (!plus && t.cmp(switchB) === 0) {
        assert(minima.CDB[0].cmp(q(1285011, 518750)) === 0 && minima.CDB[1] === "Z",
          "positive coincident minima");
      }
      log.push([kind, t, winner, ...signature].join(" "));
    }
  }

  checkWorld("+");
  checkWorld("-");
  assert(minimum(Object.fromEntries(MASKS.map(mask => [mask, ZERO])))[1] === "-", "empty mask tie");
  assert(choose({CDA: EPS, CDB: EPS}) === S, "strict admission");
  assert(choose({CDA: ONE, CDB: ONE}) === "CDB", "exact admitted tie");
  assert(choose({CDA: ONE, CDB: ONE.sub(EPS)}) === "CDB", "inclusive tie margin");
  assert(choose({CDA: ONE, CDB: ONE.sub(q(2).mul(EPS))}) === "CDA", "outside tie margin");
  assert(choose({CDA: q(2).mul(EPS), CDB: EPS}) === "CDA", "eligibility before tie break");
  log.push("extra checks: empty-mask coincidence; exact threshold; exact admitted tie; inclusive tie margin; outside tie margin; eligibility before tie break");
  log.push("independent P37-B3 OK");
  if (typeof console !== "undefined" && typeof console.log === "function") console.log(log.join("\n"));
  return log.join("\n") + "\n";
})()

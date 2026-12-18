'use strict';
// M05-U5 | Independent reconstruction from the approved T2 table.
// node M05_U5/reviewer.cjs
// load.cjs checks the input bytes. No other module supplies calculations.
// All losses are in micro-USD. All probabilities in the geometry are in
// units of 1/900. The actual matrices use exact common denominators.

function check(ok, msg) {
  if (!ok) throw new Error(msg);
}
const abs = x => x < 0n ? -x : x;
const min = (...xs) => xs.reduce((a, b) => a < b ? a : b);
const max = (...xs) => xs.reduce((a, b) => a > b ? a : b);
const cmp = (a, b) => a === b ? 0 : a < b ? -1 : 1;
function gcd(a, b) {
  a = abs(a);
  b = abs(b);
  while (b) [a, b] = [b, a % b];
  return a;
}
function exact(a, b) {
  check(a % b === 0n, 'inexact division');
  return a / b;
}
function frac(a, b) {
  const d = gcd(a, b);
  return b === d ? String(a / d) : (a / d) + '/' + (b / d);
}
function micro(s) {
  const [a, b] = s.split('/');
  if (b) return exact(BigInt(a) * 1000000n, BigInt(b));
  const [i, f = ''] = s.split('.');
  return exact(BigInt(i + f) * 1000000n, 10n ** BigInt(f.length));
}
const mul = (c, a) => a.map(x => c * x);
const add = (a, b) => a.map((x, i) => x + b[i]);
const sub = (a, b) => a.map((x, i) => x - b[i]);
const dot = (a, b) => a.reduce((s, x, i) => s + x * b[i], 0n);
const sum = a => a.reduce((s, x) => s + x, 0n);

const families = [['base', 'pair_12', 'pair_34'], ['base', 'pair_13', 'pair_24']];
const days = ['2017-03-31', '2018-04-30', '2020-12-31'];
const book = new Map();
const key = (c, m, i, j) => [days[c], i, m, j].join('/');
function readT2(csv) {
  // The byte-pinned export contains no quoted fields.
  const [header, ...rows] = csv.trimEnd().split(/\r?\n/).map(x => x.split(','));
  check(rows.length === 90 && !csv.includes('"'), 'T2 shape');
  const hashes = new Map();
  for (const row of rows) {
    check(row.length === header.length, 'T2 width');
    const t = Object.fromEntries(header.map((h, i) => [h, row[i]]));
    const x = t.key, id = t.trace_sha256;
    const nav = micro(t.nav_usd), eq = micro(t.equity_usd), r = micro(t.R_usd);
    const center = 100000000000n - nav + exact(eq, 5n) + r;
    const slope = exact(eq, 125n); // delta in units of 1%
    check(!book.has(x) && t.status === 'PASS' && id === t.trace_seen_sha256, x);
    check(x === [t.calendar_origin, t.regime, t.method, t.mask].join('/'), x);
    check(t.regime_weight === (t.regime === '0' ? '1/9' : '4/9'), x);
    check(nav === micro(t.archive_nav_usd) && eq === micro(t.archive_equity_usd), x);
    check(r >= 0n && center + slope === micro(t.loss_after_writeoff_usd), x);
    const terms = [nav, eq, r].join('/');
    check(!hashes.has(id) || hashes.get(id) === terms, 'one write-off per hash');
    hashes.set(id, terms);
    book.set(x, {center, slope, r});
  }
  console.log('T2', rows.length, 'rows,', hashes.size, 'distinct hashes');
}
function atoms(c, f, method) {
  return [0, 1, 2].flatMap(i => f.map(j => book.get(key(c, method, i, j))));
}
const losses = (a, d, full = true) => a.map(o => o.center + d * o.slope - (full ? 0n : o.r));

// Accumulate the CDF from below and the ES numerator from above. Combine
// equal losses before choosing the lower quantile and splitting the tail.
function risks(p, x, den) {
  const groups = new Map();
  for (let j = 0; j < 9; j++) groups.set(x[j], (groups.get(x[j]) || 0n) + p[j]);
  const z = [...groups.keys()].sort(cmp);
  const target = exact(den, 100n);
  let cdf = 0n, v;
  for (const u of z) {
    cdf += groups.get(u);
    if (v === undefined && cdf >= den - target) v = u;
  }
  let rest = target, e = 0n;
  for (const u of z.reverse()) {
    const take = min(rest, groups.get(u));
    e += take * u;
    rest -= take;
  }
  check(cdf === den && rest === 0n && v !== undefined, 'CDF / ES mass');
  return [v, e];
}
let pairs = 0;
function evaluate(pk, pm, K, M, den, qn) {
  const s = exact(den, 9n), rows = [s, 4n * s, 4n * s];
  const u = exact(qn, 2n), cols = [den - qn, u, u];
  for (const p of [pk, pm]) {
    check(p.length === 9 && min(...p) >= 0n, 'matrix');
    for (let i = 0; i < 3; i++) {
      check(sum(p.slice(3*i, 3*i+3)) === rows[i], 'row');
      check(p[i] + p[i+3] + p[i+6] === cols[i], 'column');
    }
  }
  const [v, e] = sub(risks(pk, K, den), risks(pm, M, den));
  const tv = exact(sum(sub(pk, pm).map(abs)), 2n);
  pairs++;
  return {v, e, tv, den};
}

// q events under independence. For every subset of atoms, its probability
// times 18 has form x(1-q)+yq, x even. Include equality and both sides.
// The superset of roots works with any ordering and with equal atoms.
function productLaws() {
  const roots = new Map([['0', [0n, 1n]], ['1', [1n, 1n]]]);
  for (let x = 0n; x <= 18n; x += 2n) for (let y = 0n; y <= 18n; y++) {
    let a = 9n - 50n * x, b = 50n * (y - x);
    if (b < 0n) { a = -a; b = -b; }
    if (b > 0n && a >= 0n && a <= b) roots.set(frac(a, b), [a, b]);
  }
  const r = [...roots.values()].sort(([a,b], [c,d]) => cmp(a*d, c*b));
  const pts = r.concat(r.slice(1).map((t, i) => add(t, r[i])));
  return pts.map(([a, b]) => {
    const p = [200n * (b-a), 100n * a, 100n * a];
    return {p: [...p, ...mul(4n, p), ...mul(4n, p)], den: 1800n*b, qn: 1800n*a};
  });
}

// The size of row 0 exceeds the tail. K uses only row 0. For a common
// row 0, pair those atoms and bound all other M losses by their maximum.
// The lower gap bound is min(min_j(K0j-M0j), min(K0)-max(M12)).
// The upper one is max_j(K0j-M0j) as ignoring M12 can only lower M risk.
// Both estimates work for quantiles and tail means, also for unequal
// lower rows. Test tightness for VaR using explicit 3x3 matrices.
function audit(c, f) {
  const AK = atoms(c, f, 'kelly'), AM = atoms(c, f, 'markowitz');
  const label = 'ABC'[c] + '/' + f[1].slice(-2);
  const independent = [], bounds = [], attained = [], unpaired = [];
  const product = productLaws();
  // Check that every atom potentially setting a tail has invariant rank.
  // Conservative independent ranges suffice even for repeated hashes.
  for (const A of [AK, AM]) {
    const top = A.slice(0, 3);
    const candidates = A === AM && c === 2 && f === families[0]
      ? top.concat(A[4]) : top;
    for (const x of candidates) for (const y of A) {
      const lows = [-1n, 1n].map(d => x.center - y.center + d*(x.slope - y.slope) - x.r);
      const highs = lows.map(t => t + x.r + y.r);
      const tied = x.center === y.center && x.slope === y.slope && x.r === 0n && y.r === 0n;
      check(x === y || tied || min(...lows) > 0n || max(...highs) < 0n, 'atom crossing');
      if (!candidates.includes(y)) check(min(...lows) > 0n, 'omitted tail atom');
    }
  }
  for (const d of [-1n, 1n]) {
    // All K row-0 write-offs are zero. Increasing M write-offs lowers
    // both differences. Delta enters affinely on each fixed ordering.
    check(AK.slice(0, 3).every(a => a.r === 0n), 'K write-off');
    const K = losses(AK, d);
    for (const full of [true, false]) {
      const M = losses(AM, d, full);
      const k0 = K.slice(0, 3), m0 = M.slice(0, 3);
      const gaps = sub(k0, m0), outside = min(...k0) - max(...M.slice(3));
      check(min(...gaps, outside) > 0n, 'same row 0');
      bounds.push(min(...gaps, outside), max(...gaps));
      unpaired.push(min(...k0) - max(...M));
      for (let j = 0; j < 3; j++) {
        const first = [0n, 0n, 0n];
        first[j] = 100n;
        const rem = sub([450n, 225n, 225n], first);
        // Keep M[1, pair_12] zero in C/12. Equal splitting of residual
        // masses would change M's VaR when first[j] is base or pair_34.
        const second = [min(400n, rem[0]), 0n, max(0n, 400n - rem[0])];
        const p = [...first, ...second, ...sub(rem, second)];
        const a = evaluate(p, p, K, M, 900n, 450n);
        check(a.v === gaps[j] && a.e > 0n && !a.tv, 'common witness');
        attained.push(a.v);
        const half = [...mul(2n, first), ...rem, ...rem];
        const b = evaluate(mul(2n, p), half, K, M, 1800n, 900n);
        check(b.tv > 0n && b.v > 0n && b.e > 0n, 'row 0 witness');
        if (c === 2 && f === families[0] && j !== 1)
          check(b.v === K[j] - M[4] && b.v !== a.v, 'M outside row 0');
      }
      for (const {p, den, qn} of product) {
        const z = evaluate(p, p, K, M, den, qn);
        check(z.v > 0n && z.e > 0n && !z.tv, 'product');
        independent.push(z.v);
      }
    }
  }
  check(min(...bounds) === min(...attained) && max(...bounds) === max(...attained),
        'common sharpness');
  if (c !== 1) check(min(...unpaired) > 0n, 'A/C arbitrary couplings');
  else {
    check(AK.concat(AM).every(a => !a.r), 'B write-offs');
    check(min(...AK.slice(0, 3).map(a => a.slope)) >
          max(...AM.slice(0, 3).map(a => a.slope)), 'B delta');
    // Both policies rank H > base > L. No K/M equality is possible.
    for (const d of [-1n, 1n]) {
      const K = losses(AK, d), M = losses(AM, d);
      for (const x of [K, M]) check(x[2] > x[0] && x[0] > x[1], 'B ranks');
      for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) {
        const negative = j === 2 && (i === 1 || (i === 0 && f === families[1]));
        check(negative ? K[i] < M[j] : K[i] > M[j], 'B VaR signs');
      }
    }
  }
  console.log(label, 'VaR product', String(min(...independent)), String(max(...independent)),
    'common row 0', String(min(...bounds)), String(max(...bounds)),
    'unpaired lower bound', String(min(...unpaired)));
}

// Exact vertex clipping in homogeneous coordinates. A vertex carries a
// bit mask of its incident supporting hyperplanes, including redundant
// ones. Two vertices form an edge iff no third vertex lies in their
// smallest common face. On a new cut keep the closed halfspace and add
// intersections with the crossing edges. No tolerances or solver.
function reduce(p) {
  const g = p.reduce(gcd);
  check(p[6] > 0n, 'homogeneous denominator');
  return p.map(x => x / g);
}
function box(high) {
  let V = [{p: [], faces: 0n}], bit = 1n;
  for (const x of high) {
    V = V.flatMap(({p, faces}) => [
      {p: [...p, 0n], faces: faces | bit},
      {p: [...p, x], faces: faces | (2n * bit)}
    ]);
    bit *= 4n;
  }
  return {V: V.map(t => ({p: [...t.p, 1n], faces: t.faces})), bit};
}
function cut({V, bit}, plane) {
  const inside = [], outside = [], next = [];
  for (const a of V) {
    const h = dot(plane, a.p);
    if (h > 0n) outside.push([h, a]);
    if (h < 0n) inside.push([h, a]);
    if (h <= 0n) next.push(h ? a : {p: a.p, faces: a.faces | bit});
  }
  for (const [ha, a] of inside) for (const [hb, b] of outside) {
    const m = a.faces & b.faces;
    if (V.some(z => z !== a && z !== b && (z.faces & m) === m)) continue;
    const p = reduce(sub(mul(hb, a.p), mul(ha, b.p)));
    check(!dot(plane, p), 'edge cut');
    next.push({p, faces: m | bit});
  }
  return {V: next, bit: 2n * bit};
}
const basis = [0,1,2,3,4,5,6];
const [hk, lk, hm, lm, Q, W, one] = basis.map(i => basis.map(j => BigInt(i === j)));
const T = mul(9n, one), D = mul(91n, one), S = mul(100n, one);
function transport() {
  // For either row 0: (100-h-l,l,h) <= (900-q,q/2,q/2).
  // Its TV distance to its counterpart equals max of the three absolute
  // differences (dimension 3 and zero sum). The remaining rows must
  // compensate every column. Assigning half the residual to each attains
  // the resulting bound v >= 2*rowTV. W is a budget on rowTV.
  const cuts = [];
  for (const [h, l] of [[hk, lk], [hm, lm]]) {
    cuts.push(sub(add(h,l), S), sub(mul(2n,h), Q), sub(mul(2n,l), Q),
              sub(Q, add(add(h,l), mul(800n,one))));
  }
  for (const z of [sub(hk,hm), sub(lk,lm), sub(add(hk,lk),add(hm,lm))])
    cuts.push(sub(z,W), sub(mul(-1n,z), W));
  return cuts.reduce(cut, box([100n,100n,100n,100n,900n,100n]));
}
function cell(h, l, [base, L, H], j) {
  // g = 9 ES. At h=9 and l=91 the adjacent ES formulas agree.
  // VaR uses the strict tests separately (H iff h>9, L iff l>=91).
  const mid = add(mul(base,T), mul(H-base,h));
  if (j === 0) return {cuts: [sub(h,T), sub(l,D)], g: mid};
  if (j === 1) return {cuts: [sub(D,l)], g: add(mid,mul(base-L,sub(D,l)))};
  return {cuts: [sub(T,h)], g: mul(H,T)};
}
const diff = (j, a, b) => a[j]*b[6] - b[j]*a[6];
const dq = (a, b) => diff(4, a, b);
const dw = (a, b) => diff(5, a, b);
const qstr = a => frac(a[4], 900n*a[6]);
const vstr = a => frac(2n*a[5], 900n*a[6]);
function lowerHull(points) {
  // Project to (q,W). Keep the lower convex hull of each closed cell.
  const out = [];
  points.sort((a,b) => cmp(dq(a,b),0n) || cmp(dw(a,b),0n));
  for (const p of points) {
    if (out.length && !dq(out.at(-1), p)) continue;
    while (out.length >= 2) {
      const b = out.at(-1), a = out.at(-2);
      if (dq(b,a)*dw(p,b) > dw(b,a)*dq(p,b)) break;
      out.pop();
    }
    out.push(p);
  }
  return out;
}
function interpolate([a, b], t) {
  check(dq(b,t) >= 0n && dq(t,a) >= 0n && dq(b,a) > 0n, 'edge range');
  return reduce(add(mul(dq(b,t),a), mul(dq(t,a),b)));
}
function sections(hulls) {
  // Do not convexify the union of cells. Split at every hull vertex.
  // On each open interval a single edge must attain both endpoint minima.
  // This certifies the entire lower envelope, including closed endpoints.
  const edges = [], xs = new Map();
  for (const h of hulls) for (const [i, p] of h.entries()) {
    if (i) edges.push([h[i-1], p]);
    xs.set(qstr(p), p);
  }
  const qs = [...xs.values()].sort((a,b) => cmp(dq(a,b), 0n));
  const minima = qs.map(t => {
    const candidates = hulls.flat().filter(p => !dq(t,p));
    for (const e of edges)
      if (dq(t,e[0]) > 0n && dq(e[1],t) > 0n) candidates.push(interpolate(e, t));
    return candidates.reduce((a,b) => dw(a,b) <= 0n ? a : b);
  });
  const result = [];
  for (let i = 1; i < minima.length; i++) {
    const a = minima[i-1], b = minima[i];
    const e = edges.find(z => dq(a,z[0]) >= 0n && dq(z[1],b) >= 0n &&
      !dw(interpolate(z,a), a) && !dw(interpolate(z,b), b));
    check(e, 'envelope needs an additional cut');
    result.push([interpolate(e,a), interpolate(e,b)]);
  }
  check(result.length && qstr(minima.at(-1)) === '1', 'ES domain');
  return result;
}

// From h,l for each policy construct full matrices by splitting the
// residual columns equally. Verify TV from all nine entries each time.
function lift([h, l, u, r, q, w, z], K, M) {
  function matrix(a,b) {
    const row = [100n*z-a-b, b, a];
    const rem = sub([1800n*z-2n*q, q, q], mul(2n,row));
    return [...mul(4n,row), ...rem, ...rem];
  }
  const out = evaluate(matrix(h,l), matrix(u,r), K, M, 3600n*z, 4n*q);
  const dw = max(abs(h-u), abs(l-r), abs(h+l-u-r));
  check(out.tv === 8n*dw && dw <= w, 'row compensation');
  return out;
}

function diagnose(f, poly) {
  const K = losses(atoms(1, f, 'kelly'), -1n);
  const M = losses(atoms(1, f, 'markowitz'), -1n);
  const series = f === families[0];
  const label = series ? 'B/12' : 'B/13';
  const hulls = [], feasible = [];
  for (let i = 0; i < 3; i++) for (let j = 0; j < 3; j++) {
    const a = cell(hk,lk,K,i), b = cell(hm,lm,M,j);
    const gap = sub(a.g, b.g);
    const P = [...a.cuts, ...b.cuts].reduce(cut, poly);
    if (K[i] < M[j]) {
      // VaR uses a half-open cell. Its closure gives the lower bound,
      // and the small shifts below test attainability away from v=0.
      for (const {p} of P.V)
        check(p[4] >= (series ? 182n : 18n)*p[6], 'VaR lower q');
    }
    const E = cut(P,gap);
    for (const {p} of E.V) {
      const out = lift(p, K, M);
      check(out.e === 4n*dot(gap,p) && out.e <= 0n, 'ES cell');
      feasible.push({p, e: out.e});
    }
    if (E.V.length) hulls.push(lowerHull(E.V.map(v => v.p)));
  }

  const intervals = sections(hulls);
  const first = intervals[0][0];
  for (const {p, e} of feasible)
    if (!dq(first,p)) check(!e, 'no strict ES at first q');
  const knots = [first];
  const probes = [[0n,1n], [1n,50n], [91n,450n], [2n,9n], [1n,2n], [1n,1n]];
  for (const [a,b] of intervals) {
    for (const p of [a, reduce(add(a,b)), b]) {
      const out = lift(p,K,M);
      check(out.tv === 8n*p[5] && !out.e && out.v > 0n, 'ES boundary');
      probes.push([p[4],900n*p[6]]);
    }
    if (knots.length >= 2) {
      const y = knots.at(-1), x = knots.at(-2);
      if (dq(y,x)*dw(b,y) === dw(y,x)*dq(b,y)) knots.pop();
    }
    knots.push(b);
  }
  // With VaR<0, M has h>9 and K has h<=9. A small motion M -> K
  // would reduce v without changing ES(M), impossible at minimum v.
  console.log(label, 'VaR infimum 0, unattained for', series ? 'q>=91/450' : 'q>1/50');
  console.log(label, 'ES closed knots (q,v)', knots.map(p => '(' + qstr(p) + ',' + vstr(p) + ')').join(' '));

  // Explicit sign constructions. On the pieces split by the listed
  // breakpoints all masses are affine, including the saturating minima.
  // hK=9, hM=9+epsilon gives opposite signs at arbitrarily small v.
  // hK=0, lK maximal, hM=min(9,q/2), lM=min(91,q/2) gives the best
  // ES difference at fixed q and positive VaR difference. Above first q,
  // the best ES gap is strictly negative. Increasing hM when possible
  // switches VaR and preserves ES. The checks include all breakpoints.
  probes.sort(([a,b],[c,d]) => cmp(a*d,c*b));
  const tests = probes.concat(probes.slice(1).map((p,i) => add(p,probes[i])));
  for (const [n,b] of tests) {
    const z = 2n*b, q = 1800n*n, u = q/2n;
    const t = 9n*z, l = min(91n*z,u), s = 100n*z;
    const canVaR = series ? u >= 91n*z : u > t;
    const sign = cmp(q*first[6], first[4]*z);
    const lo = min(s,u), hi = min(t,u);
    const pos = lift([0n,lo,hi,l,q,s,z], K, M);
    check(pos.v > 0n && cmp(pos.e,0n) === -sign, 'VaR+ ES signs');
    if (canVaR) {
      const eps = min(t, u-t);
      for (const k of [2n, 1000000000n]) {
        const a = [k*t,k*l,k*t+eps,k*l-eps,k*q,eps,k*z];
        const neg = lift(a, K, M);
        check(neg.v < 0n && neg.e > 0n && neg.tv === 8n*eps, 'VaR- ES+');
      }
      const both = lift([0n,2n*lo,2n*t+eps,2n*l-eps,2n*q,2n*s,2n*z], K, M);
      check(both.v < 0n && cmp(both.e,0n) === -sign, 'VaR- ES signs');
    }
  }
  const z = 10n, q = series ? 1890n : 162n, u = q/2n;
  const ex = lift([0n, u, series ? 100n : u, series ? 900n : u, q, 1000n, z], K, M);
  console.log(label, 'q=' + frac(q,900n*z), 'VaR', String(ex.v), 'ES', frac(100n*ex.e,ex.den));
}

function jumps() {
  const AK = atoms(1, families[1], 'kelly'), AM = atoms(1, families[1], 'markowitz');
  // v twice the moved mass. Denominator 90,000 throughout.
  const row = [8200n, 900n, 900n];
  const p = [...row, ...mul(4n,row), ...mul(4n,row)];
  const p1 = add(p, [-1n,0n,1n, 1n,0n,-1n, 0n,0n,0n]);
  const values = [];
  for (const [k,m] of [[p,p], [p,p1], [p1,p1]]) {
    const out = evaluate(k, m, losses(AK,0n), losses(AM,0n), 90000n, 16200n);
    check(out.tv === (k === m ? 0n : 2n), 'small move TV');
    values.push(String(out.v));
  }
  const r = [22500n, 6700n, 10800n];
  const a = [0n, 9100n, 900n, ...r, ...r];
  const b = add(a, [0n,-1n,1n, 0n,1n,-1n, 0n,0n,0n]);
  const out = evaluate(a, b, losses(AK,-1n), losses(AM,-1n), 90000n, 45000n);
  check(out.tv === 2n && out.v < 0n, 'jump');
  console.log('B/13 VaR q=9/50 (product, M moved, both moved)', ...values, 'q=1/2', String(out.v));
}

function review(csv) {
  readT2(csv);
  console.log('Units: micro-USD for losses, probabilities for q and v.');
  for (let c = 0; c < 3; c++) for (const f of families) audit(c,f);
  const P = transport();
  for (const f of families) diagnose(f,P);
  jumps();
  console.log('PASS:', pairs, 'pairs of full matrices with checked margins, TV, CDF and tail mass');
}

const input = require('./load.cjs')();
review(input['research/algorithm_growth/m05_t2_r12/evidence/t2_status.csv']);

// Optional second pass only after the reconstruction from T2 above.
// node M05_U5/reviewer.cjs --result
if (process.argv[2] === '--result') {
  const fs = require('node:fs'), path = require('node:path');
  const raw = fs.readFileSync(path.join(__dirname, 'result.jsonl'), 'utf8');
  const R = raw.trimEnd().split('\n').map(s => JSON.parse(s));
  check(R.length === 7 && R[6].name === 'other', 'output shape');
  const fraction = s => {
    const [a, b=1n] = String(s).split('/').map(BigInt);
    return [a,b];
  };
  const units = (s,d) => {
    const [a,b] = fraction(s);
    return exact(a*d,b);
  };
  const lcm = (a,b) => a*b/gcd(a,b);
  let nWitness = 0, nCuts = 0, nIndependent = 0;

  // D is a common probability denominator. ES in USD times 10000 D
  // equals the unnormalized sum of loss in micro-USD times mass units.
  function matrixTest(c,f,d,z) {
    const K = losses(atoms(c,f,'kelly'),d), M = losses(atoms(c,f,'markowitz'),d);
    const D = [z.q,...z.P,...z.T].map(x => fraction(x)[1]).reduce(lcm,900n);
    const q = units(z.q,D), P = z.P.map(x => units(x,D)), T = z.T.map(x => units(x,D));
    const r = evaluate(P,T,K,M,D,q);
    check(r.tv === units(z.v,D) && r.v === micro(z.Q) && r.e === units(z.ES,10000n*D), 'risk/TV');
    for (const [x,p,obj] of [[K,P,z.K],[M,T,z.M]]) {
      const [v,e] = risks(p,x,D);
      check(v === micro(obj.Q) && e === units(obj.ES,10000n*D), 'individual risk');
      check(Object.keys(obj.tail).every(j => /^[0-8]$/.test(j)), 'tail indices');
      const took = p.map((_,j) => units(obj.tail[j] || 0,D));
      check(sum(took) === D/100n && dot(took,x) === e, 'tail cost');
      for (let i=0; i<9; i++) {
        check(took[i] >= 0n && took[i] <= p[i], 'tail support');
        check(x[i] <= v || took[i] === p[i], 'above quantile');
        check(x[i] >= v || took[i] === 0n, 'below quantile');
      }
    }
    nWitness++;
  }
  for (let i=0; i<6; i++) {
    const c = Math.floor(i/2), f = families[i%2], row = R[i];
    check(row.name === 'ABC'[c] + (i%2 ? ' separated' : ' series'), 'case');
    const AK = atoms(c,f,'kelly'), AM = atoms(c,f,'markowitz');
    const z = row.full;
    matrixTest(c,f,-1n,z.min);
    matrixTest(c,f,1n,z.max);
    matrixTest(c,f,-1n,z.unpaired_min);
    for (const [flags,o] of [[[true,true],z], [[false,true],row.lower], [[true,false],row.upper]]) {
      const pp = [], same = [], sep = [], dom = [], off = [], mm = [];
      for (const d of [-1n,1n]) {
        const K = losses(AK,d,flags[0]), M = losses(AM,d,flags[1]);
        same.push(...sub(K.slice(0,3),M.slice(0,3)));
        sep.push(min(...K.slice(0,3)) - max(...M));
        dom.push(min(...K.slice(0,3)) - max(...K.slice(3)));
        off.push(min(...K.slice(0,3)) - max(...M.slice(3)));
        mm.push(min(...M.slice(0,3)) - max(...M.slice(3)));
        for (const {p,den,qn} of productLaws()) pp.push(evaluate(p,p,K,M,den,qn).v);
      }
      check(min(...same) === micro(o.common[0][0]) && max(...same) === micro(o.common[1][0]), 'same');
      check(min(...sep) === micro(o.different[0]), 'different');
      check(min(...dom) === micro(o.K0_Kout) && min(...off) === micro(o.K0_Mout) &&
            min(...mm) === micro(o.M0_Mout), 'outside');
      check(min(...pp) === micro(o.independent[0][0]) &&
            max(...pp) === micro(o.independent[1][0]), 'independent');
      for (const [score,q,delta] of o.independent) {
        const d = units(delta,100n), K = losses(AK,d,flags[0]), M = losses(AM,d,flags[1]);
        const [a,b] = fraction(q), first = [200n*(b-a),100n*a,100n*a];
        const p = [...first,...mul(4n,first),...mul(4n,first)];
        check(evaluate(p,p,K,M,1800n*b,1800n*a).v === micro(score), 'independent witness');
        nIndependent++;
      }
    }
    if (c === 1) {
      for (const v of Object.values(row.threshold.examples)) matrixTest(c,f,-1n,v);
      const K = losses(AK,-1n), M = losses(AM,-1n);
      const P = transport(), hulls = [];
      for (let a=0; a<3; a++) for (let b=0; b<3; b++) {
        const x = cell(hk,lk,K,a), y = cell(hm,lm,M,b);
        const E = [...x.cuts,...y.cuts,sub(x.g,y.g)].reduce(cut,P);
        if (E.V.length) hulls.push(lowerHull(E.V.map(o => o.p)));
      }
      const lines = sections(hulls);
      for (const [q,vq,ve,strict,best] of row.threshold.checks) {
        const [n,d] = fraction(q), Z = 2n*d, a = 1800n*n, u = a/2n;
        const T = [0n,min(u,100n*Z),min(u,9n*Z),min(u,91n*Z),a,100n*Z,Z];
        const witness = lift(T,K,M);
        check(units(best,witness.den*10000n) === witness.e && strict === (witness.e < 0n), 'free TV');
        const edge = lines.find(([l,r]) => dq(l,T) <= 0n && dq(T,r) <= 0n);
        check(ve === (edge ? vstr(interpolate(edge,T)) : 'inf'), 'ES threshold');
        const allowed = i === 2 ? u >= 91n*Z : u > 9n*Z;
        check(vq === (allowed ? '0' : 'inf'), 'VaR range');
        nCuts++;
      }
    }
  }
  for (const z of R[6].same) matrixTest(2,families[0],0n,z);
  for (const z of R[6].cycle) matrixTest(1,families[1],0n,z);
  matrixTest(1,families[0],-1n,R[6].opposite.series);
  matrixTest(1,families[1],-1n,R[6].opposite.separated);
  check(nWitness === 33 && nIndependent === 36 && nCuts === 30, 'review coverage');
  console.log('PASS result.jsonl:', nWitness, 'matrix pairs,', nIndependent,
              'product extrema,', nCuts, 'threshold rows');
}

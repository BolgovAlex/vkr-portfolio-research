'use strict';
// Accept only exact Git bytes. An optional staging root has five named trees.
const fs = require('node:fs'), path = require('node:path');
const crypto = require('node:crypto'), cp = require('node:child_process');
const root = path.dirname(__dirname);
const dirs = {f434:'base', f267:'src', b128:'sol', a1aa:'ctrl13', 4247:'hq13'};
const hash = (b, h='sha256') => crypto.createHash(h).update(b).digest('hex');
function local(name, expected) {
  const b = fs.readFileSync(path.join(__dirname,name));
  if (hash(b) !== expected) throw Error(name);
  return b.toString('utf8');
}
module.exports = function load() {
  local('PROTOCOL.md','c669fcd8b4419941e793cd880ff7cd85d02fade0fad000664e417a10f03e4777');
  const records = JSON.parse(local('inputs.json','408d2f386089685b334f0418a84b5dbf727e46a55fc510d4fa26e295863c9089'));
  const out = {};
  for (const {revision, path:p, blob, sha256} of records) {
    const b = process.env.U5_INPUTS ?
      fs.readFileSync(path.join(process.env.U5_INPUTS,dirs[revision.slice(0,4)],p)) :
      cp.execFileSync('git',['show',revision+':'+p],{cwd:root});
    if (hash(b) !== sha256 ||
        hash(Buffer.concat([Buffer.from('blob '+b.length+'\0'),b]),'sha1') !== blob)
      throw Error(p);
    out[p] = b.toString('utf8');
  }
  return out;
};

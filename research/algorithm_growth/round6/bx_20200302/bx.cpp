#include <algorithm>
#include <array>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <map>
#include <set>
#include <sstream>
#include <string>
#include <vector>
#include <zlib.h>
using namespace std;
using U = uint64_t;
U be(const unsigned char *p, int n) {
  U v = 0;
  while (n--)
    v = (v << 8) | *p++;
  return v;
}
string stock(const unsigned char *p, int n = 8) {
  string s((char *)p, n);
  while (!s.empty() && s.back() == ' ')
    s.pop_back();
  return s;
}
string hex(const unsigned char *p, int n) {
  static const char *d = "0123456789abcdef";
  string s;
  for (int i = 0; i < n; i++) {
    s += d[p[i] >> 4];
    s += d[p[i] & 15];
  }
  return s;
}
struct Event {
  U ts, offset, match = 0, shares = 0, price = 0;
  string raw, value, reason;
};
struct Target {
  string symbol, id, signal;
  int locate = -1;
  vector<Event> directory, action, op, prints;
  set<U> broken;
  U mismatch = 0;
};
int main(int argc, char **argv) {
  if (argc != 4) {
    cerr << "usage: bx file.gz targets.tsv out.jsonl\n";
    return 2;
  }
  vector<Target> t;
  ifstream in(argv[2]);
  string name, id, signal;
  while (in >> name >> id >> signal) {
    Target x;
    x.symbol = name;
    x.id = id;
    x.signal = signal;
    t.push_back(x);
  }
  if (t.size() != 23) {
    cerr << "expected 23 targets\n";
    return 2;
  }
  map<string, int> byname;
  for (int i = 0; i < (int)t.size(); i++)
    if (!byname.emplace(t[i].symbol, i).second) {
      cerr << "duplicate ticker\n";
      return 2;
    }
  array<int, 65536> loc;
  loc.fill(-1);
  gzFile f = gzopen(argv[1], "rb");
  if (!f)
    return 2;
  gzbuffer(f, 1 << 20);
  ofstream out(argv[3]);
  if (!out)
    return 2;
  const int cap = 8 * 1024 * 1024;
  vector<unsigned char> b(cap + 65538);
  size_t have = 0, pos = 0;
  bool end = false;
  U records = 0, offset = 0, err = 0, after = 0, sc = 0, so = 0, ss = 0,
    smtime = 0, sstime = 0, sqtime = 0;
  char last = '?', lastcode = '-';
  string error, last_system_frame_hex;
  U empty_frames = 0;
  auto fail = [&](string x) {
    err++;
    if (error.empty())
      error = x;
  };
  const U lo = (15 * 3600 + 59 * 60) * 1000000000ULL,
          hi = 16 * 3600 * 1000000000ULL;
  while (!end) {
    if (have - pos < 65538) {
      if (pos) {
        memmove(b.data(), b.data() + pos, have - pos);
        have -= pos;
        pos = 0;
      }
      int n = gzread(f, b.data() + have, cap - (int)have);
      if (n < 0) {
        int z;
        fail(gzerror(f, &z));
        break;
      }
      if (!n) {
        int z;
        const char *m = gzerror(f, &z);
        if (z != Z_OK && z != Z_STREAM_END)
          fail(m);
        end = true;
      } else
        have += n;
    }
    while (have - pos >= 2) {
      int len = be(b.data() + pos, 2);
      if (len < 1) {
        empty_frames++;
        fail("zero frame");
        end = true;
        break;
      }
      if (have - pos < (size_t)len + 2)
        break;
      U off = offset;
      const unsigned char *p = b.data() + pos + 2;
      pos += len + 2;
      offset += len + 2;
      records++;
      if (sc)
        after++;
      char k = p[0];
      last = k;
      lastcode = (k == 'S' && len >= 12) ? p[11] : '-';
      if (len < 11) {
        fail("short common header");
        end = true;
        break;
      }
      U ts = be(p + 5, 6);
      int l = be(p + 1, 2);
      if (k == 'S' && len == 12) {
        last_system_frame_hex = hex(p - 2, len + 2);
        if (p[11] == 'O')
          so++;
        if (p[11] == 'S') {
          ss++;
          sstime = ts;
        }
        if (p[11] == 'Q')
          sqtime = ts;
        if (p[11] == 'M')
          smtime = ts;
        if (p[11] == 'C')
          sc++;
      }
      if (k == 'R') {
        if (len != 39) {
          fail("invalid R");
          end = true;
          break;
        }
        auto it = byname.find(stock(p + 11));
        if (it != byname.end()) {
          int j = it->second;
          if (t[j].locate != -1 && t[j].locate != l)
            t[j].mismatch++;
          t[j].locate = l;
          if (loc[l] != -1 && loc[l] != j)
            t[j].mismatch++;
          loc[l] = j;
          t[j].directory.push_back(
              {ts, off, 0, 0, 0, hex(p, len), string(1, p[19]), ""});
        }
        continue;
      }
      int j = loc[l];
      if (j < 0)
        continue;
      Target &x = t[j];
      if (k == 'H') {
        if (len != 25) {
          fail("invalid H");
          end = true;
          break;
        }
        if (stock(p + 11) != x.symbol)
          x.mismatch++;
        x.action.push_back({ts, off, 0, 0, 0, hex(p, len), string(1, p[19]),
                            stock(p + 21, 4)});
      } else if (k == 'h') {
        if (len != 21) {
          fail("invalid h");
          end = true;
          break;
        }
        if (stock(p + 11) != x.symbol)
          x.mismatch++;
        x.op.push_back({ts, off, 0, 0, 0, hex(p, len),
                        string(1, p[19]) + string(1, p[20]), ""});
      } else if (k == 'P' && ts >= lo && ts < hi) {
        if (len != 44) {
          fail("invalid P");
          end = true;
          break;
        }
        if (stock(p + 24) != x.symbol)
          x.mismatch++;
        x.prints.push_back({ts, off, be(p + 36, 8), be(p + 20, 4),
                            be(p + 32, 4), hex(p, len), "P", ""});
      } else if (k == 'B') {
        if (len != 19) {
          fail("invalid B");
          end = true;
          break;
        }
        x.broken.insert(be(p + 11, 8));
      }
    }
    if (end && have != pos)
      fail("partial frame");
  }
  int z = gzclose(f);
  if (z != Z_OK)
    fail("gzip close error");
  out << "{\"kind\":\"run\",\"records\":" << records
      << ",\"uncompressed_bytes\":" << offset << ",\"errors\":" << err
      << ",\"error\":\"" << error << "\",\"gzip_status\":" << z
      << ",\"start_count\":" << so << ",\"system_start_count\":" << ss
      << ",\"end_count\":" << sc << ",\"after_end\":" << after
      << ",\"system_start_ts_ns\":" << sstime
      << ",\"market_open_ts_ns\":" << sqtime
      << ",\"market_end_ts_ns\":" << smtime << ",\"last\":\"" << last
      << "\",\"last_code\":\"" << lastcode << "\",\"last_system_frame_hex\":\""
      << last_system_frame_hex << "\",\"empty_frames_seen\":" << empty_frames
      << "}\n";
  auto show = [&](const char *key, const vector<Event> &v) {
    out << ",\"" << key << "\":[";
    bool first = true;
    for (const auto &e : v) {
      if (!first)
        out << ",";
      first = false;
      out << "{\"ts_ns\":" << e.ts << ",\"offset\":" << e.offset
          << ",\"raw_hex\":\"" << e.raw << "\",\"value\":\"" << e.value
          << "\",\"reason\":\"" << e.reason << "\"";
      if (e.value == "P")
        out << ",\"match\":" << e.match << ",\"shares\":" << e.shares
            << ",\"price_1e4\":" << e.price;
      out << "}";
    }
    out << "]";
  };
  for (auto &x : t) {
    vector<Event> kept;
    U bad = 0;
    for (auto &e : x.prints)
      if (x.broken.count(e.match))
        bad++;
      else
        kept.push_back(e);
    if (kept.size() > 5)
      kept.erase(kept.begin(), kept.end() - 5);
    out << "{\"kind\":\"target\",\"symbol\":\"" << x.symbol
        << "\",\"security_id\":\"" << x.id << "\",\"prior_signal\":\""
        << x.signal << "\",\"locate\":" << x.locate
        << ",\"mismatch\":" << x.mismatch
        << ",\"P_in_last_minute\":" << x.prints.size()
        << ",\"P_cancelled\":" << bad
        << ",\"broken_match_count\":" << x.broken.size();
    show("R", x.directory);
    show("H", x.action);
    show("h", x.op);
    show("P_examples", kept);
    out << "}\n";
  }
  return err ? 1 : 0;
}

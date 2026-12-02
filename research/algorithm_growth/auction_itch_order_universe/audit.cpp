// Nasdaq TotalView-ITCH 5.0 / BinaryFILE, полный день и фиксированная прежняя
// совокупность
#include <array>
#include <chrono>
#include <cstdint>
#include <cstring>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <unordered_set>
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
string sym(const unsigned char *p) {
  string x((const char *)p, 8);
  while (!x.empty() && x.back() == ' ')
    x.pop_back();
  return x;
}
struct Event {
  U time, price, match, shares;
  char type, flag, side, price_known, invalid_balance;
};
struct Book {
  uint32_t qty, price;
  uint16_t locate;
  char side;
};
struct Q {
  int locate;
  string name;
  U time, qty, price, match;
};
struct S {
  bool selected = false, seen = false;
  string name;
  char category = 0, auth = 0;
  Q expected{};
  array<U, 256> count{}, missing{}, missing_window{}, overdraw{}, duplicates{};
  U bad_side = 0, symbol_mismatch = 0, selected_q_count = 0;
  vector<Event> candidates;
};
struct Sum {
  U count = 0, shares = 0, broken_count = 0, broken_shares = 0;
};
static array<S, 65536> symbols;
int main(int argc, char **argv) {
  if (argc != 4) {
    cerr << "usage: audit file.gz expected.tsv output.jsonl\n";
    return 2;
  }
  auto t0 = chrono::steady_clock::now();
  ifstream ref(argv[2]);
  int l;
  string name;
  U qt, qty, price, match;
  int expected_count = 0;
  while (ref >> l >> name >> qt >> qty >> price >> match) {
    if (l < 0 || l >= 65536 || symbols[l].selected) {
      cerr << "bad reference\n";
      return 2;
    }
    auto &s = symbols[l];
    s.selected = true;
    s.expected = {l, name, qt, qty, price, match};
    expected_count++;
  }
  if (expected_count < 1) {
    cerr << "empty reference\n";
    return 2;
  }
  gzFile f = gzopen(argv[1], "rb");
  if (!f) {
    cerr << "cannot open gzip\n";
    return 2;
  }
  gzbuffer(f, 1 << 20);
  ofstream out(argv[3]);
  if (!out)
    return 2;
  unordered_map<U, Book> book;
  book.reserve(4000000);
  unordered_set<U> broken;
  vector<Q> qclose;
  const U low = (15 * 3600 + 59 * 60) * 1000000000ULL,
          high = (16 * 3600 + 60) * 1000000000ULL;
  const int cap = 8 * 1024 * 1024;
  vector<unsigned char> buf(cap + 65538);
  size_t avail = 0, pos = 0;
  bool end = false;
  U records = 0, offset = 0, errors = 0, after_end = 0, start_count = 0,
    end_count = 0, q_all = 0, b_all = 0, dir_conflict = 0, max_book = 0,
    unknown_dir = 0;
  char last = '?', lastcode = '-';
  string error;
  auto error_once = [&](const string &x) {
    errors++;
    if (error.empty())
      error = x;
  };
  while (!end) {
    if (avail - pos < 65538) {
      if (pos) {
        memmove(buf.data(), buf.data() + pos, avail - pos);
        avail -= pos;
        pos = 0;
      }
      int n = gzread(f, buf.data() + avail, cap - (int)avail);
      if (n < 0) {
        int z;
        error_once(string("gzread: ") + gzerror(f, &z));
        break;
      }
      if (!n) {
        int z;
        const char *m = gzerror(f, &z);
        if (z != Z_OK && z != Z_STREAM_END)
          error_once(string("gzip: ") + m);
        end = true;
      } else
        avail += n;
    }
    while (avail - pos >= 2) {
      int len = (int)be(buf.data() + pos, 2);
      if (len < 1) {
        error_once("zero frame");
        end = true;
        break;
      }
      if (avail - pos < (size_t)len + 2)
        break;
      const unsigned char *p = buf.data() + pos + 2;
      pos += len + 2;
      offset += len + 2;
      records++;
      if (end_count)
        after_end++;
      char type = p[0];
      last = type;
      lastcode = (type == 'S' && len >= 12) ? p[11] : '-';
      if (len < 11) {
        error_once("short common header");
        end = true;
        break;
      }
      l = (int)be(p + 1, 2);
      U ts = be(p + 5, 6);
      S &s = symbols[l];
      if (type == 'S' && len == 12) {
        if (p[11] == 'O')
          start_count++;
        if (p[11] == 'C')
          end_count++;
      }
      if (type == 'R') {
        if (len != 39) {
          error_once("bad R length");
          end = true;
          break;
        }
        string n = sym(p + 11);
        char c = p[19], a = p[29];
        if (s.seen && (s.name != n || s.category != c || s.auth != a))
          dir_conflict++;
        s.seen = true;
        s.name = n;
        s.category = c;
        s.auth = a;
        continue;
      }
      if (type == 'B') {
        if (len != 19) {
          error_once("bad B length");
          end = true;
          break;
        }
        broken.insert(be(p + 11, 8));
        b_all++;
        continue;
      }
      if (type == 'Q') {
        if (len != 40) {
          error_once("bad Q length");
          end = true;
          break;
        }
        q_all++;
        if (p[39] == 'C')
          qclose.push_back({l, sym(p + 19), ts, be(p + 11, 8), be(p + 27, 4),
                            be(p + 31, 8)});
        continue;
      }
      if (!s.seen && strchr("AFUECXD", type))
        unknown_dir++;
      if (!s.selected)
        continue;
      int need = 0;
      switch (type) {
      case 'A':
        need = 36;
        break;
      case 'F':
        need = 40;
        break;
      case 'U':
        need = 35;
        break;
      case 'E':
        need = 31;
        break;
      case 'C':
        need = 36;
        break;
      case 'X':
        need = 23;
        break;
      case 'D':
        need = 19;
        break;
      default:
        continue;
      }
      if (len != need) {
        error_once("bad selected message length");
        end = true;
        break;
      }
      s.count[(unsigned char)type]++;
      bool window = ts >= low && ts < high;
      U id = be(p + 11, 8);
      if (type == 'A' || type == 'F') {
        if (sym(p + 24) != s.name)
          s.symbol_mismatch++;
        char side = p[19];
        if (side != 'B' && side != 'S')
          s.bad_side++;
        auto ins =
            book.emplace(id, Book{(uint32_t)be(p + 20, 4),
                                  (uint32_t)be(p + 32, 4), (uint16_t)l, side});
        if (!ins.second)
          s.duplicates[(unsigned char)type]++;
        if (book.size() > max_book)
          max_book = book.size();
        continue;
      }
      auto it = book.find(id);
      bool linked = it != book.end() && it->second.locate == l;
      if (!linked) {
        s.missing[(unsigned char)type]++;
        if (window)
          s.missing_window[(unsigned char)type]++;
      }
      if ((type == 'E' || type == 'C') && window) {
        U m = be(p + 23, 8);
        bool related = (ts == s.expected.time || m == s.expected.match);
        if (related) {
          char flag = type == 'C' ? p[31] : '-';
          bool known = type == 'C' || linked;
          U px = type == 'C' ? be(p + 32, 4) : (linked ? it->second.price : 0);
          s.candidates.push_back(
              {ts, px, m, be(p + 19, 4), type, flag,
               linked ? it->second.side : '?', (char)known,
               (char)(linked && be(p + 19, 4) > it->second.qty)});
        }
      }
      if (!linked)
        continue;
      if (type == 'D') {
        book.erase(it);
        continue;
      }
      if (type == 'U') {
        U newid = be(p + 19, 8);
        Book replacement = {(uint32_t)be(p + 27, 4), (uint32_t)be(p + 31, 4),
                            (uint16_t)l, it->second.side};
        book.erase(it);
        if (!book.emplace(newid, replacement).second)
          s.duplicates[(unsigned char)type]++;
        continue;
      }
      U removed = be(p + 19, 4);
      if (removed > it->second.qty) {
        s.overdraw[(unsigned char)type]++;
        book.erase(it);
        continue;
      }
      it->second.qty -= (uint32_t)removed;
      if (!it->second.qty)
        book.erase(it);
    }
    if (end && avail != pos)
      error_once("partial frame");
  }
  int gzstatus = gzclose(f);
  if (gzstatus != Z_OK)
    error_once("gzip close error");
  U eligible = 0, positive = 0, zero = 0, broken_q = 0, missing_dir_q = 0,
    other_q = 0, q_mismatch = 0;
  vector<Q> chosen;
  for (const auto &q : qclose) {
    auto &s = symbols[q.locate];
    if (broken.count(q.match)) {
      broken_q++;
      continue;
    }
    if (!s.seen) {
      missing_dir_q++;
      continue;
    }
    if (q.name != s.name) {
      q_mismatch++;
      continue;
    }
    if ((s.category != 'Q' && s.category != 'G' && s.category != 'S') ||
        s.auth != 'P') {
      other_q++;
      continue;
    }
    eligible++;
    if (!q.qty || !q.price) {
      zero++;
      continue;
    }
    positive++;
    chosen.push_back(q);
    s.selected_q_count++;
    if (!s.selected || s.expected.name != q.name || s.expected.time != q.time ||
        s.expected.qty != q.qty || s.expected.price != q.price ||
        s.expected.match != q.match)
      q_mismatch++;
  }
  U selected_no_q = 0;
  for (auto &s : symbols)
    if (s.selected && s.selected_q_count != 1)
      selected_no_q++;
  out << "{\"kind\":\"run\",\"records\":" << records
      << ",\"uncompressed_bytes\":" << offset << ",\"gzip_status\":" << gzstatus
      << ",\"errors\":" << errors << ",\"error\":\"" << error
      << "\",\"start_count\":" << start_count << ",\"end_count\":" << end_count
      << ",\"after_end\":" << after_end << ",\"last\":\"" << last
      << "\",\"last_code\":\"" << lastcode << "\",\"all_Q\":" << q_all
      << ",\"closing_Q\":" << qclose.size() << ",\"all_B\":" << b_all
      << ",\"broken_Q\":" << broken_q
      << ",\"missing_directory_Q\":" << missing_dir_q
      << ",\"other_Q\":" << other_q << ",\"eligible_Q\":" << eligible
      << ",\"zero_Q\":" << zero << ",\"positive_Q\":" << positive
      << ",\"q_mismatch\":" << q_mismatch
      << ",\"selected_without_unique_Q\":" << selected_no_q
      << ",\"directory_conflict\":" << dir_conflict
      << ",\"order_before_directory_all_symbols\":" << unknown_dir
      << ",\"peak_active_orders\":" << max_book << ",\"elapsed_seconds\":"
      << chrono::duration<double>(chrono::steady_clock::now() - t0).count()
      << "}\n";
  for (const auto &q : chosen) {
    auto &s = symbols[q.locate];
    if (!s.selected)
      continue;
    Sum sums[5][3];
    U equalE = 0, equalC = 0, equalBroken = 0, unknown_price = 0,
      unknown_price_shares = 0, unknown_price_broken = 0, invalid_balance = 0,
      invalid_balance_shares = 0, invalid_flag = 0;
    for (const auto &e : s.candidates) {
      if (e.match == q.match) {
        if (broken.count(e.match))
          equalBroken++;
        else if (e.type == 'E')
          equalE++;
        else
          equalC++;
      }
      if (e.time != q.time)
        continue;
      if (!e.price_known) {
        if (broken.count(e.match))
          unknown_price_broken++;
        else {
          unknown_price++;
          unknown_price_shares += e.shares;
        }
        continue;
      }
      if (e.price != q.price)
        continue;
      if (e.invalid_balance) {
        invalid_balance++;
        invalid_balance_shares += e.shares;
        continue;
      }
      int g = e.type == 'E' ? 0 : (e.flag == 'Y' ? 1 : (e.flag == 'N' ? 2 : 3));
      if (g == 3)
        invalid_flag++;
      int side = e.side == 'B' ? 0 : (e.side == 'S' ? 1 : 2);
      Sum &z = sums[g][side];
      if (broken.count(e.match)) {
        z.broken_count++;
        z.broken_shares += e.shares;
      } else {
        z.count++;
        z.shares += e.shares;
      }
    }
    out << "{\"kind\":\"symbol\",\"symbol\":\"" << q.name
        << "\",\"locate\":" << q.locate << ",\"category\":\"" << s.category
        << "\",\"authenticity\":\"" << s.auth << "\",\"q_time_ns\":" << q.time
        << ",\"q_qty\":" << q.qty << ",\"q_price_1e4\":" << q.price
        << ",\"q_match\":" << q.match << ",\"equal_q_match_E\":" << equalE
        << ",\"equal_q_match_C\":" << equalC
        << ",\"equal_q_match_excluded_B\":" << equalBroken
        << ",\"same_time_unknown_price_E_count\":" << unknown_price
        << ",\"same_time_unknown_price_E_shares\":" << unknown_price_shares
        << ",\"same_time_unknown_price_E_excluded_B\":" << unknown_price_broken
        << ",\"same_time_price_invalid_balance_count\":" << invalid_balance
        << ",\"same_time_price_invalid_balance_shares\":"
        << invalid_balance_shares
        << ",\"same_time_invalid_printable\":" << invalid_flag
        << ",\"symbol_mismatch\":" << s.symbol_mismatch
        << ",\"invalid_side\":" << s.bad_side;
    auto show = [&](const char *label, const array<U, 256> &a) {
      out << ",\"" << label << "\":{";
      bool first = true;
      for (char c : string("AFUECXD")) {
        if (!first)
          out << ",";
        first = false;
        out << "\"" << c << "\":" << a[(unsigned char)c];
      }
      out << "}";
    };
    show("message_count", s.count);
    show("missing_order", s.missing);
    show("missing_order_window", s.missing_window);
    show("overdraw", s.overdraw);
    show("duplicate_active_id", s.duplicates);
    out << ",\"same_time_price\":{";
    const char *gn[] = {"E", "C_Y", "C_N", "C_other"};
    const char *sn[] = {"buy", "sell", "unknown"};
    for (int g = 0; g < 4; g++) {
      if (g)
        out << ",";
      out << "\"" << gn[g] << "\":{";
      for (int side = 0; side < 3; side++) {
        if (side)
          out << ",";
        auto &z = sums[g][side];
        out << "\"" << sn[side] << "\":{\"count\":" << z.count
            << ",\"shares\":" << z.shares
            << ",\"excluded_B_count\":" << z.broken_count
            << ",\"excluded_B_shares\":" << z.broken_shares << "}";
      }
      out << "}";
    }
    out << "}}\n";
  }
  return errors ? 1 : 0;
}

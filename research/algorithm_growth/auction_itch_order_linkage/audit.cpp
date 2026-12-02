#include <algorithm>
#include <cstring>
#include <zlib.h>

#include <array>
#include <chrono>
#include <cstdint>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <sstream>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <vector>
using namespace std;
using u64 = uint64_t;
static u64 be(const unsigned char *p, int n) {
    u64 x = 0;
    while (n--)
        x = (x << 8) | *p++;
    return x;
}
static string stock(const unsigned char *p) {
    string s((const char *)p, 8);
    while (!s.empty() && s.back() == ' ')
        s.pop_back();
    return s;
}
static string ns(u64 x) { return to_string(x); }
struct Order {
    int sym;
    char side, source;
    u64 qty, price, origin_ts, origin_qty, origin_id, origin_offset, prev_id, root_id, root_offset;
};
struct Track {
    int sym;
    char typ, flag;
    u64 id, match;
    vector<string> events;
    bool truncated = false;
};
struct Cross {
    int sym;
    u64 ts, qty, price, match, offset;
    char type;
};
struct Match {
    u64 E = 0, CY = 0, CN = 0, other = 0;
};
struct Exec {
    int sym;
    char type, flag, side;
    u64 ts, price, qty, match;
};
struct Sum {
    u64 count = 0, shares = 0;
};
int main(int argc, char **argv) {
    if (argc != 3) {
        cerr << "usage: audit file.gz output.jsonl\n";
        return 2;
    }
    auto start = chrono::steady_clock::now();
    gzFile gz = gzopen(argv[1], "rb");
    if (!gz) {
        cerr << "cannot open gzip\n";
        return 2;
    }
    gzbuffer(gz, 1 << 20);
    ofstream out(argv[2]);
    if (!out) {
        cerr << "cannot open output\n";
        return 2;
    }
    const vector<string> syms = {"AAPL", "AMD", "MSFT"};
    const u64 low = (15 * 3600 + 59 * 60) * 1000000000ULL, high = (16 * 3600 + 60) * 1000000000ULL,
              samplelo = (15 * 3600 + 59 * 60 + 55) * 1000000000ULL,
              samplehi = (16 * 3600 + 10) * 1000000000ULL;
    array<int, 65536> loc;
    loc.fill(-1);
    array<int, 3> locnum;
    locnum.fill(-1);
    array<array<u64, 256>, 3> counts{}, window{};
    array<u64, 3> selectedE{}, selectedCY{}, selectedCN{}, missing{}, badqty{}, dup{}, badflag{},
        locerror{}, winE{}, winCY{}, winCN{}, winEshares{}, winCYshares{}, winCNshares{};
    unordered_map<u64, Order> orders;
    orders.reserve(1000000);
    unordered_map<u64, vector<int>> watching;
    array<unordered_map<u64, Match>, 3> matches;
    vector<Track> tracks;
    vector<Cross> crosses;
    vector<Exec> executions;
    unordered_set<u64> broken;
    u64 records = 0, offset = 0, decoded = 0, errors = 0, sysC = 0, postC = 0, sysCts = 0;
    char last = '?', lastcode = '?';
    string reason;
    auto note = [&](u64 id, const string &e) {
        auto it = watching.find(id);
        if (it != watching.end())
            for (int k : it->second) {
                if (tracks[k].events.size() < 40)
                    tracks[k].events.push_back(e);
                else
                    tracks[k].truncated = true;
            }
    };
    const int cap = 8 * 1024 * 1024;
    vector<unsigned char> buf(cap + 65538);
    size_t avail = 0, pos = 0;
    bool finished = false;
    while (!finished) {
        if (avail - pos < 65538) {
            if (pos) {
                memmove(buf.data(), buf.data() + pos, avail - pos);
                avail -= pos;
                pos = 0;
            }
            int n = gzread(gz, buf.data() + avail, cap - (int)avail);
            if (n < 0) {
                int z;
                reason = string("gzread: ") + gzerror(gz, &z);
                errors++;
                break;
            }
            if (n == 0) {
                int z;
                const char *msg = gzerror(gz, &z);
                if (z != Z_OK && z != Z_STREAM_END) {
                    reason = string("gzip: ") + msg;
                    errors++;
                }
                finished = true;
            } else
                avail += n;
        }
        while (avail - pos >= 2) {
            int len = (int)be(buf.data() + pos, 2);
            if (len < 1) {
                reason = "zero-length frame";
                errors++;
                finished = true;
                break;
            }
            if (avail - pos < (size_t)len + 2)
                break;
            const unsigned char *p = buf.data() + pos + 2;
            char t = p[0];
            u64 rec_offset = offset;
            offset += len + 2;
            pos += len + 2;
            records++;
            if (sysC)
                postC++;
            last = t;
            lastcode = (t == 'S' && len >= 12) ? p[11] : '-';
            if (len < 11) {
                reason = "short common header";
                errors++;
                finished = true;
                break;
            }
            u64 ts = be(p + 5, 6);
            int l = (int)be(p + 1, 2);
            if (t == 'S' && len == 12 && p[11] == 'C') {
                sysC++;
                sysCts = ts;
            }
            if (t == 'R' && len >= 19) {
                string s = stock(p + 11);
                for (int i = 0; i < 3; i++)
                    if (s == syms[i]) {
                        if ((loc[l] != -1 && loc[l] != i) || (locnum[i] != -1 && locnum[i] != l))
                            locerror[i]++;
                        loc[l] = i;
                        locnum[i] = l;
                    }
            }
            int s = loc[l];
            if (s < 0)
                continue;
            counts[s][(unsigned char)t]++;
            bool in = (ts >= low && ts < high);
            if (in)
                window[s][(unsigned char)t]++;
            int need = 0;
            switch (t) {
            case 'A':
                need = 36;
                break;
            case 'F':
                need = 40;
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
            case 'U':
                need = 35;
                break;
            case 'Q':
                need = 40;
                break;
            case 'B':
                need = 19;
                break;
            default:
                continue;
            }
            if (len != need) {
                reason = "unexpected message length for selected symbol";
                errors++;
                finished = true;
                break;
            }
            if (t == 'B') {
                broken.insert(be(p + 11, 8));
                continue;
            }
            if (t == 'Q') {
                if (stock(p + 19) != syms[s])
                    locerror[s]++;
                crosses.push_back(
                    {s, ts, be(p + 11, 8), be(p + 27, 4), be(p + 31, 8), rec_offset, (char)p[39]});
                continue;
            }
            if (t == 'E' || t == 'C') {
                u64 match = be(p + 23, 8);
                char flag = t == 'C' ? (char)p[31] : '-';
                if (t == 'C' && flag != 'Y' && flag != 'N')
                    badflag[s]++;
                if (in) {
                    auto &m = matches[s][match];
                    u64 q = be(p + 19, 4);
                    if (t == 'E') {
                        m.E++;
                        winE[s]++;
                        winEshares[s] += q;
                    } else if (flag == 'Y') {
                        m.CY++;
                        winCY[s]++;
                        winCYshares[s] += q;
                    } else if (flag == 'N') {
                        m.CN++;
                        winCN[s]++;
                        winCNshares[s] += q;
                    } else
                        m.other++;
                }
            }
            u64 id = be(p + 11, 8);
            if (t == 'A' || t == 'F') {
                if (stock(p + 24) != syms[s])
                    locerror[s]++;
                Order o = {s,  (char)p[19],   t,  be(p + 20, 4), be(p + 32, 4),
                           ts, be(p + 20, 4), id, rec_offset,    0,
                           id, rec_offset};
                if (orders.find(id) != orders.end())
                    dup[s]++;
                orders[id] = o;
                continue;
            }
            auto it = orders.find(id);
            if (it == orders.end() || it->second.sym != s) {
                missing[s]++;
                continue;
            }
            Order o = it->second;
            ostringstream ev;
            ev << "{\"type\":\"" << t << "\",\"ts_ns\":" << ts << ",\"offset\":" << rec_offset
               << ",\"order_id\":" << id << ",\"before\":" << o.qty;
            if (t == 'U') {
                u64 newid = be(p + 19, 8), qty = be(p + 27, 4), price = be(p + 31, 4);
                ev << ",\"new_order_id\":" << newid << ",\"new_qty\":" << qty
                   << ",\"new_price_1e4\":" << price << "}";
                note(id, ev.str());
                if (orders.find(newid) != orders.end())
                    dup[s]++;
                orders.erase(it);
                orders[newid] = {s,   o.side, 'U',        qty, price,     ts,
                                 qty, newid,  rec_offset, id,  o.root_id, o.root_offset};
                auto w = watching.find(id);
                if (w != watching.end()) {
                    auto moved = std::move(w->second);
                    watching.erase(w);
                    auto &dest = watching[newid];
                    dest.insert(dest.end(), moved.begin(), moved.end());
                }
                continue;
            }
            if (t == 'D') {
                ev << ",\"after\":0}";
                note(id, ev.str());
                orders.erase(it);
                watching.erase(id);
                continue;
            }
            u64 qty = be(p + 19, 4);
            if (qty > o.qty) {
                badqty[s]++;
                ev << ",\"invalid_qty\":" << qty << "}";
                note(id, ev.str());
                orders.erase(it);
                watching.erase(id);
                continue;
            }
            u64 after = o.qty - qty;
            ev << ",\"qty\":" << qty << ",\"after\":" << after;
            if (t == 'E' || t == 'C') {
                u64 match = be(p + 23, 8);
                char flag = t == 'C' ? (char)p[31] : '-';
                u64 price = t == 'C' ? be(p + 32, 4) : o.price;
                if (in)
                    executions.push_back({s, t, flag, o.side, ts, price, qty, match});
                ev << ",\"match\":" << match << ",\"printable\":\"" << flag
                   << "\",\"execution_price_1e4\":" << price;
                if (ts >= samplelo && ts < samplehi) {
                    u64 *count =
                        t == 'E' ? &selectedE[s] : (flag == 'N' ? &selectedCN[s] : &selectedCY[s]);
                    if (*count < 2) {
                        (*count)++;
                        Track tr{s, t, flag, id, match, {}, false};
                        ostringstream origin;
                        origin << "{\"type\":\"" << o.source << "\",\"ts_ns\":" << o.origin_ts
                               << ",\"offset\":" << o.origin_offset
                               << ",\"order_id\":" << o.origin_id
                               << ",\"previous_order_id\":" << o.prev_id
                               << ",\"root_add_order_id\":" << o.root_id
                               << ",\"root_add_offset\":" << o.root_offset << ",\"side\":\""
                               << o.side << "\",\"qty\":" << o.origin_qty
                               << ",\"price_1e4\":" << o.price << "}";
                        tr.events.push_back(origin.str());
                        tracks.push_back(tr);
                        watching[id].push_back((int)tracks.size() - 1);
                    }
                }
            }
            ev << "}";
            note(id, ev.str());
            if (after == 0) {
                orders.erase(it);
                watching.erase(id);
            } else
                it->second.qty = after;
        }
        if (finished && avail != pos) {
            if (reason.empty())
                reason = "trailing partial frame";
            errors++;
        }
    }
    int gzclose_code = gzclose(gz);
    if (gzclose_code != Z_OK) {
        errors++;
        if (reason.empty())
            reason = "gzclose failed";
    }
    auto elapsed = chrono::duration<double>(chrono::steady_clock::now() - start).count();
    out << "{\"kind\":\"run\",\"records\":" << records << ",\"uncompressed_bytes\":" << offset
        << ",\"end_of_messages_count\":" << sysC << ",\"end_of_messages_ts_ns\":" << sysCts
        << ",\"records_after_end\":" << postC << ",\"last_type\":\"" << last
        << "\",\"last_system_code\":\"" << lastcode << "\",\"gzip_close_code\":" << gzclose_code
        << ",\"errors\":" << errors << ",\"error_reason\":\"" << reason
        << "\",\"elapsed_seconds\":" << elapsed << "}\n";
    for (int s = 0; s < 3; s++) {
        out << "{\"kind\":\"stats\",\"symbol\":\"" << syms[s] << "\",\"locate\":" << locnum[s]
            << ",\"missing_order\":" << missing[s] << ",\"invalid_quantity\":" << badqty[s]
            << ",\"duplicate_active_order_id\":" << dup[s]
            << ",\"invalid_printable\":" << badflag[s]
            << ",\"symbol_locate_mismatch\":" << locerror[s]
            << ",\"window_exec\":{\"E\":" << winE[s] << ",\"E_shares\":" << winEshares[s]
            << ",\"C_Y\":" << winCY[s] << ",\"C_Y_shares\":" << winCYshares[s]
            << ",\"C_N\":" << winCN[s] << ",\"C_N_shares\":" << winCNshares[s]
            << "},\"counts_day\":{";
        bool first = true;
        for (char t : string("AFUECXDBQ")) {
            if (!first)
                out << ",";
            first = false;
            out << "\"" << t << "\":" << counts[s][(unsigned char)t];
        }
        out << "},\"counts_window\":{";
        first = true;
        for (char t : string("AFUECXDBQ")) {
            if (!first)
                out << ",";
            first = false;
            out << "\"" << t << "\":" << window[s][(unsigned char)t];
        }
        out << "}}\n";
    }
    for (auto &q : crosses)
        if (q.type == 'C') {
            auto it = matches[q.sym].find(q.match);
            Match m = it == matches[q.sym].end() ? Match{} : it->second;
            out << "{\"kind\":\"closing_cross\",\"symbol\":\"" << syms[q.sym]
                << "\",\"ts_ns\":" << q.ts << ",\"offset\":" << q.offset << ",\"qty\":" << q.qty
                << ",\"price_1e4\":" << q.price << ",\"match\":" << q.match
                << ",\"type\":\"C\",\"in_window\":"
                << (q.ts >= low && q.ts < high ? "true" : "false")
                << ",\"equal_match_in_window_E\":" << m.E
                << ",\"equal_match_in_window_C_printable_Y\":" << m.CY
                << ",\"equal_match_in_window_C_printable_N\":" << m.CN
                << ",\"broken_later_or_earlier\":" << (broken.count(q.match) ? "true" : "false")
                << "}\n";
        }
    for (auto &q : crosses)
        if (q.type == 'C') {
            // Группы E, C/Y, C/N, C/other; отдельно покупка, продажа, неизвестная сторона
            Sum kept[4][3], excluded[4][3];
            for (const auto &e : executions)
                if (e.sym == q.sym && e.ts == q.ts && e.price == q.price) {
                    int g = e.type == 'E' ? 0 : (e.flag == 'Y' ? 1 : (e.flag == 'N' ? 2 : 3));
                    int side = e.side == 'B' ? 0 : (e.side == 'S' ? 1 : 2);
                    Sum &v = broken.count(e.match) ? excluded[g][side] : kept[g][side];
                    v.count++;
                    v.shares += e.qty;
                }
            out << "{\"kind\":\"same_time_and_price\",\"symbol\":\"" << syms[q.sym]
                << "\",\"q_match\":" << q.match << ",\"q_ts_ns\":" << q.ts
                << ",\"q_price_1e4\":" << q.price << ",\"groups\":{";
            const char *labels[] = {"E", "C_Y", "C_N", "C_other"};
            const char *sides[] = {"buy", "sell", "unknown"};
            for (int g = 0; g < 4; g++) {
                if (g)
                    out << ",";
                out << "\"" << labels[g] << "\":{";
                for (int side = 0; side < 3; side++) {
                    if (side)
                        out << ",";
                    auto &k = kept[g][side];
                    auto &b = excluded[g][side];
                    out << "\"" << sides[side] << "\":{\"count\":" << k.count
                        << ",\"shares\":" << k.shares << ",\"excluded_broken_count\":" << b.count
                        << ",\"excluded_broken_shares\":" << b.shares << "}";
                }
                out << "}";
            }
            out << "}}\n";
        }
    for (auto &t : tracks) {
        out << "{\"kind\":\"example\",\"symbol\":\"" << syms[t.sym] << "\",\"selected_type\":\""
            << t.typ << "\",\"selected_printable\":\"" << t.flag
            << "\",\"selected_match\":" << t.match
            << ",\"trade_break_anytime\":" << (broken.count(t.match) ? "true" : "false")
            << ",\"events_truncated\":" << (t.truncated ? "true" : "false") << ",\"events\":[";
        for (int i = 0; i < (int)t.events.size(); i++) {
            if (i)
                out << ",";
            out << t.events[i];
        }
        out << "]}\n";
    }
    out.close();
    return errors ? 1 : 0;
}

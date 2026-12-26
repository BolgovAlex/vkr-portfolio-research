#include <algorithm>
#include <cstdint>
#include <cstdlib>
#include <iostream>
#include <stdexcept>
#include <utility>
#include <vector>
using I = std::int64_t;
int main() {
    I upper, cap, count;
    if (!(std::cin >> upper >> cap >> count) || upper < 0 || 16*(upper+1) > 64000000) return 1;
    std::vector<std::pair<I,I>> chunks;
    for (I i=0; i<count; ++i) {
        I mark, weight, q;
        if (!(std::cin >> mark >> weight >> q)) return 2;
        q = std::min(q, upper/mark);
        for (I g=1; q; g*=2) {
            I a=std::min(q,g);
            q-=a;
            chunks.emplace_back(a*mark,a*weight);
        }
    }
    std::sort(chunks.begin(), chunks.end());
    I top=0, work=4*(upper+1);
    for (auto [amount,weight] : chunks) {
        top=std::min(upper,top+amount);
        work+=2*(top-amount+1);
    }
    if (work>25000000) return 3;
    std::cerr << work << '\n';
    std::vector<I> lo(upper+1,cap+2), hi(upper+1,-1);
    lo[0] = hi[0] = 0;
    top=0;
    for (auto [amount,weight] : chunks) {
        top=std::min(upper,top+amount);
        for (I u=top; u>=amount; --u) {
            if (hi[u-amount]<0) continue;
            lo[u]=std::min(lo[u],std::min(cap+1,lo[u-amount]+weight));
            hi[u]=std::max(hi[u],std::min(cap+1,hi[u-amount]+weight));
        }
    }
    for (I a=0; a<=upper; ++a) std::cout << lo[a] << ' ' << hi[a] << '\n';
}

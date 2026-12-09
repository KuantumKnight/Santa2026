#pragma once
// Unchanged bounded cone synthesizer from public GPU-IO reverse_trunk_lns_flat.cpp.
#include "dag_kernel.hpp"
using namespace std;
using namespace elf;
static double secondsNow(){ return elf::monotonicSeconds(); }
// Bounded depth-1/2/3 synthesis plus streamed depth-4 MITM. Each recorded
// expression carries its recipe; inverse matches are replayed before use.
class Synth {
    u64 limit;
    double deadline;
    const unordered_set<u64>& banned;
    vector<u64> pool;
    unordered_set<u64> present;
    unordered_map<u64, Step> f1;
    vector<u64> f1values;
    bool deep;

    bool normalize(const vector<Step>& path, u64 target, int budget, vector<Step>& out) const {
        unordered_set<u64> have = present;
        out.clear();
        for (const auto& s : path) {
            if (have.count(s.r)) continue;
            u64 result = 0;
            if (banned.count(s.r) || !have.count(s.a) || !have.count(s.b) ||
                !eval_op(s.op, s.a, s.b, limit, result) || result != s.r) return false;
            out.push_back(s); have.insert(s.r);
            if ((int)out.size() > budget) return false;
        }
        return have.count(target);
    }

    void addOne(int op, u64 a, u64 b) {
        u64 r = 0;
        if (!eval_op(op, a, b, limit, r) || present.count(r) || banned.count(r)) return;
        if (f1.emplace(r, Step{op, a, b, r}).second) f1values.push_back(r);
    }

public:
    Synth(u64 lim, double until, const unordered_set<u64>& forbidden, bool depth4)
        : limit(lim), deadline(until), banned(forbidden), deep(depth4) {}

    bool expired() const { return secondsNow() >= deadline; }
    bool has(u64 x) const { return present.count(x); }
    void setPool(const vector<u64>& values, const unordered_set<u64>& preferred = {}, int searchCap = 0) {
        pool = values;
        present = unordered_set<u64>(values.begin(), values.end());
        // All virtual starts remain available; only bounded enumeration is
        // restricted. Window inputs and newly synthesized helpers come first.
        if (searchCap > 0 && (int)pool.size() > searchCap) {
            stable_partition(pool.begin(), pool.end(), [&](u64 value) { return preferred.count(value); });
            pool.resize(max(searchCap, (int)count_if(pool.begin(), pool.end(), [&](u64 value) { return preferred.count(value); })));
        }
        f1.clear(); f1values.clear();
        for (size_t i = 0; i < pool.size(); ++i) {
            if ((i & 15) == 0 && expired()) break;
            for (size_t j = i; j < pool.size(); ++j) {
                u64 a = pool[i], b = pool[j];
                addOne(1, a, b); addOne(3, a, b);
                addOne(2, a, b); addOne(2, b, a);
                addOne(4, a, b); addOne(4, b, a);
            }
        }
    }

    int find(u64 target, int budget, vector<Step>& out) {
        out.clear();
        if (present.count(target)) return 0;
        if (budget < 1 || expired()) return -1;
        auto direct = f1.find(target);
        if (direct != f1.end()) { out.push_back(direct->second); return 1; }
        if (budget < 2) return -1;
        Inv iv[6], iv2[6];
        for (u64 x : pool) {
            int count = inverses(target, x, limit, iv);
            for (int q = 0; q < count; ++q) {
                auto hit = f1.find(iv[q].w);
                if (hit != f1.end() && normalize({hit->second, mk(iv[q], x, target)}, target, budget, out))
                    return (int)out.size();
            }
        }
        // A freshly synthesized value can be used twice without being made twice.
        size_t checked = 0;
        for (u64 x : f1values) {
            if ((checked++ & 127) == 0 && expired()) return -1;
            u64 r;
            for (int op : {1, 3}) if (eval_op(op, x, x, limit, r) && r == target &&
                normalize({f1.at(x), {op, x, x, target}}, target, budget, out)) return (int)out.size();
        }
        if (budget < 3 || expired()) return -1;
        checked = 0;
        for (u64 x : f1values) {
            if ((checked++ & 127) == 0 && expired()) return -1;
            int count = inverses(target, x, limit, iv);
            for (int q = 0; q < count; ++q) {
                auto hit = f1.find(iv[q].w);
                if (hit != f1.end() && normalize({f1.at(x), hit->second, mk(iv[q], x, target)}, target, budget, out))
                    return (int)out.size();
            }
        }
        for (u64 x : pool) {
            if (expired()) return -1;
            int count = inverses(target, x, limit, iv);
            for (int q = 0; q < count; ++q) {
                u64 w = iv[q].w;
                if (banned.count(w)) continue;
                for (u64 y : pool) {
                    int count2 = inverses(w, y, limit, iv2);
                    for (int q2 = 0; q2 < count2; ++q2) {
                        auto hit = f1.find(iv2[q2].w);
                        if (hit != f1.end() && normalize({hit->second, mk(iv2[q2], y, w), mk(iv[q], x, target)}, target, budget, out))
                            return (int)out.size();
                    }
                }
                if (w % 2 == 0) {
                    auto hit = f1.find(w / 2);
                    if (hit != f1.end() && normalize({hit->second, {1, w / 2, w / 2, w}, mk(iv[q], x, target)}, target, budget, out))
                        return (int)out.size();
                }
                u64 s = (u64)sqrtl((long double)w);
                while ((__uint128_t)s * s > w) --s;
                while ((__uint128_t)(s + 1) * (s + 1) <= w) ++s;
                auto hit = f1.find(s);
                if ((__uint128_t)s * s == w && hit != f1.end() && normalize({hit->second, {3, s, s, w}, mk(iv[q], x, target)}, target, budget, out))
                    return (int)out.size();
            }
        }
        if (budget < 4 || !deep || expired()) return -1;

        // Reverse depth-1 from F1 and depth-2 from the pool, joined against
        // forward depth-2 chains. This is bounded MITM, not a proof of optimality.
        unordered_map<u64, vector<Step>> need;
        checked = 0;
        for (u64 x : f1values) {
            if ((checked++ & 127) == 0 && expired()) return -1;
            int count = inverses(target, x, limit, iv);
            for (int q = 0; q < count; ++q)
                if (!banned.count(iv[q].w)) need.emplace(iv[q].w, vector<Step>{f1.at(x), mk(iv[q], x, target)});
        }
        for (u64 x : pool) {
            if (expired()) return -1;
            int count = inverses(target, x, limit, iv);
            for (int q = 0; q < count; ++q) {
                u64 w = iv[q].w;
                if (banned.count(w)) continue;
                for (u64 y : pool) {
                    int count2 = inverses(w, y, limit, iv2);
                    for (int q2 = 0; q2 < count2; ++q2)
                        if (!banned.count(iv2[q2].w)) need.emplace(iv2[q2].w,
                            vector<Step>{mk(iv2[q2], y, w), mk(iv[q], x, target)});
                }
            }
        }
        for (u64 y : f1values) {
            if (expired()) return -1;
            vector<u64> rhs = pool; rhs.push_back(y);
            for (u64 x : rhs) for (int op = 1; op <= 4; ++op) for (int side = 0; side < (op == 1 || op == 3 ? 1 : 2); ++side) {
                u64 a = side ? x : y, b = side ? y : x, r;
                if (!eval_op(op, a, b, limit, r) || banned.count(r)) continue;
                auto hit = need.find(r);
                if (hit == need.end()) continue;
                vector<Step> path{f1.at(y), {op, a, b, r}};
                path.insert(path.end(), hit->second.begin(), hit->second.end());
                if (normalize(path, target, budget, out)) return (int)out.size();
            }
        }
        out.clear(); return -1;
    }
};


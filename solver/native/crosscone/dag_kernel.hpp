#pragma once
// Extracted unchanged utility kernel from public GPU-IO reverse_trunk_lns_flat.cpp.
// Source archive: Kaggle GPU-IO v110 (catalog CC0); see provenance.json.
// Source-side and mid-DAG sandwich LNS. No filesystem writes; P input, R/V output.
// Build: clang++ -std=c++20 -O3 -o engine/bin/reverse_trunk_lns engine/reverse_trunk_lns.cpp
// Shared value-DAG and register emission utilities for the Elf Calculator.
// Adapted from the local sin_lns.cpp DAG kernel; existing engines are unchanged.
// A Puzzle must outlive every Dag pointing to it. All arithmetic is integer-only.
#include <algorithm>
#include <array>
#include <charconv>
#include <chrono>
#include <climits>
#include <cmath>
#include <cstdint>
#include <functional>
#include <istream>
#include <limits>
#include <ostream>
#include <queue>
#include <random>
#include <string>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace elf {
using u64 = std::uint64_t;
using u128 = __uint128_t;
using Program = std::vector<std::array<int, 4>>;
inline constexpr char OPC[5] = {'?', '+', '-', '*', '/'};
inline int opCode(int c) {
    switch (c) { case '+': return 1; case '-': return 2; case '*': return 3; case '/': return 4; }
    return 0;
}
inline bool eval_op(int op, u64 a, u64 b, u64 L, u64& result) {
    if (!a || !b || !L) return false;
    u128 value = 0;
    switch (op) {
        case 1: value = u128(a) + b; break;
        case 2: if (a <= b) return false; value = a - b; break;
        case 3: value = u128(a) * b; break;
        case 4: if (a % b) return false; value = a / b; break;
        default: return false;
    }
    if (!value || value > L) return false;
    result = static_cast<u64>(value); return true;
}
inline bool apply_op(int op, u64 a, u64 b, u64 L, u64& result) {
    return eval_op(op, a, b, L, result);
}
struct Step { int op; u64 a, b, r; };
struct Inv { u64 w; int op; int side; };
inline int inverses(u64 target, u64 x, u64 L, Inv* out) {
    if (!target || !x || target > L) return 0;
    int n = 0;
    auto add = [&](u64 w, int op, int side) {
        u64 result = 0;
        if (w && w <= L && eval_op(op, side ? x : w, side ? w : x, L, result) && result == target)
            out[n++] = {w, op, side};
    };
    if (target > x) add(target - x, 1, 0);
    if (x <= L - target) add(target + x, 2, 0);
    if (x > target) add(x - target, 2, 1);
    if (x > 1 && target % x == 0) add(target / x, 3, 0);
    if (x > 1 && u128(target) * x <= L) add(target * x, 4, 0);
    if (x > target && x % target == 0) add(x / target, 4, 1);
    return n;
}
inline Step mk(const Inv& inv, u64 x, u64 target) {
    return inv.side ? Step{inv.op, x, inv.w, target} : Step{inv.op, inv.w, x, target};
}
inline u64 splitmix64(u64 x) {
    x += 0x9e3779b97f4a7c15ULL;
    x = (x ^ (x >> 30)) * 0xbf58476d1ce4e5b9ULL;
    x = (x ^ (x >> 27)) * 0x94d049bb133111ebULL;
    return x ^ (x >> 31);
}
struct Node { u64 v; int op; int a, b; double pos; };
struct Puzzle {
    std::string id;
    std::vector<u64> start, targets;
    u64 L = 0;
    int regs = 48;
    Program prog;
};

inline double monotonicSeconds() {
    return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}

struct RegisterRescueOptions {
    int proposals = 4000;              // Upper bound; the wall deadline can stop earlier.
    double maxMilliseconds = 15.0;
    double deadlineSeconds = std::numeric_limits<double>::infinity();
    u64 seed = 1;
    int window = 24;
    int rematTrials = 6;
    int seedTrials = 8;                // Extra list schedules seed the cutwidth walk.
    bool strictWin = false;            // If true, every successful program is < incumbentUB.
};

struct RegisterRescueStats {
    bool attempted = false, success = false;
    int initialPeak = -1, bestPeak = -1;
    int initialOverflow = -1, bestOverflow = -1;
    int proposals = 0, accepted = 0, precedenceRejected = 0, tabuRejected = 0;
    int rematAttempts = 0, rematSuccesses = 0, extraInstructions = 0, emittedCost = -1;
    double elapsedMilliseconds = 0;
    std::string method;
};

inline bool validateProgram(const Puzzle& p, const Program& program) {
    if (p.regs < 1 || p.regs > 48 || p.start.size() > static_cast<std::size_t>(p.regs) || !p.L || program.size() > 4096)
        return false;
    std::vector<u64> regs(p.regs, 0);
    std::unordered_set<u64> missing(p.targets.begin(), p.targets.end());
    for (std::size_t i = 0; i < p.start.size(); ++i) {
        if (!p.start[i]) return false;
        regs[i] = p.start[i]; missing.erase(regs[i]);
    }
    for (const auto& instruction : program) {
        for (int j = 1; j < 4; ++j) if (instruction[j] < 0 || instruction[j] >= p.regs) return false;
        u64 result = 0;
        if (!eval_op(opCode(instruction[0]), regs[instruction[1]], regs[instruction[2]], p.L, result)) return false;
        regs[instruction[3]] = result; missing.erase(result);
    }
    return missing.empty();
}

// Returns false on EOF or malformed input, setting failbit for malformed blocks.
inline bool readPuzzle(std::istream& in, Puzzle& p) {
    std::string tag;
    if (!(in >> tag)) return false;
    auto fail = [&]() { in.setstate(std::ios::failbit); return false; };
    auto number = [&](u64& value) {
        std::string token;
        if (!(in >> token) || token.empty()) return false;
        auto parsed = std::from_chars(token.data(), token.data() + token.size(), value);
        return parsed.ec == std::errc{} && parsed.ptr == token.data() + token.size();
    };
    Puzzle q;
    int k = 0, m = 0, n = 0;
    if (tag != "P" || !(in >> q.id >> k) || k < 1 || k > 48) return fail();
    q.start.resize(k);
    for (u64& x : q.start) if (!number(x) || !x) return fail();
    if (!(in >> m) || m < 0 || m > 4096) return fail();
    q.targets.resize(m);
    for (u64& x : q.targets) if (!number(x) || !x) return fail();
    if (!number(q.L) || !q.L || !(in >> q.regs >> n) || q.regs < k || q.regs > 48 || n < 0 || n > 4096) return fail();
    q.prog.resize(n);
    for (auto& instruction : q.prog) {
        std::string op;
        if (!(in >> op >> instruction[1] >> instruction[2] >> instruction[3]) || op.size() != 1 || !opCode(op[0])) return fail();
        instruction[0] = op[0];
        for (int j = 1; j < 4; ++j) if (instruction[j] < 0 || instruction[j] >= q.regs) return fail();
    }
    p = std::move(q); return true;
}
inline void writeResult(std::ostream& out, char kind, const Puzzle& p, const Program& program) {
    out << kind << ' ' << p.id << ' ' << p.prog.size() << ' ' << program.size() << '\n';
    for (const auto& x : program) out << char(x[0]) << ' ' << x[1] << ' ' << x[2] << ' ' << x[3] << '\n';
}

struct Dag {
    const Puzzle* P = nullptr;
    std::vector<Node> N;
    int ks = 0;
    std::unordered_map<u64, int> idx;
    void reindex() {
        idx.clear();
        for (int i = 0; i < int(N.size()); ++i) idx.emplace(N[i].v, i);
    }
    int count() const { return int(N.size()) - ks; }
    bool covers() const {
        if (!P) return false;
        for (u64 t : P->targets) {
            auto it = idx.find(t);
            if (it == idx.end() || it->second < 0 || it->second >= int(N.size()) || N[it->second].v != t) return false;
        }
        return true;
    }
    bool valid(bool ordered = true) const {
        if (!P || P->regs < 1 || P->regs > 48 || P->start.size() > std::size_t(P->regs) || ks < 0 || ks > int(N.size())) return false;
        if (idx.size() != N.size()) return false;
        std::unordered_set<u64> starts(P->start.begin(), P->start.end()), seen;
        if (int(starts.size()) != ks) return false;
        for (int i = 0; i < int(N.size()); ++i) {
            const Node& node = N[i];
            auto indexed = idx.find(node.v);
            if (indexed == idx.end() || indexed->second != i) return false;
            if (!node.v || !seen.insert(node.v).second) return false;
            if (i < ks) {
                if (node.op || !starts.count(node.v)) return false;
                continue;
            }
            if (!node.op || node.a < 0 || node.b < 0 || node.a >= int(N.size()) || node.b >= int(N.size()) ||
                (ordered && (node.a >= i || node.b >= i))) return false;
            u64 result = 0;
            if (!eval_op(node.op, N[node.a].v, N[node.b].v, P->L, result) || result != node.v) return false;
        }
        return true;
    }
    bool fromProgram(const Puzzle& p) {
        P = &p; N.clear(); idx.clear(); ks = 0;
        if (!validateProgram(p, p.prog)) return false;
        std::vector<int> regs(p.regs, -1);
        for (int r = 0; r < int(p.start.size()); ++r) {
            auto [it, added] = idx.emplace(p.start[r], int(N.size()));
            if (added) N.push_back({p.start[r], 0, -1, -1, -1.0 + r * 1e-3});
            regs[r] = it->second;
        }
        ks = int(N.size());
        for (int j = 0; j < int(p.prog.size()); ++j) {
            const auto& instruction = p.prog[j];
            int a = regs[instruction[1]], b = regs[instruction[2]], op = opCode(instruction[0]);
            u64 result = 0;
            if (a < 0 || b < 0 || !eval_op(op, N[a].v, N[b].v, p.L, result)) return false;
            auto [it, added] = idx.emplace(result, int(N.size()));
            if (added) N.push_back({result, op, a, b, double(j)});
            regs[instruction[3]] = it->second;
        }
        return clean();
    }
    bool clean() {
        reindex();
        if (!valid(false) || !covers()) return false;
        const int n = int(N.size());
        std::vector<char> keep(n, 0);
        std::vector<int> stack;
        for (u64 target : P->targets) stack.push_back(idx.at(target));
        while (!stack.empty()) {
            int x = stack.back(); stack.pop_back();
            if (keep[x]) continue;
            keep[x] = 1;
            if (N[x].op) { stack.push_back(N[x].a); stack.push_back(N[x].b); }
        }
        for (int i = 0; i < ks; ++i) keep[i] = 1;
        std::vector<int> rem(n, -1);
        std::vector<Node> nodes;
        for (int i = 0; i < n; ++i) if (keep[i]) { rem[i] = int(nodes.size()); nodes.push_back(N[i]); }
        for (Node& node : nodes) if (node.op) { node.a = rem[node.a]; node.b = rem[node.b]; }
        N.swap(nodes); reindex(); return true;
    }
    bool permute(const std::vector<int>& order) {
        if (!valid(false)) return false;
        const int n = int(N.size());
        if (int(order.size()) != n) return false;
        std::vector<int> rem(n, -1);
        for (int i = 0; i < n; ++i) {
            int x = order[i];
            if (x < 0 || x >= n || rem[x] >= 0 || (i < ks && x != i)) return false;
            rem[x] = i;
        }
        for (int i = ks; i < n; ++i) if (rem[N[i].a] >= rem[i] || rem[N[i].b] >= rem[i]) return false;
        std::vector<Node> nodes(n);
        for (int i = 0; i < n; ++i) { nodes[i] = N[order[i]]; nodes[i].pos = i; }
        for (Node& node : nodes) if (node.op) { node.a = rem[node.a]; node.b = rem[node.b]; }
        N.swap(nodes); reindex(); return true;
    }
    bool topo() {
        if (!valid(false)) return false;
        const int n = int(N.size());
        std::vector<std::vector<int>> consumers(n);
        std::vector<int> indegree(n, 0), order;
        for (int i = ks; i < n; ++i) {
            consumers[N[i].a].push_back(i); ++indegree[i];
            if (N[i].a != N[i].b) { consumers[N[i].b].push_back(i); ++indegree[i]; }
        }
        using Priority = std::pair<double, int>;
        std::priority_queue<Priority, std::vector<Priority>, std::greater<Priority>> ready;
        for (int i = 0; i < ks; ++i) {
            order.push_back(i);
            for (int y : consumers[i]) if (--indegree[y] == 0) ready.push({N[y].pos, y});
        }
        while (!ready.empty()) {
            int x = ready.top().second; ready.pop(); order.push_back(x);
            for (int y : consumers[x]) if (--indegree[y] == 0) ready.push({N[y].pos, y});
        }
        return permute(order);
    }
    int pressure() const {
        if (!valid()) return INT_MAX;
        int n = int(N.size()), live = 0, peak = 0;
        std::vector<int> last(n, -1), deaths(n, 0);
        for (int i = ks; i < n; ++i) { last[N[i].a] = i; last[N[i].b] = i; }
        for (int i = 0; i < n; ++i) if (last[i] >= 0) ++deaths[last[i]];
        for (int i = 0; i < ks; ++i) if (last[i] >= 0) ++live;
        peak = live;
        for (int i = ks; i < n; ++i) {
            // Inputs are read before writes, so dying operands can hold the result.
            peak = std::max(peak, std::max(live, live - deaths[i] + 1));
            live -= deaths[i];
            if (last[i] > i) ++live;
        }
        return peak;
    }
    bool dfsLateSchedule() {
        if (!valid(false)) return false;
        reindex();
        int n = int(N.size());
        std::vector<char> mark(n, 0);
        std::vector<int> order;
        for (int i = 0; i < ks; ++i) { order.push_back(i); mark[i] = 2; }
        std::function<bool(int)> visit = [&](int x) {
            if (mark[x] == 2) return true;
            if (mark[x] == 1) return false;
            mark[x] = 1;
            if (!visit(N[x].a) || !visit(N[x].b)) return false;
            mark[x] = 2; order.push_back(x); return true;
        };
        for (u64 t : P->targets) { auto it = idx.find(t); if (it == idx.end() || !visit(it->second)) return false; }
        for (int i = ks; i < n; ++i) if (!visit(i)) return false;
        return permute(order);
    }
    bool listSchedule(int trial = 0) {
        if (trial == 1) return dfsLateSchedule();
        if (!valid(false)) return false;
        const int n = int(N.size());
        std::vector<std::vector<int>> consumers(n);
        std::vector<int> indegree(n, 0), remaining(n, 0), order;
        std::vector<char> ready(n, 0);
        for (int i = ks; i < n; ++i) {
            consumers[N[i].a].push_back(i); ++indegree[i]; ++remaining[N[i].a];
            if (N[i].a != N[i].b) { consumers[N[i].b].push_back(i); ++indegree[i]; ++remaining[N[i].b]; }
        }
        for (int i = 0; i < ks; ++i) {
            order.push_back(i);
            for (int y : consumers[i]) if (--indegree[y] == 0) ready[y] = 1;
        }
        for (int step = ks; step < n; ++step) {
            int best = -1;
            double bestScore = std::numeric_limits<double>::infinity();
            for (int i = ks; i < n; ++i) if (ready[i]) {
                int freed = (remaining[N[i].a] == 1) + (N[i].b != N[i].a && remaining[N[i].b] == 1);
                double noise = trial >= 2 ? (splitmix64(N[i].v ^ u64(trial)) & 1023) * (0.75 / 1024.0) : 0;
                double score = double(!consumers[i].empty()) - (trial >= 2 ? 1.2 : 1.0) * freed + noise + 1e-6 * N[i].pos;
                if (score < bestScore) { bestScore = score; best = i; }
            }
            if (best < 0) return false;
            ready[best] = 0; order.push_back(best);
            --remaining[N[best].a]; if (N[best].a != N[best].b) --remaining[N[best].b];
            for (int y : consumers[best]) if (--indegree[y] == 0) ready[y] = 1;
        }
        return permute(order);
    }
    bool fixPressure(int maxTrials = 18) {
        if (!P) return false;
        if (pressure() <= P->regs) return true;
        for (int trial = 0; trial < maxTrials; ++trial) {
            Dag candidate = *this;
            if (candidate.listSchedule(trial) && candidate.pressure() <= P->regs) { *this = std::move(candidate); return true; }
        }
        return false;
    }
    bool emit(Program& output) const {
        output.clear();
        if (!valid() || !covers()) return false;
        const int n = int(N.size());
        std::vector<int> last(n, -1), reg(n, -1), holder(P->regs, -1);
        for (int i = ks; i < n; ++i) { last[N[i].a] = i; last[N[i].b] = i; }
        for (int r = 0; r < int(P->start.size()); ++r) {
            auto it = idx.find(P->start[r]); if (it == idx.end()) return false;
            int x = it->second;
            if (reg[x] < 0 && last[x] >= 0) { reg[x] = r; holder[r] = x; }
        }
        for (int i = ks; i < n; ++i) {
            int a = N[i].a, b = N[i].b, ra = reg[a], rb = reg[b];
            if (ra < 0 || rb < 0 || holder[ra] != a || holder[rb] != b) { output.clear(); return false; }
            if (last[a] == i) holder[ra] = -1;
            if (last[b] == i) holder[rb] = -1;
            int dest = 0;
            while (dest < P->regs && holder[dest] >= 0) ++dest;
            if (dest == P->regs) { output.clear(); return false; }
            output.push_back({OPC[N[i].op], ra, rb, dest});
            reg[i] = dest; holder[dest] = last[i] > i ? i : -1;
        }
        if (!validateProgram(*P, output)) { output.clear(); return false; }
        return true;
    }
    // Belady eviction plus recursive rematerialization. Pin all live recursion
    // operands, and retain starts until their last TRANSITIVE use: an evicted
    // intermediate can need a start after that start's last direct use.
    bool emitRemat(Program& output, int maxLen, int evictionPolicy = 0, u64 seed = 1,
                   double deadlineSeconds = std::numeric_limits<double>::infinity()) const {
        output.clear();
        const bool bounded = std::isfinite(deadlineSeconds);
        auto expired = [&]() { return bounded && monotonicSeconds() >= deadlineSeconds; };
        if (expired() || std::isnan(deadlineSeconds) || maxLen < 0 || !valid() || !covers()) return false;
        const int n = int(N.size());
        maxLen = std::min(maxLen, 4096);
        std::vector<std::vector<int>> uses(n);
        std::vector<int> lastStart(ks, -1), pin(n, 0), reg(n, -1), holder(P->regs, -1);
        std::vector<u64> roots(n, 0);
        for (int i = 0; i < ks; ++i) roots[i] = u64(1) << i;
        for (int i = ks; i < n; ++i) {
            uses[N[i].a].push_back(i);
            if (N[i].b != N[i].a) uses[N[i].b].push_back(i);
            roots[i] = roots[N[i].a] | roots[N[i].b];
            for (int k = 0; k < ks; ++k) if ((roots[i] >> k) & 1) lastStart[k] = i;
        }
        for (int r = 0; r < int(P->start.size()); ++r) {
            int x = idx.at(P->start[r]);
            if (reg[x] < 0 && lastStart[x] >= 0) { reg[x] = r; holder[r] = x; }
        }
        int current = ks;
        auto nextUse = [&](int x) {
            auto it = std::lower_bound(uses[x].begin(), uses[x].end(), current);
            return it == uses[x].end() ? INT_MAX : *it;
        };
        auto allocate = [&](int a, int b) {
            int best = -1;
            double bestScore = -std::numeric_limits<double>::infinity();
            for (int r = 0; r < P->regs; ++r) {
                int x = holder[r];
                if (x < 0) return r;
                const int ownPins = (x == a) + (x == b);
                if (pin[x] > ownPins || (x < ks && lastStart[x] >= current)) continue;
                int next = nextUse(x);
                // A one-op value with resident operands is an inexpensive split
                // candidate. Actual extra instructions are still bounded by
                // maxLen and independently replayed before success is returned.
                int cost = 1;
                if (x >= ks) {
                    cost += reg[N[x].a] < 0;
                    cost += N[x].a != N[x].b && reg[N[x].b] < 0;
                }
                double score = next == INT_MAX ? 1e12 : double(next);
                if (next != INT_MAX && evictionPolicy == 1) score -= 4.0 * n * (cost - 1);
                if (next != INT_MAX && evictionPolicy == 2) score /= cost;
                if (next != INT_MAX && evictionPolicy == 3 && cost > 1) continue;
                if (evictionPolicy > 0) score += (splitmix64(N[x].v ^ seed ^ u64(current)) & 1023) * 1e-6;
                if (score > bestScore) { bestScore = score; best = r; }
            }
            if (best >= 0) { reg[holder[best]] = -1; holder[best] = -1; }
            return best;
        };
        std::function<bool(int)> ensure = [&](int x) {
            if (expired()) return false;
            if (reg[x] >= 0) return true;
            if (x < ks || int(output.size()) >= maxLen) return false;
            int a = N[x].a, b = N[x].b;
            if (!ensure(a)) return false;
            ++pin[a];
            if (!ensure(b)) { --pin[a]; return false; }
            ++pin[b];
            int ra = reg[a], rb = reg[b], dest = allocate(a, b);
            --pin[a]; --pin[b];
            if (dest < 0 || ra < 0 || rb < 0 || int(output.size()) >= maxLen) return false;
            output.push_back({OPC[N[x].op], ra, rb, dest}); reg[x] = dest; holder[dest] = x;
            return true;
        };
        for (int i = ks; i < n; ++i) {
            if (expired()) { output.clear(); return false; }
            current = i;
            int a = N[i].a, b = N[i].b;
            if (!ensure(a)) { output.clear(); return false; }
            ++pin[a];
            if (!ensure(b)) { output.clear(); return false; }
            ++pin[b];
            int ra = reg[a], rb = reg[b];
            current = i + 1;
            int dest = allocate(a, b);
            --pin[a]; --pin[b];
            if (dest < 0 || int(output.size()) >= maxLen) { output.clear(); return false; }
            output.push_back({OPC[N[i].op], ra, rb, dest}); reg[i] = dest; holder[dest] = i;
        }
        if (!validateProgram(*P, output)) { output.clear(); return false; }
        return true;
    }

    // A bounded second-stage scheduler. Call only after the cheap schedules
    // fail. Targets remain required DAG nodes; the VM permits their registers
    // to be reused after production, so they are not pinned until program end.
    // Window swaps preserve all DAG precedences. The objective uses actual
    // read-before-write register demand, not live edges or DAG width.
    bool rescueRegisters(Program& output, int incumbentUB,
                         const RegisterRescueOptions& options = {},
                         RegisterRescueStats* resultStats = nullptr) const {
        output.clear();
        RegisterRescueStats stats;
        const double started = monotonicSeconds();
        const double budget = options.maxMilliseconds / 1000.0;
        const double deadline = std::min(started + budget, options.deadlineSeconds);
        const int cap = incumbentUB < 0 || incumbentUB > 4096 ? -1 : incumbentUB - (options.strictWin ? 1 : 0);
        auto finish = [&](bool success) {
            stats.success = success;
            stats.elapsedMilliseconds = (monotonicSeconds() - started) * 1000.0;
            if (resultStats) *resultStats = stats;
            if (!success) output.clear();
            return success;
        };
        if (!std::isfinite(budget) || budget <= 0 || std::isnan(options.deadlineSeconds) ||
            options.proposals < 0 || options.window < 1 || options.rematTrials < 0 ||
            options.seedTrials < 0 || cap < 0 || monotonicSeconds() >= deadline ||
            !valid() || !covers() || count() > cap) return finish(false);
        stats.attempted = true;
        const int n = int(N.size());
        const int maxProposals = std::min(options.proposals, 8000);
        std::vector<std::vector<int>> users(n);
        for (int x = ks; x < n; ++x) {
            users[N[x].a].push_back(x);
            if (N[x].a != N[x].b) users[N[x].b].push_back(x);
        }
        struct Metric {
            int peak = 0, overflow = 0;
            std::int64_t score() const { return std::int64_t(peak) * 1000 + overflow; }
        };
        std::vector<int> order(n), position(n), last(n);
        for (int i = 0; i < n; ++i) order[i] = position[i] = i;
        auto metric = [&](const std::vector<int>& ord, const std::vector<int>& pos) {
            std::fill(last.begin(), last.end(), -1);
            for (int x = ks; x < n; ++x) {
                last[N[x].a] = std::max(last[N[x].a], pos[x]);
                last[N[x].b] = std::max(last[N[x].b], pos[x]);
            }
            int live = 0;
            for (int x = 0; x < ks; ++x) live += last[x] >= ks;
            Metric result{live, 0};
            for (int step = ks; step < n; ++step) {
                int x = ord[step], a = N[x].a, b = N[x].b;
                int deaths = (last[a] == step) + (a != b && last[b] == step);
                int needed = std::max(live, live - deaths + 1);
                result.peak = std::max(result.peak, needed);
                result.overflow += std::max(0, needed - P->regs);
                live -= deaths;
                live += last[x] > step;
            }
            return result;
        };
        auto positions = [&](const std::vector<int>& ord) {
            std::vector<int> pos(n);
            for (int i = 0; i < n; ++i) pos[ord[i]] = i;
            return pos;
        };
        Metric current = metric(order, position), bestMetric = current;
        stats.initialPeak = stats.bestPeak = current.peak;
        stats.initialOverflow = stats.bestOverflow = current.overflow;
        struct Saved { Metric metric; std::vector<int> order; };
        std::vector<Saved> saved;
        auto remember = [&](const std::vector<int>& ord, const Metric& m) {
            for (const Saved& old : saved) if (old.order == ord) return;
            saved.push_back({m, ord});
            std::stable_sort(saved.begin(), saved.end(), [](const Saved& a, const Saved& b) {
                return a.metric.score() < b.metric.score();
            });
            if (saved.size() > 8) saved.pop_back();
        };
        remember(order, current);
        auto emitOrder = [&](const std::vector<int>& ord, const char* method) {
            if (monotonicSeconds() >= deadline) return false;
            Dag ordered = *this;
            if (!ordered.permute(ord) || !ordered.emit(output) || int(output.size()) > cap) return false;
            stats.method = method; stats.emittedCost = int(output.size());
            stats.extraInstructions = int(output.size()) - count();
            return true;
        };
        if (current.peak <= P->regs && emitOrder(order, "linear")) return finish(true);

        // Seed with distinct inexpensive heuristics. For unusually large DAGs,
        // skip quadratic list scheduling rather than overrun a short deadline.
        for (int trial = 0; n <= 512 && trial < std::min(options.seedTrials, 24); ++trial) {
            if (monotonicSeconds() >= deadline) break;
            Dag seed = *this;
            if (!seed.listSchedule(trial)) continue;
            std::vector<int> candidate(n);
            for (int i = 0; i < n; ++i) candidate[i] = idx.at(seed.N[i].v);
            auto pos = positions(candidate);
            Metric m = metric(candidate, pos);
            remember(candidate, m);
            if (m.score() < bestMetric.score()) {
                order = candidate; position = std::move(pos); current = bestMetric = m;
                stats.bestPeak = m.peak; stats.bestOverflow = m.overflow;
            }
            if (m.peak <= P->regs && emitOrder(candidate, "list")) return finish(true);
        }

        const bool rematAllowed = count() < cap && options.rematTrials > 0;
        // Reserve time for several genuinely different eviction policies.
        const double annealDeadline = rematAllowed ? started + (deadline - started) * 0.72 : deadline;
        std::mt19937_64 random(options.seed);
        std::unordered_map<u64, int> tabuUntil;
        std::vector<int> bestOrder = order;
        for (int proposal = 0; proposal < maxProposals && n - ks > 1; ++proposal) {
            if ((proposal & 15) == 0 && monotonicSeconds() >= annealDeadline) break;
            ++stats.proposals;
            int i = ks + int(random() % (n - ks - 1));
            int distance = 1;
            if ((random() & 3) != 0) distance += int(random() % std::min(options.window, n - i - 1));
            int j = std::min(n - 1, i + distance);
            int x = order[i], y = order[j];
            bool allowed = position[N[y].a] < i && position[N[y].b] < i;
            for (int consumer : users[x]) if (position[consumer] <= j) { allowed = false; break; }
            if (!allowed) { ++stats.precedenceRejected; continue; }
            u64 key = u64(std::min(x, y)) * u64(n) + u64(std::max(x, y));
            std::swap(order[i], order[j]); position[x] = j; position[y] = i;
            Metric candidate = metric(order, position);
            bool improves = candidate.score() < bestMetric.score();
            auto taboo = tabuUntil.find(key);
            bool blocked = taboo != tabuUntil.end() && taboo->second > proposal && !improves;
            double fraction = double(proposal) / std::max(1, maxProposals);
            double temperature = std::max(4.0, 1200.0 * (1.0 - fraction) * (1.0 - fraction));
            double delta = double(candidate.score() - current.score());
            bool accept = !blocked && (delta <= 0 || std::generate_canonical<double, 53>(random) < std::exp(-delta / temperature));
            if (blocked) ++stats.tabuRejected;
            if (accept) {
                ++stats.accepted; current = candidate; tabuUntil[key] = proposal + 11;
                if (improves) {
                    bestMetric = candidate; bestOrder = order;
                    stats.bestPeak = candidate.peak; stats.bestOverflow = candidate.overflow;
                    remember(order, candidate);
                }
                if (candidate.peak <= P->regs && emitOrder(order, "anneal")) return finish(true);
            } else {
                std::swap(order[i], order[j]); position[x] = i; position[y] = j;
            }
            if ((proposal & 511) == 511) {
                order = bestOrder; position = positions(order); current = bestMetric;
            }
        }
        remember(bestOrder, bestMetric);
        if (rematAllowed) {
            for (int trial = 0; trial < std::min(options.rematTrials, 32); ++trial) {
                if (monotonicSeconds() >= deadline) break;
                const Saved& attempt = saved[std::size_t(trial / 4) % saved.size()];
                // Tight slack is spent only near the register threshold. Larger
                // headroom may justify more extensive recomputation.
                if (attempt.metric.peak > P->regs + 3 && cap - count() <= 2) continue;
                Dag ordered = *this;
                if (!ordered.permute(attempt.order)) continue;
                ++stats.rematAttempts;
                Program candidate;
                if (!ordered.emitRemat(candidate, cap, trial % 4, options.seed + trial, deadline)) continue;
                if (int(candidate.size()) > cap || !validateProgram(*P, candidate)) continue;
                ++stats.rematSuccesses;
                output = std::move(candidate); stats.method = trial % 4 ? "cheap-remat" : "belady";
                stats.emittedCost = int(output.size()); stats.extraInstructions = int(output.size()) - count();
                return finish(true);
            }
        }
        return finish(false);
    }
    // Hashes are fast filters only; compare valueSet() vectors to certify novelty.
    std::vector<u64> valueSet() const {
        std::vector<u64> values;
        for (int i = ks; i < int(N.size()); ++i) values.push_back(N[i].v);
        std::sort(values.begin(), values.end());
        values.erase(std::unique(values.begin(), values.end()), values.end()); return values;
    }
    u64 valueSetHash() const {
        u64 hash = 0;
        for (u64 value : valueSet()) hash ^= splitmix64(value);
        return hash;
    }
};
}  // namespace elf

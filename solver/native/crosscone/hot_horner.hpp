#pragma once
// Independently written query adaptor for Xinzex's hot-value Horner idea:
// https://www.kaggle.com/code/xinzex/santa-2026-cross-cone-cascade-lb-125-061
// Primary notebook v2 and recovered historical control are recorded in
// ../research/source-evidence.json. The archive carrying the reference source
// was catalogued CC0; that does not relicense its upstream Triwalk code.
// No reference closure engine or register scheduler is copied here.
#include "dag_kernel.hpp"
#include <set>

namespace crosshorner {
struct Stats {
    std::uint64_t hot_values=0, outer_tasks=0, probes=0, candidates=0, deadline_hits=0;
};

inline std::vector<std::vector<elf::Step>> find(
    const std::vector<elf::u64>& available,
    const std::unordered_set<elf::u64>& forbidden,
    elf::u64 goal, elf::u64 limit, int max_ops, std::uint64_t seed,
    double deadline_seconds, std::size_t max_results, Stats& stats) {
    using elf::u64;
    using elf::Step;
    std::vector<std::vector<Step>> results;
    bool timed_out=false;
    auto expired=[&]() {
        if(elf::monotonicSeconds()<deadline_seconds) return false;
        if(!timed_out) {++stats.deadline_hits; timed_out=true;}
        return true;
    };
    if(!goal || goal>limit || max_ops<1 || !max_results || expired()) return results;
    std::uint64_t ticks=0;
    auto stop=[&]() {return (++ticks&255)==0 && expired();};
    std::vector<u64> pool;
    std::unordered_set<u64> known;
    for(u64 v:available) {
        if(stop()) return results;
        if(v && v<=limit && !forbidden.count(v) && known.insert(v).second) pool.push_back(v);
    }
    if(pool.empty() || known.count(goal) || forbidden.count(goal)) return results;

    struct One {Step step;std::uint32_t relations;std::uint64_t rank;};
    std::unordered_map<u64,One> d1;
    d1.reserve(pool.size()*pool.size()*2);
    auto add=[&](int op,u64 a,u64 b) {
        u64 r;
        if(!elf::eval_op(op,a,b,limit,r) || known.count(r) || forbidden.count(r)) return;
        std::uint64_t rank=elf::splitmix64(seed ^ elf::splitmix64(a) ^
            (elf::splitmix64(b)<<1) ^ (std::uint64_t(op)<<57));
        auto [it,inserted]=d1.emplace(r,One{Step{op,a,b,r},1,rank});
        if(!inserted) {
            ++it->second.relations;
            if(rank<it->second.rank) {it->second.step={op,a,b,r};it->second.rank=rank;}
        }
    };
    // Each unordered operand pair contributes each legal relation once.
    // Every recorded value carries a real one-instruction construction from K.
    for(std::size_t i=0;i<pool.size();++i) {
        if(expired()) return results;
        for(std::size_t j=i;j<pool.size();++j) {
            if(stop()) return results;
            u64 a=std::min(pool[i],pool[j]),b=std::max(pool[i],pool[j]);
            add(1,a,b); add(3,a,b); add(2,b,a); add(4,b,a);
        }
    }
    struct Hot {u64 value;std::vector<std::pair<u64,u64>> residues;};
    std::vector<Hot> hot;
    for(const auto& [v,e]:d1) {
        if(stop()) return results;
        if(v>1 && e.relations>=2) hot.push_back({v,{}});
    }
    std::sort(hot.begin(),hot.end(),[](const Hot&a,const Hot&b){return a.value<b.value;});
    stats.hot_values+=hot.size();
    // Sorted residue lists make all signed offset matches exact without a
    // pool-size inner scan for every (outer task, hot helper) combination.
    for(auto& h:hot) {
        if(expired()) return results;
        h.residues.reserve(pool.size());
        for(u64 v:pool) {if(stop()) return results;h.residues.push_back({v%h.value,v});}
        std::sort(h.residues.begin(),h.residues.end());
    }
    struct Outer {u64 a,q,p,offset;int finish;};
    std::vector<Outer> outer;
    auto outer_add=[&](u64 a,u64 product,u64 offset,int finish) {
        if(product && product<=limit && product%a==0)
            outer.push_back({a,product/a,product,offset,finish});
    };
    // finish=0: T=P; 1: T=P+r0; 2: T=P-r0; 3: T=r0-P.
    for(u64 a:pool) {
        if(expired()) return results;
        if(a<2) continue;
        outer_add(a,goal,0,0);
        for(u64 r0:pool) {
            if(stop()) return results;
            if(goal>r0) outer_add(a,goal-r0,r0,1);
            if(r0<=limit-goal) outer_add(a,goal+r0,r0,2);
            if(r0>goal) outer_add(a,r0-goal,r0,3);
        }
    }
    stats.outer_tasks+=outer.size();
    std::set<std::vector<u64>> seen;
    auto offer=[&](const Outer& o,u64 b,u64 c,u64 product,u64 offset,int inner) {
        if(results.size()>=max_results || expired()) return;
        auto ci=d1.find(c);
        if(!known.count(c) && ci==d1.end()) return;
        std::vector<Step> raw{d1.at(b).step};
        if(!known.count(c) && c!=b) raw.push_back(ci->second.step);
        raw.push_back({3,b,c,product});
        if(inner==1) raw.push_back({1,product,offset,o.q});
        else if(inner==2) raw.push_back({2,product,offset,o.q});
        else if(inner==3) raw.push_back({2,offset,product,o.q});
        raw.push_back({3,o.a,o.q,o.p});
        if(o.finish==1) raw.push_back({1,o.p,o.offset,goal});
        else if(o.finish==2) raw.push_back({2,o.p,o.offset,goal});
        else if(o.finish==3) raw.push_back({2,o.offset,o.p,goal});

        std::unordered_set<u64> have=known;
        std::vector<Step> normalized;
        for(const Step&s:raw) {
            if(stop()) return;
            if(have.count(s.r)) continue;
            u64 r;
            if(forbidden.count(s.r) || !have.count(s.a) || !have.count(s.b) ||
               !elf::eval_op(s.op,s.a,s.b,limit,r) || r!=s.r) return;
            have.insert(r);normalized.push_back(s);
        }
        if(!have.count(goal)) return;
        // Reuse of existing intermediate values can make some supplied helper
        // constructions dead. Count only the exact goal construction.
        std::unordered_set<u64> needed{goal};
        std::vector<Step> clean;
        for(std::size_t i=normalized.size();i-- >0;) {
            if(stop()) return;
            const auto&s=normalized[i];
            if(needed.count(s.r)) {clean.push_back(s);needed.insert(s.a);needed.insert(s.b);}
        }
        if(!needed.count(b) || clean.empty() || int(clean.size())>max_ops) return;
        std::reverse(clean.begin(),clean.end());
        std::vector<u64> key;for(const auto&s:clean) key.push_back(s.r);
        std::sort(key.begin(),key.end());
        if(!seen.insert(key).second) return;
        // Replay again after dead-step removal, so the exported path itself is
        // checked, independently of the larger raw construction above.
        have=known;
        for(const Step&s:clean) {
            u64 r;
            if(stop()) return;
            if(!have.count(s.a)||!have.count(s.b)||!elf::eval_op(s.op,s.a,s.b,limit,r)||r!=s.r) return;
            have.insert(r);
        }
        if(!have.count(goal)) return;
        results.push_back(std::move(clean));++stats.candidates;
    };

    for(const Outer& o:outer) {
        if(expired()) break;
        for(const Hot& h:hot) {
            if(stop()) return results;
            ++stats.probes;
            const u64 b=h.value;
            auto probe=[&](u64 product,u64 offset,int inner) {
                if(product && product%b==0) offer(o,b,product/b,product,offset,inner);
            };
            probe(o.q,0,0);
            if(results.size()>=max_results) return results;
            u64 rem=o.q%b,negative=rem?b-rem:0;
            auto offsets=[&](u64 residue,bool plus) {
                auto it=std::lower_bound(h.residues.begin(),h.residues.end(),
                    std::pair<u64,u64>{residue,0});
                for(;it!=h.residues.end()&&it->first==residue;++it) {
                    if(stop()) return;
                    u64 r1=it->second;
                    if(plus) {
                        if(r1<=limit-o.q) probe(o.q+r1,r1,2);
                    } else {
                        if(o.q>r1) probe(o.q-r1,r1,1);
                        if(r1>o.q) probe(r1-o.q,r1,3);
                    }
                    if(results.size()>=max_results || timed_out) return;
                }
            };
            offsets(rem,false);
            if(results.size()>=max_results || timed_out) return results;
            offsets(negative,true);
            if(results.size()>=max_results || timed_out) return results;
        }
    }
    return results;
}
} // namespace crosshorner

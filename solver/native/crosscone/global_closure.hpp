#pragma once
#include "dag_kernel.hpp"
#include <set>

namespace crosscone {
using namespace elf;
struct ClosureStats {
    long long recipes = 0, attempts = 0, accepted = 0, removed = 0;
    bool deadline = false;
};
struct Recipe { int op, a, b, r; };

// Unlike the frozen outside-cone recipes in reverse_trunk_lns, this constructs
// every legal one-operation recipe over the current finite value universe.
// A grounded traversal from starts may re-derive ANY surviving node. Only
// target reachability matters; unreachable non-target values can disappear.
class GlobalClosure {
    const Dag& input;
    std::vector<Recipe> recipes;
    std::vector<std::vector<int>> uses;
    std::vector<char> target;
    double deadline;
public:
    bool complete = true;
    GlobalClosure(const Dag& dag, double until) : input(dag), uses(dag.N.size()),
            target(dag.N.size()), deadline(until) {
        for (u64 v : dag.P->targets) target[dag.idx.at(v)] = 1;
        std::set<std::array<int, 4>> seen;
        auto add = [&](int op, int a, int b, int r) {
            if (r < dag.ks || r == a || r == b) return;
            if ((op == 1 || op == 3) && a > b) std::swap(a,b);
            if (!seen.insert({op,a,b,r}).second) return;
            int k = recipes.size(); recipes.push_back({op,a,b,r});
            uses[a].push_back(k); if (b != a) uses[b].push_back(k);
        };
        // Original derivations first gives deterministic ties. No original
        // recipe is mandatory after this point.
        for (int i=dag.ks;i<(int)dag.N.size();++i) add(dag.N[i].op,dag.N[i].a,dag.N[i].b,i);
        Inv inverse[6];
        for (int r=dag.ks;r<(int)dag.N.size();++r) {
            if (monotonicSeconds() >= deadline) { complete=false; break; }
            for (int a=0;a<(int)dag.N.size();++a) {
                int n = inverses(dag.N[r].v,dag.N[a].v,dag.P->L,inverse);
                for(int j=0;j<n;++j) {
                    auto hit=dag.idx.find(inverse[j].w); if(hit==dag.idx.end())continue;
                    Step s=mk(inverse[j],dag.N[a].v,dag.N[r].v);
                    add(s.op,dag.idx.at(s.a),dag.idx.at(s.b),r);
                }
            }
        }
    }
    size_t recipeCount() const {return recipes.size();}
    bool derive(const std::vector<char>& alive, int banned, Dag& output, u64 recipeSeed=0) const {
        const int n=input.N.size();
        std::vector<char> ready(n,0),queued(n,0);
        std::vector<int> remaining(recipes.size()), chosen(n,-1), queue;
        std::vector<std::vector<int>> choices(n);
        using Priority=std::pair<double,int>;
        std::priority_queue<Priority,std::vector<Priority>,std::greater<Priority>> pending;
        for(size_t i=0;i<recipes.size();++i) remaining[i]=recipes[i].a==recipes[i].b?1:2;
        auto release=[&](int value) {
            for(int k:uses[value]) if(--remaining[k]==0) {
                const auto& r=recipes[k];
                if(r.r==banned || !alive[r.r] || ready[r.r])continue;
                choices[r.r].push_back(k);
                if(!queued[r.r]) {
                    queued[r.r]=1;double priority=input.N[r.r].pos;
                    if(recipeSeed)priority+=(splitmix64(input.N[r.r].v^recipeSeed)&65535)*(double(n)/65536.0);
                    pending.push({priority,r.r});
                }
            }
        };
        for(int i=0;i<input.ks;++i){ready[i]=1;queue.push_back(i);}
        for(int i=0;i<input.ks;++i)release(i);
        while(!pending.empty()) {
            int x=pending.top().second;pending.pop();if(ready[x])continue;
            if(choices[x].empty())return false;
            int selected=choices[x][0];
            if(recipeSeed)selected=choices[x][splitmix64(input.N[x].v+recipeSeed)%choices[x].size()];
            chosen[x]=selected;ready[x]=1;queue.push_back(x);release(x);
        }
        for(int i=0;i<n;++i)if(target[i]&&!ready[i])return false;
        std::vector<char> keep(n,0);std::vector<int> stack;
        for(int i=0;i<n;++i)if(target[i])stack.push_back(i);
        while(!stack.empty()) {
            int x=stack.back();stack.pop_back();if(keep[x])continue;keep[x]=1;
            if(x>=input.ks) {if(chosen[x]<0)return false;const auto&r=recipes[chosen[x]];stack.push_back(r.a);stack.push_back(r.b);}
        }
        for(int i=0;i<input.ks;++i)keep[i]=1;
        output=Dag{};output.P=input.P;output.ks=input.ks;
        std::vector<int> index(n,-1);
        for(int x:queue)if(keep[x]) {
            index[x]=output.N.size();
            if(x<input.ks) output.N.push_back({input.N[x].v,0,-1,-1,input.N[x].pos});
            else {const auto&r=recipes[chosen[x]];
                if(index[r.a]<0||index[r.b]<0)return false;
                output.N.push_back({input.N[x].v,r.op,index[r.a],index[r.b],input.N[x].pos});}
        }
        output.reindex();return output.valid()&&output.covers();
    }
    Dag prune(std::uint64_t seed, ClosureStats& stats) const {
        stats.recipes+=recipes.size();
        Dag current=input;
        std::vector<char> alive(input.N.size(),1);
        std::vector<int> order;
        for(int i=input.ks;i<(int)input.N.size();++i)if(!target[i])order.push_back(i);
        std::mt19937_64 rng(seed);std::shuffle(order.begin(),order.end(),rng);
        for(int pass=0;pass<2;++pass) {
            bool changed=false;
            for(int i:order)if(alive[i]) {
                if(monotonicSeconds()>=deadline){stats.deadline=true;return current;}
                ++stats.attempts;Dag next;
                if(!derive(alive,i,next))continue;
                if(next.count()>=current.count())continue;
                stats.removed+=current.count()-next.count();++stats.accepted;changed=true;
                current=std::move(next);
                for(int j=0;j<(int)alive.size();++j)alive[j]=current.idx.count(input.N[j].v);
            }
            if(!changed)break;
        }
        return current;
    }
};
}

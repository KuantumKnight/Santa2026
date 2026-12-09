// New cross-cone orchestration. Exact DAG/synthesis utilities are credited in
// provenance.json; global_closure.hpp is a new target-grounded closure phase.
#include <iostream>
#include <iomanip>
#include <set>
#include <stdexcept>
#include "local_synth.hpp"
#include "global_closure.hpp"
#include "hot_horner.hpp"
#if __has_include("d2_repair.hpp")
#include "d2_repair.hpp"
#define HAS_D2 1
#elif __has_include("../d2/d2_repair.hpp")
#include "../d2/d2_repair.hpp"
#define HAS_D2 1
#else
#define HAS_D2 0
#endif

struct Options {double time=5; u64 seed=1; int d2=0,minCut=2,maxCut=10,maxTies=8,maxTrials=100000;};
struct Counters {
    long long cones=0,trials=0,hot=0,local=0,localEqual=0,localNew=0;
    long long globalCalls=0,globalRemoved=0,unrelatedRemoved=0,crossWins=0;
    long long closureRecipes=0,closureAttempts=0,closureIncomplete=0;
    long long emissionAttempts=0,allocationFailures=0,shortGraphFailures=0;
    long long wins=0,ties=0,duplicates=0,d2Calls=0,d2Proposals=0,rebuildFailures=0;
    long long scheduleBudgetExhausted=0,stateSwitches=0,walkTrials=0,statesRetained=1,distinctStatesUsed=1;
    long long d2Values=0,d2Queries=0,d2Candidates=0,d2DeadlineHits=0,d2CapHits=0;
    long long d2Balanced=0,d2Finishing=0,d2Scaled=0,d2Bilinear=0;
    long long d2BalancedProbes=0,d2FinishingProbes=0,d2ScaledProbes=0,d2BilinearProbes=0;
    long long d2CallsBudget5=0,d2CallsBudget6=0,d2CandidateRejections=0;
    long long hornerCalls=0,hornerHot=0,hornerTasks=0,hornerProbes=0,hornerCandidates=0,hornerDeadlineHits=0;
    long long synthCalls=0,synthSuccesses=0;
    long long recipeScheduleTrials=0,recipeScheduleSuccesses=0;
};
struct Cone {int root;vector<char> removed,descendant;int count;};

static vector<Cone> catalogue(const Dag& dag,const Options& opt) {
    int n=dag.N.size();vector<int> refs(n);vector<char> target(n);
    for(u64 t:dag.P->targets)target[dag.idx.at(t)]=1;
    for(int i=dag.ks;i<n;++i){++refs[dag.N[i].a];if(dag.N[i].a!=dag.N[i].b)++refs[dag.N[i].b];}
    vector<Cone> out;
    for(int root=dag.ks;root<n;++root) {
        Cone c{root,vector<char>(n),vector<char>(n),0};auto left=refs;
        vector<int> q{root};c.removed[root]=1;
        for(size_t j=0;j<q.size();++j) {
            int x=q[j];++c.count;
            for(int a:{dag.N[x].a,dag.N[x].b}) {
                if(a<dag.ks|| (a==dag.N[x].b && a==dag.N[x].a))continue;
                if(--left[a]==0&&!target[a]&&!c.removed[a]){c.removed[a]=1;q.push_back(a);}
            }
            // Repeated operands are a single distinct consumer.
            if(dag.N[x].a==dag.N[x].b) {
                int a=dag.N[x].a;
                if(a>=dag.ks&&--left[a]==0&&!target[a]&&!c.removed[a]){c.removed[a]=1;q.push_back(a);}
            }
        }
        if(c.count<opt.minCut||c.count>opt.maxCut)continue;
        c.descendant[root]=1;
        for(int i=root+1;i<n;++i)c.descendant[i]=c.descendant[dag.N[i].a]||c.descendant[dag.N[i].b];
        out.push_back(std::move(c));
    }
    stable_sort(out.begin(),out.end(),[](const Cone&a,const Cone&b){return a.count>b.count;});
    return out;
}

static bool rebuild(const Dag& base,const Cone& cone,const vector<Step>& path,Dag& out) {
    struct R {u64 v;int op;u64 a,b;};vector<R> list;
    for(int i=0;i<(int)base.N.size();++i)if(!cone.removed[i]) {
        const auto&n=base.N[i];list.push_back({n.v,n.op,n.op?base.N[n.a].v:0,n.op?base.N[n.b].v:0});
    }
    unordered_set<u64> have;for(const auto&r:list)have.insert(r.v);
    for(const auto&s:path) {
        u64 v;
        if(!eval_op(s.op,s.a,s.b,base.P->L,v)||v!=s.r||!have.count(s.a)||!have.count(s.b))return false;
        if(have.count(s.r))continue;
        have.insert(s.r);list.push_back({s.r,s.op,s.a,s.b});
    }
    out=Dag{};out.P=base.P;out.ks=base.ks;
    for(const auto&r:list){out.idx.emplace(r.v,out.N.size());out.N.push_back({r.v,r.op,-1,-1,double(out.N.size())});}
    for(size_t i=0;i<list.size();++i)if(list[i].op) {
        auto a=out.idx.find(list[i].a),b=out.idx.find(list[i].b);if(a==out.idx.end()||b==out.idx.end())return false;
        out.N[i].a=a->second;out.N[i].b=b->second;
    }
    return out.covers()&&out.topo()&&out.clean()&&out.valid();
}

// D1 values with multiple distinct arithmetic relations have a concrete
// opportunity to change a second cone. Exact replay still decides acceptance.
static vector<Step> hotHelpers(const vector<u64>& pool,const unordered_set<u64>& banned,
                               u64 limit,u64 seed,double deadline) {
    struct Entry {Step first;int count;};unordered_map<u64,Entry> found;
    unordered_set<u64> have(pool.begin(),pool.end());
    auto add=[&](int op,u64 a,u64 b){u64 r;
        if(!eval_op(op,a,b,limit,r)||have.count(r)||banned.count(r))return;
        auto [it,ok]=found.emplace(r,Entry{{op,a,b,r},1});
        if(!ok&&(it->second.first.op!=op||it->second.first.a!=a||it->second.first.b!=b))++it->second.count;};
    for(size_t i=0;i<pool.size();++i) {
        if((i&7)==0&&secondsNow()>=deadline)break;
        for(size_t j=i;j<pool.size();++j) {
            u64 a=pool[i],b=pool[j];if(a>b)swap(a,b);
            add(1,a,b);add(3,a,b);add(2,a,b);add(4,a,b);
            if(a!=b){add(2,b,a);add(4,b,a);}
        }
    }
    vector<pair<int,Step>> entries;for(const auto&[v,e]:found)if(e.count>=2)entries.push_back({e.count,e.first});
    sort(entries.begin(),entries.end(),[&](const auto&a,const auto&b){
        if(a.first!=b.first)return a.first>b.first;
        return splitmix64(a.second.r^seed)<splitmix64(b.second.r^seed);});
    // Preserve high-support choices, but let a two-relation helper enter even
    // when hundreds of frequently related small values outrank it.
    if(entries.size()>32){mt19937_64 rng(seed^0x686f746469766572ULL);shuffle(entries.begin()+32,entries.end(),rng);}
    vector<Step> out;for(const auto&e:entries){out.push_back(e.second);if(out.size()==128)break;}return out;
}

static bool compileDag(const Dag& dag,int cap,u64 seed,double deadline,Program& output,Counters& stats) {
    if(secondsNow()>=deadline){++stats.scheduleBudgetExhausted;return false;}
    ++stats.emissionAttempts;bool ok=false;int attempted=0;
    for(int t=-1;t<10&&secondsNow()<deadline;++t) {
        Dag order=dag;if(t>=0&&!order.listSchedule(t))continue;Program p;
        ++attempted;
        bool success=order.emit(p);
        if(!success&&t<2)success=order.emitRemat(p,cap,0,seed,deadline);
        if(success&&(int)p.size()<=cap&&validateProgram(*dag.P,p)&&(!ok||p.size()<output.size())) {
            output=std::move(p);ok=true;if((int)output.size()==dag.count())break;
        }
    }
    if((!ok||((int)output.size()>=cap&&dag.count()<cap))&&secondsNow()<deadline) {
        RegisterRescueOptions o;o.maxMilliseconds=8;o.proposals=2000;o.deadlineSeconds=deadline;o.seed=seed;o.strictWin=dag.count()<cap;
        Program p;if(dag.rescueRegisters(p,cap,o)&&validateProgram(*dag.P,p)&&(!ok||p.size()<output.size())){output=std::move(p);ok=true;}
    }
    if(!attempted){++stats.scheduleBudgetExhausted;return false;}
    if(!ok)++stats.allocationFailures;
    if(dag.count()<cap&&(!ok||(int)output.size()>=cap))++stats.shortGraphFailures;
    return ok;
}

class Engine {
    const Puzzle& puzzle;Options opt;Dag original;double deadline;int bestCost;
    Program best;vector<Program> ties;vector<Dag> states;set<vector<u64>> visited,exported;Counters stats;
    void consider(const Dag& base,const Cone& cone,const vector<Step>& path,u64 seed) {
        if(secondsNow()>=deadline)return;
        Dag local;
        if(!rebuild(base,cone,path,local)){++stats.rebuildFailures;return;}
        if(local.count()>base.count())return;
        bool novel=false;for(const auto&n:local.N)if(!base.idx.count(n.v))novel=true;
        if(!novel)return;
        ++stats.local;++stats.localNew;
        bool equal=local.count()==base.count();stats.localEqual+=equal;
        ++stats.globalCalls;crosscone::ClosureStats cs;
        double closureEnd=min(deadline-0.01,secondsNow()+0.06);
        crosscone::GlobalClosure closure(local,closureEnd);stats.closureIncomplete+=!closure.complete;
        Dag final=closure.prune(seed,cs);stats.globalRemoved+=cs.removed;stats.closureRecipes+=cs.recipes;stats.closureAttempts+=cs.attempts;
        int unrelated=0;for(int i=base.ks;i<(int)base.N.size();++i)
            if(!cone.removed[i]&&!final.idx.count(base.N[i].v))++unrelated;
        stats.unrelatedRemoved+=unrelated;
        if(final.count()>bestCost)return;
        auto values=final.valueSet();if(visited.count(values)){++stats.duplicates;return;}
        Program p;bool compiled=compileDag(final,bestCost,seed,deadline,p,stats);
        if(!compiled&&secondsNow()<deadline) {
            vector<char> allowed(local.N.size());
            for(size_t i=0;i<local.N.size();++i)allowed[i]=final.idx.count(local.N[i].v);
            double scheduleEnd=min(deadline,secondsNow()+0.12);
            for(int attempt=0;attempt<12&&secondsNow()<scheduleEnd;++attempt) {
                ++stats.recipeScheduleTrials;Dag alternate;
                if(!closure.derive(allowed,-1,alternate,splitmix64(seed+attempt)))continue;
                Program candidate;
                if(compileDag(alternate,bestCost,seed+attempt,scheduleEnd,candidate,stats)) {
                    p=std::move(candidate);final=std::move(alternate);compiled=true;++stats.recipeScheduleSuccesses;break;
                }
            }
        }
        if(!compiled)return;
        values=final.valueSet();
        if((int)p.size()==final.count())visited.insert(values);
        if((int)p.size()<bestCost) {
            bestCost=p.size();best=p;ties.clear();states.clear();exported.clear();exported.insert(values);++stats.wins;
            if(equal&&unrelated>0)++stats.crossWins;
        }else if((int)p.size()==bestCost&&values!=original.valueSet()&&(int)ties.size()<opt.maxTies&&exported.insert(values).second) {
            ties.push_back(std::move(p));++stats.ties;
        }
        bool stateExists=false;for(const auto&s:states)if(s.valueSet()==values){stateExists=true;break;}
        if(!stateExists)states.push_back(std::move(final));
        if(states.size()>8)states.erase(states.begin());
        stats.statesRetained=max(stats.statesRetained,(long long)states.size());
    }
public:
    Engine(const Puzzle&p,Options o):puzzle(p),opt(o),deadline(secondsNow()+o.time),bestCost(p.prog.size()),best(p.prog){}
    bool run() {
        for(u64 value:puzzle.start)if(!value||value>puzzle.L)return false;
        for(u64 value:puzzle.targets)if(!value||value>puzzle.L)return false;
        if(!original.fromProgram(puzzle)||!original.valid())return false;
        if(original.count()==(int)puzzle.prog.size())visited.insert(original.valueSet());
        states.push_back(original);auto cones=catalogue(original,opt);stats.cones=cones.size();
        if(cones.empty())return true;
        // Same frozen first <=8 trials in both arms; start walking after four
        // trials if a valid new state exists. Subsequent cone catalogues use
        // verified equal-cost states with deterministic seeded selection.
        mt19937_64 selection(opt.seed);shuffle(cones.begin(),cones.end(),selection);
        auto lastValues=original.valueSet();set<vector<u64>> statesUsed{lastValues};
        for(int trial=0;trial<opt.maxTrials&&secondsNow()+0.015<deadline;++trial) {
            ++stats.trials;u64 trialSeed=splitmix64(opt.seed+trial);
            Dag base=original;Cone cone=cones[trial%cones.size()];
            if((trial>=min(8,(int)cones.size())||(trial>=4&&states.size()>1))&&!states.empty()) {
                ++stats.walkTrials;base=states[trialSeed%states.size()];auto active=catalogue(base,opt);
                if(active.empty())continue;cone=active[splitmix64(trialSeed)%active.size()];
                auto values=base.valueSet();statesUsed.insert(values);stats.distinctStatesUsed=statesUsed.size();
                if(values!=lastValues){++stats.stateSwitches;lastValues=std::move(values);}
            }
            vector<u64> pool;unordered_set<u64>banned;
            for(int i=0;i<(int)base.N.size();++i) {
                if(cone.removed[i]||cone.descendant[i])banned.insert(base.N[i].v);
                else pool.push_back(base.N[i].v);
            }
            u64 goal=base.N[cone.root].v;banned.erase(goal);
            if(cone.count>=3&&secondsNow()+0.02<deadline) {
                ++stats.hornerCalls;crosshorner::Stats hs;
                auto paths=crosshorner::find(pool,banned,goal,puzzle.L,cone.count,trialSeed,
                        min(deadline-0.01,secondsNow()+0.4),40,hs);
                stats.hornerHot+=hs.hot_values;stats.hornerTasks+=hs.outer_tasks;
                stats.hornerProbes+=hs.probes;stats.hornerCandidates+=hs.candidates;stats.hornerDeadlineHits+=hs.deadline_hits;
                for(const auto&path:paths)consider(base,cone,path,trialSeed);
            }
            if(secondsNow()+0.015>=deadline)break;
            double attemptEnd=min(deadline-0.01,secondsNow()+0.25);
            auto hot=hotHelpers(pool,banned,puzzle.L,trialSeed,min(attemptEnd,secondsNow()+0.012));stats.hot+=hot.size();
            vector<Step> prefix;vector<u64> available=pool;
            if(!hot.empty()&&trial%4!=3) {auto h=hot[(trial/cones.size())%hot.size()];prefix.push_back(h);available.push_back(h.r);}
            int budget=cone.count-(int)prefix.size();
            if(budget<1)continue;
            Synth synth(puzzle.L,min(attemptEnd,secondsNow()+0.025),banned,true);
            unordered_set<u64> preferred;if(!prefix.empty())preferred.insert(prefix[0].r);
            synth.setPool(available,preferred,96);vector<Step> path;
            ++stats.synthCalls;
            if(synth.find(goal,min(budget,4),path)>=0) {++stats.synthSuccesses;auto all=prefix;all.insert(all.end(),path.begin(),path.end());consider(base,cone,all,trialSeed);}
#if HAS_D2
            if(opt.d2&&cone.count>=5&&secondsNow()<attemptEnd&&secondsNow()<deadline) {
                ++stats.d2Calls;
                int d2Budget=min(cone.count,6);
                if(d2Budget==5)++stats.d2CallsBudget5;else ++stats.d2CallsBudget6;
                // D2 repairs the entire old cone; the independently chosen
                // generic hot prefix must not consume its five/six-op budget.
                crossd2::Index index(pool,banned,puzzle.L,trialSeed,attemptEnd);
                auto results=index.find(goal,d2Budget,8);stats.d2Proposals+=results.size();
                const auto&ds=index.stats();stats.d2Values+=ds.values;
                stats.d2Queries+=ds.balanced_probes+ds.finish_probes+ds.scaled_probes+ds.bilinear_probes;
                stats.d2Candidates+=ds.candidate_attempts;stats.d2DeadlineHits+=ds.deadline_hits;
                stats.d2CandidateRejections+=ds.candidate_rejections;
                stats.d2CapHits+=ds.value_cap_hits+ds.operation_cap_hits;
                stats.d2Balanced+=ds.balanced_hits;stats.d2Finishing+=ds.finish_hits;
                stats.d2Scaled+=ds.scaled_hits;stats.d2Bilinear+=ds.bilinear_hits;
                stats.d2BalancedProbes+=ds.balanced_probes;stats.d2FinishingProbes+=ds.finish_probes;
                stats.d2ScaledProbes+=ds.scaled_probes;stats.d2BilinearProbes+=ds.bilinear_probes;
                for(const auto&result:results) {vector<Step> all;for(const auto&s:result.steps)all.push_back({s.op,s.a,s.b,s.r});consider(base,cone,all,trialSeed);}
            }
#endif
        }
        if(bestCost<(int)puzzle.prog.size())writeResult(cout,'R',puzzle,best);
        for(const auto&p:ties)writeResult(cout,p.size()<puzzle.prog.size()?'R':'V',puzzle,p);
        return true;
    }
    const Counters& counters() const {return stats;}
    int cost() const {return bestCost;}
    void report(double elapsed) const {
        cerr<<"CROSSCONE_STATS {\"schema\":1,\"id\":"<<quoted(puzzle.id)<<",\"d2\":"<<opt.d2<<",\"seed_cost\":"<<puzzle.prog.size()<<",\"best_cost\":"<<bestCost;
#define FIELD(name,member) cerr<<",\"" name "\":"<<stats.member
        FIELD("cones",cones);FIELD("trials",trials);FIELD("hot_helpers",hot);FIELD("local_rebuilds",local);FIELD("local_equal",localEqual);
        FIELD("global_calls",globalCalls);FIELD("global_removed",globalRemoved);FIELD("unrelated_removed",unrelatedRemoved);FIELD("cross_cone_wins",crossWins);
        FIELD("closure_recipes",closureRecipes);FIELD("closure_attempts",closureAttempts);FIELD("closure_incomplete",closureIncomplete);
        FIELD("emission_attempts",emissionAttempts);FIELD("allocation_failures",allocationFailures);FIELD("short_graph_allocation_failures",shortGraphFailures);
        FIELD("wins",wins);FIELD("ties",ties);FIELD("duplicate_value_sets",duplicates);FIELD("d2_calls",d2Calls);FIELD("d2_proposals",d2Proposals);FIELD("rebuild_failures",rebuildFailures);
        FIELD("schedule_budget_exhausted",scheduleBudgetExhausted);FIELD("state_switches",stateSwitches);FIELD("walk_trials",walkTrials);FIELD("max_states_retained",statesRetained);
        FIELD("distinct_states_used",distinctStatesUsed);
        FIELD("d2_index_values",d2Values);FIELD("d2_query_probes",d2Queries);FIELD("d2_candidate_attempts",d2Candidates);FIELD("d2_deadline_hits",d2DeadlineHits);FIELD("d2_cap_hits",d2CapHits);
        FIELD("d2_balanced_hits",d2Balanced);FIELD("d2_finishing_hits",d2Finishing);FIELD("d2_scaled_hits",d2Scaled);FIELD("d2_bilinear_hits",d2Bilinear);
        FIELD("d2_balanced_probes",d2BalancedProbes);FIELD("d2_finishing_probes",d2FinishingProbes);FIELD("d2_scaled_probes",d2ScaledProbes);FIELD("d2_bilinear_probes",d2BilinearProbes);
        FIELD("d2_calls_by_budget5",d2CallsBudget5);FIELD("d2_calls_by_budget6",d2CallsBudget6);FIELD("d2_candidate_rejections",d2CandidateRejections);
        FIELD("horner_calls",hornerCalls);FIELD("horner_hot_values",hornerHot);FIELD("horner_outer_tasks",hornerTasks);FIELD("horner_probes",hornerProbes);FIELD("horner_candidates",hornerCandidates);FIELD("horner_deadline_hits",hornerDeadlineHits);
        FIELD("synth_calls",synthCalls);FIELD("synth_successes",synthSuccesses);
        FIELD("recipe_schedule_trials",recipeScheduleTrials);FIELD("recipe_schedule_successes",recipeScheduleSuccesses);
#undef FIELD
        cerr<<",\"elapsed_seconds\":"<<setprecision(9)<<elapsed<<"}\n";
    }
};

#ifndef CROSSCONE_NO_MAIN
int main(int argc,char**argv) {
    Options opt;
    try {
        for(int i=1;i<argc;++i){string arg=argv[i];if(arg=="--help"){cout<<"P input, R/V output; --time SECONDS --seed N --d2 0|1 --min-cut N --max-cut N --max-ties N --trials N\n";return 0;}
            if(i+1>=argc)throw invalid_argument("missing option value");
            string v=argv[++i];
            if(arg=="--time")opt.time=stod(v);else if(arg=="--seed")opt.seed=stoull(v);else if(arg=="--d2")opt.d2=stoi(v);
            else if(arg=="--min-cut")opt.minCut=stoi(v);else if(arg=="--max-cut")opt.maxCut=stoi(v);else if(arg=="--max-ties")opt.maxTies=stoi(v);
            else if(arg=="--trials")opt.maxTrials=stoi(v);else throw invalid_argument("unknown option "+arg);}
        if(!isfinite(opt.time)||opt.time<0||opt.minCut<1||opt.maxCut<opt.minCut||opt.maxCut>32||opt.maxTies<0||opt.maxTies>8||opt.maxTrials<0||(opt.d2!=0&&opt.d2!=1))throw invalid_argument("invalid limits");
        if(opt.d2&&!HAS_D2)throw invalid_argument("D2 header unavailable in this build");
    }catch(const exception&e){cerr<<"crosscone: "<<e.what()<<'\n';return 2;}
    ios::sync_with_stdio(false);Puzzle puzzle;
    while(true){cin>>ws;if(cin.eof())break;if(!readPuzzle(cin,puzzle)){cerr<<"malformed P input\n";return 2;}
        double start=secondsNow();Engine engine(puzzle,opt);if(!engine.run()){cerr<<"invalid input program\n";return 2;}engine.report(secondsNow()-start);}
}
#endif

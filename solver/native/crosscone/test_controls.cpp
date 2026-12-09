#define CROSSCONE_NO_MAIN
#include "crosscone.cpp"
#include <cassert>
#include <sstream>

int main() {
    // Equal-cost cone replacement introduces 10. Global closure then derives
    // unrelated target 30 as 10*3 and deletes helper 6, giving 4 -> 3.
    Puzzle p;p.id="crosscone-control";p.start={2,3,5,7};p.targets={17,30};p.L=1000;p.regs=48;
    p.prog={{{'+',2,3,4}},{{'+',4,2,5}},{{'+',1,1,6}},{{'*',6,2,7}}};
    assert(validateProgram(p,p.prog));Dag base;assert(base.fromProgram(p));assert(base.count()==4);
    Options options;auto cones=catalogue(base,options);Cone cone;
    bool found=false;for(const auto&c:cones)if(base.N[c.root].v==17){cone=c;found=true;}
    assert(found&&cone.count==2);
    double end=secondsNow()+10;
    crosscone::ClosureStats originalStats;crosscone::GlobalClosure originalClosure(base,end);
    assert(originalClosure.prune(1,originalStats).count()==4);
    Dag local;assert(rebuild(base,cone,{{1,3,7,10},{1,10,7,17}},local));assert(local.count()==4);
    crosscone::ClosureStats s;crosscone::GlobalClosure closure(local,end);Dag shortened=closure.prune(1,s);
    assert(shortened.count()==3&&!shortened.idx.count(6)&&shortened.idx.count(10));
    Counters stats;Program result;assert(compileDag(shortened,4,1,end,result,stats));
    assert(result.size()==3&&validateProgram(p,result));

    // Repeated operands consume a helper once in MFFC reference accounting.
    Puzzle q;q.id="repeat";q.start={3};q.targets={12};q.L=100;q.regs=48;
    q.prog={{{'+',0,0,1}},{{'+',1,1,2}}};Dag repeated;assert(repeated.fromProgram(q));
    auto rc=catalogue(repeated,options);assert(rc.size()==1&&rc[0].count==2);

    // Legal exact division is retained; an inexact trailing instruction fails.
    Puzzle d;d.id="division";d.start={6,3};d.targets={2};d.L=100;d.regs=48;
    d.prog={{{'/',0,1,2}}};assert(validateProgram(d,d.prog));
    auto bad=d.prog;bad.push_back({'/',1,2,3});assert(!validateProgram(d,bad));
    u64 v=0;assert(!eval_op(3,1000000000000000000ULL,1000000000000000000ULL,1000000000000000000ULL,v));

    // A mutually supporting arithmetic cycle cannot create grounded values.
    Puzzle cyc;cyc.id="cycle";cyc.start={2};cyc.targets={5};cyc.L=100;cyc.regs=48;
    Dag cycle;cycle.P=&cyc;cycle.ks=1;cycle.N={{2,0,-1,-1,0},{3,2,2,0,1},{5,1,1,0,2}};cycle.reindex();
    crosscone::GlobalClosure cycles(cycle,end);Dag impossible;assert(!cycles.derive({1,1,1},-1,impossible));

    // A valid 2-register baseline can need recomputation. A shorter arithmetic
    // DAG is not silently counted as an emitted improvement.
    Puzzle pressure;pressure.id="pressure";pressure.start={2,3};pressure.targets={5,6};pressure.L=100;pressure.regs=2;
    pressure.prog={{{'*',0,1,1}},{{'/',1,0,1}},{{'+',0,1,0}}};
    assert(validateProgram(pressure,pressure.prog));Dag tight;assert(tight.fromProgram(pressure));assert(tight.count()==2);
    Program emitted;Counters pressureStats;
    bool allocated=compileDag(tight,3,1,secondsNow()+1,emitted,pressureStats);
    assert(!allocated||emitted.size()>=3);assert(pressureStats.shortGraphFailures==1);
    Counters expiredStats;Program expiredOutput;
    assert(!compileDag(tight,3,1,secondsNow()-1,expiredOutput,expiredStats));
    assert(expiredStats.scheduleBudgetExhausted==1&&expiredStats.allocationFailures==0&&expiredStats.shortGraphFailures==0);
    Puzzle walk=p;walk.id="neutral-walk";walk.targets={17};walk.prog.resize(2);
    Options wo;wo.time=1;wo.maxTrials=64;wo.seed=19;wo.minCut=2;
    Engine walker(walk,wo);ostringstream sink;auto previous=cout.rdbuf(sink.rdbuf());
    bool walked=walker.run();cout.rdbuf(previous);assert(walked&&walker.cost()==2);
    assert(walker.counters().ties>0&&walker.counters().stateSwitches>0&&walker.counters().distinctStatesUsed>1);
    cout<<"Active neutral walk: "<<walker.counters().ties<<" ties, "<<walker.counters().stateSwitches<<" switches, "<<walker.counters().distinctStatesUsed<<" used states\n";
#if HAS_D2
    // Same default D2 adapter and quarter-second window used by the engine.
    vector<u64> anchors{11,13,17,19,23,29};
    crossd2::Index index(anchors,{},1000000,19,secondsNow()+0.25);
    auto repairs=index.find(74560,5,8);assert(!repairs.empty());
    Puzzle join;join.id="d2-adapter";join.start=anchors;join.targets={74560};join.L=1000000;join.regs=48;
    Dag starts;starts.P=&join;starts.ks=anchors.size();
    for(auto x:anchors)starts.N.push_back({x,0,-1,-1,0});starts.reindex();
    Cone empty{0,vector<char>(anchors.size(),0),vector<char>(anchors.size(),0),0};
    vector<Step> steps;for(const auto&x:repairs.front().steps)steps.push_back({x.op,x.a,x.b,x.r});
    Dag joined;assert(rebuild(starts,empty,steps,joined));Program joinedProgram;Counters joinedStats;
    assert(compileDag(joined,5,1,secondsNow()+1,joinedProgram,joinedStats)&&validateProgram(join,joinedProgram));
    cout<<"D2 adapter: "<<repairs.size()<<" results, "<<index.stats().values<<" indexed values, "
        <<index.stats().balanced_probes+index.stats().finish_probes+index.stats().scaled_probes+index.stats().bilinear_probes<<" query probes\n";
#endif
    cout<<"PASS cross-cone 4->3; original closure 4; repeated operands; exact division; cycles; register-pressure rejection\n";
}

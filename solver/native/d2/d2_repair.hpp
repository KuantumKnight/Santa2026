#pragma once
// CPU-only bounded D2 repair. Original implementation; no external source copied.
// D2 means at most two NEW instructions, not two levels with an unbounded tree.
// New coverage: D2 op D2; (D2 op D2) op K; D2*K +/- D2;
// and (D1*D1) +/- D2. All returned recipes are independently replayed here.
#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <limits>
#include <map>
#include <set>
#include <tuple>
#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

namespace crossd2 {
using U = std::uint64_t;
struct Step { int op=0; U a=0,b=0,r=0; };
struct Result { std::vector<Step> steps; int channel=0; };
inline double now_seconds() {
    return std::chrono::duration<double>(std::chrono::steady_clock::now().time_since_epoch()).count();
}
inline U mix(U x) { x+=0x9e3779b97f4a7c15ULL; x=(x^(x>>30))*0xbf58476d1ce4e5b9ULL; x=(x^(x>>27))*0x94d049bb133111ebULL; return x^(x>>31); }
inline bool evaluate(int op,U a,U b,U limit,U& r) {
    if (!a || !b || a>limit || b>limit) return false;
    switch(op) {
      case 1: if (a>limit-b) return false; r=a+b; break;
      case 2: if (a<=b) return false; r=a-b; break;
      case 3: if (a>limit/b) return false; r=a*b; break;
      case 4: if (a%b) return false; r=a/b; break;
      default:return false;
    }
    return r>0 && r<=limit;
}
inline Step canonical(Step s) { if ((s.op==1||s.op==3)&&s.a>s.b) std::swap(s.a,s.b); return s; }
inline bool same(const Step& a,const Step& b) { return std::tie(a.op,a.a,a.b,a.r)==std::tie(b.op,b.a,b.b,b.r); }
struct Options {
    std::size_t max_anchors=512;
    std::size_t max_values=262144;
    std::size_t max_d1_values=65536;
    std::size_t d1_expansion_values=4096;
    std::size_t alternatives=3; // hard upper bound 3 per numeric value
    std::uint64_t max_build_operations=4000000;
    std::uint64_t max_query_probes=3000000;
    std::uint64_t max_candidate_attempts=20000;
    std::size_t finish_queries=18;
    std::size_t scaled_anchors=16;
    std::size_t bilinear_d1_values=384;
    double build_fraction=0.45; // reserve the remainder for find()
    bool balanced=true, finishing=true, scaled_residual=true, bilinear_residual=true;
};
struct Stats {
    std::uint64_t input_anchors=0,anchors=0,anchors_truncated=0;
    std::uint64_t d1_operations=0,d1_values=0,d1_recipes=0,d2_operations=0,d2_values=0,d2_recipes=0;
    std::uint64_t d1_expansion_values=0,values=0,alternatives_kept=0,alternatives_dropped=0;
    std::uint64_t forbidden_rejections=0,value_cap_hits=0,operation_cap_hits=0,deadline_hits=0;
    std::uint64_t balanced_probes=0,finish_probes=0,scaled_probes=0,bilinear_probes=0;
    std::uint64_t balanced_hits=0,finish_hits=0,scaled_hits=0,bilinear_hits=0;
    std::uint64_t finish_queries=0,candidate_attempts=0,candidate_rejections=0,duplicate_results=0,results=0;
};
class Index {
    struct Recipe { std::array<Step,2> steps{}; unsigned char size=0; };
    struct Entry { U value=0; std::vector<Recipe> recipes; };
    struct Source { U value=0; std::vector<Recipe> recipes; };
    struct Finish { U middle=0; Step last; };
    using Key=std::vector<std::tuple<U,int,U,U>>;
    U limit_,seed_;
    double deadline_,build_deadline_;
    Options options_;
    Stats stats_;
    std::vector<U> anchors_;
    std::unordered_set<U> available_,forbidden_;
    std::vector<Entry> entries_;
    std::unordered_map<U,std::size_t> positions_;
    std::vector<Source> d1_sources_;
    std::vector<std::size_t> d2_order_;
    std::uint64_t query_used_=0,query_stop_=0,attempt_start_=0,attempt_stop_=0,query_checks_=0;
    double phase_deadline_=0;
    bool phase_expired_=false;
    std::map<Key,Result> results_;
    U goal_=0;
    int max_ops_=0;
    std::size_t result_limit_=0;

    bool clock_expired(double deadline) {
        if (now_seconds()<deadline) return false;
        ++stats_.deadline_hits; return true;
    }
    bool build_allowed() {
        const auto n=stats_.d1_operations+stats_.d2_operations;
        if (n>=options_.max_build_operations) { ++stats_.operation_cap_hits; return false; }
        return (n&255)!=0 || !clock_expired(build_deadline_);
    }
    bool query_allowed() {
        if (phase_expired_ || query_used_>=query_stop_ || stats_.candidate_attempts>=attempt_stop_) return false;
        if ((++query_checks_&255)==0 && clock_expired(phase_deadline_)) { phase_expired_=true; return false; }
        return true;
    }
    static U recipe_hash(const Recipe& r) {
        U h=r.size; for(unsigned i=0;i<r.size;++i) { const auto&s=r.steps[i]; h=mix(h^s.r^mix(s.a)^mix(s.b)^(U)s.op); } return h;
    }
    static bool recipe_equal(const Recipe&a,const Recipe&b) {
        if(a.size!=b.size)return false;
        for(unsigned i=0;i<a.size;++i)if(!same(a.steps[i],b.steps[i]))return false;
        return true;
    }
    // Interleave exponent bands before the seeded remainder. A hard cap does
    // not accidentally retain only the numerically smallest values.
    template<class T,class Value> void diversify(std::vector<T>& v,Value value,std::size_t cap,U salt) const {
        std::sort(v.begin(),v.end(),[&](const T&a,const T&b){U x=value(a),y=value(b);return std::make_pair(mix(x^seed_^salt),x)<std::make_pair(mix(y^seed_^salt),y);});
        std::array<bool,64> used{}; std::vector<T> first,rest; first.reserve(64); rest.reserve(v.size());
        for(const auto&x:v){U n=value(x);unsigned band=n?63u-(unsigned)__builtin_clzll(n):0;if(!used[band]){used[band]=true;first.push_back(x);}else rest.push_back(x);}
        first.insert(first.end(),rest.begin(),rest.end());if(first.size()>cap)first.resize(cap);v.swap(first);
    }
    bool insert(U value,const Recipe& recipe,bool d1) {
        if(!value||value>limit_||available_.count(value))return false;
        if(forbidden_.count(value)){++stats_.forbidden_rejections;return false;}
        auto it=positions_.find(value);
        if(it==positions_.end()){
            if(entries_.size()>=options_.max_values || (d1&&stats_.d1_values>=options_.max_d1_values)){++stats_.value_cap_hits;return false;}
            positions_.emplace(value,entries_.size());entries_.push_back({value,{recipe}});
            if(d1){++stats_.d1_values;++stats_.d1_recipes;}else{++stats_.d2_values;++stats_.d2_recipes;}
            return true;
        }
        auto& recipes=entries_[it->second].recipes;
        for(const auto&r:recipes)if(recipe_equal(r,recipe))return false;
        const auto rank=[&](const Recipe&r){return std::make_pair(r.size,mix(recipe_hash(r)^seed_));};
        if(recipes.size()<options_.alternatives){recipes.push_back(recipe);++stats_.alternatives_kept;if(d1)++stats_.d1_recipes;else ++stats_.d2_recipes;}
        else {
            auto worst=std::max_element(recipes.begin(),recipes.end(),[&](const Recipe&a,const Recipe&b){return rank(a)<rank(b);});
            if(rank(recipe)<rank(*worst)){*worst=recipe;++stats_.alternatives_kept;}else ++stats_.alternatives_dropped;
        }
        return false;
    }
    template<class F> void arithmetic(U a,U b,F fn) {
        const std::array<Step,6> ops{{{1,a,b,0},{2,a,b,0},{2,b,a,0},{3,a,b,0},{4,a,b,0},{4,b,a,0}}};
        for(auto op:ops){U r;if(evaluate(op.op,op.a,op.b,limit_,r)){op.r=r;fn(canonical(op));}}
    }
    // Given known x and result t, enumerate y with x op y=t, including both
    // subtraction/division orientations. The returned step is exact checked.
    template<class F> void inverse(U t,U x,F fn) const {
        if(!t||!x||t>limit_||x>limit_)return;
        auto emit=[&](int op,U a,U b){U r;if(evaluate(op,a,b,limit_,r)&&r==t)fn(canonical(Step{op,a,b,r}),a==x?b:a);};
        if(t>x)emit(1,x,t-x);
        if(t<=limit_-x)emit(2,t+x,x);
        if(x>t)emit(2,x,x-t);
        if(t%x==0)emit(3,x,t/x);
        if(t<=limit_/x)emit(4,t*x,x);
        if(x%t==0)emit(4,x,x/t);
    }
    const Entry* lookup(U value) const {auto it=positions_.find(value);return it==positions_.end()?nullptr:&entries_[it->second];}
    void construct(const Recipe&a,const Recipe&b,const std::vector<Step>& after,int channel,const Step* between=nullptr) {
        if(stats_.candidate_attempts>=attempt_stop_)return;
        ++stats_.candidate_attempts;
        std::vector<Step> raw;raw.reserve(8);for(unsigned i=0;i<a.size;++i)raw.push_back(a.steps[i]);
        if(between)raw.push_back(*between);
        for(unsigned i=0;i<b.size;++i)raw.push_back(b.steps[i]);
        raw.insert(raw.end(),after.begin(),after.end());
        std::unordered_set<U> known=available_;Result result;result.channel=channel;
        for(std::size_t i=0;i<raw.size();++i){auto step=canonical(raw[i]);
            if(known.count(step.r))continue;
            if((forbidden_.count(step.r)&&step.r!=goal_) || (step.r==goal_&&i+1!=raw.size()) || !known.count(step.a)||!known.count(step.b)) {++stats_.candidate_rejections;return;}
            U value;if(!evaluate(step.op,step.a,step.b,limit_,value)||value!=step.r){++stats_.candidate_rejections;return;}
            known.insert(value);result.steps.push_back(step);
            if((int)result.steps.size()>max_ops_){++stats_.candidate_rejections;return;}
        }
        if(!known.count(goal_)||(!result.steps.empty()&&result.steps.back().r!=goal_)){++stats_.candidate_rejections;return;}
        Key key;for(const auto&s:result.steps)key.emplace_back(s.r,s.op,s.a,s.b);std::sort(key.begin(),key.end());
        if(!results_.emplace(key,result).second){++stats_.duplicate_results;return;}
        // Bound retained candidates while allowing later structurally distinct
        // equal-cost recipes to replace earlier ones deterministically.
        if(results_.size()>std::max<std::size_t>(16,result_limit_*4)){
            auto worst=results_.begin();auto rank=[&](const auto& item){U h=seed_;for(const auto&k:item.first)h=mix(h^std::get<0>(k)^std::get<2>(k)^mix(std::get<3>(k))^(U)std::get<1>(k));return std::make_pair(item.second.steps.size(),h);};
            for(auto it=results_.begin();it!=results_.end();++it)if(rank(*worst)<rank(*it))worst=it;
            results_.erase(worst);
        }
    }
    void pair_hit(const Entry&a,const Entry&b,const Step&join,const Step*finish,int channel) {
        for(const auto&ra:a.recipes){if(ra.size!=2)continue;for(const auto&rb:b.recipes){if(rb.size!=2)continue;
            std::vector<Step> after{join};if(finish)after.push_back(*finish);construct(ra,rb,after,channel);
        }}
    }
    void balanced_query(U middle,const Step* finish,int channel,std::size_t index) {
        const auto&a=entries_[d2_order_[index]];
        inverse(middle,a.value,[&](const Step&join,U b){if(!query_allowed())return;++query_used_;
            if(channel==5)++stats_.balanced_probes;else ++stats_.finish_probes;
            const auto*other=lookup(b);if(!other)return;
            bool d2=false;for(const auto&r:other->recipes)d2|=r.size==2;if(!d2)return;
            if(channel==5)++stats_.balanced_hits;else ++stats_.finish_hits;pair_hit(a,*other,join,finish,channel);
        });
    }
    std::vector<Finish> finish_targets(U goal) const {
        std::vector<Finish> result;std::set<std::tuple<U,int,U,U>> seen;
        for(U k:anchors_)inverse(goal,k,[&](const Step&op,U middle){if(middle==goal||forbidden_.count(middle)||available_.count(middle))return;
            auto key=std::make_tuple(middle,op.op,op.a,op.b);if(seen.insert(key).second)result.push_back({middle,op});});
        diversify(result,[](const Finish&f){return f.middle;},options_.finish_queries,0xf15bULL);return result;
    }
    void scaled_query(U goal,U k,const Entry&a) {
        U product;if(!evaluate(3,a.value,k,limit_,product)||forbidden_.count(product)||product==goal)return;
        Step mul=canonical({3,a.value,k,product});
        std::array<Step,3> joins{};unsigned n=0;
        if(goal>product)joins[n++]={1,product,goal-product,goal};
        if(product>goal)joins[n++]={2,product,product-goal,goal};
        if(goal<=limit_-product)joins[n++]={2,goal+product,product,goal};
        for(unsigned i=0;i<n&&query_allowed();++i){++query_used_;++stats_.scaled_probes;auto join=canonical(joins[i]);U residual=join.a==product?join.b:join.a;
            const auto*b=lookup(residual);if(!b)continue;++stats_.scaled_hits;
            for(const auto&ra:a.recipes)if(ra.size==2)for(const auto&rb:b->recipes)if(rb.size==2)construct(ra,rb,{join},7,&mul);
        }
    }
    void bilinear_query(U goal,const Source&a,const Source&b) {
        U product;if(!evaluate(3,a.value,b.value,limit_,product)||forbidden_.count(product)||product==goal)return;
        std::array<Step,3> joins{};unsigned n=0;
        if(goal>product)joins[n++]={1,product,goal-product,goal};
        if(product>goal)joins[n++]={2,product,product-goal,goal};
        if(goal<=limit_-product)joins[n++]={2,goal+product,product,goal};
        for(unsigned i=0;i<n&&query_allowed();++i){++query_used_;++stats_.bilinear_probes;auto join=canonical(joins[i]);U residual=join.a==product?join.b:join.a;const auto*r=lookup(residual);if(!r)continue;++stats_.bilinear_hits;
            for(const auto&ra:a.recipes)for(const auto&rb:b.recipes)for(const auto&rr:r->recipes)if(rr.size==2){
                // construct accepts two <=2-step branches. Concatenate the two
                // D1 helpers into the first branch; product is a separate step.
                Recipe pair;pair.size=2;pair.steps[0]=ra.steps[0];pair.steps[1]=rb.steps[0];
                Step mul=canonical({3,a.value,b.value,product});construct(pair,rr,{join},8,&mul);
            }
        }
    }
public:
    Index(const std::vector<U>&available,const std::unordered_set<U>&forbidden,U limit,U seed,double deadline_seconds,const Options&options=Options())
      :limit_(limit),seed_(seed),deadline_(deadline_seconds),options_(options),forbidden_(forbidden) {
        options_.alternatives=std::max<std::size_t>(1,std::min<std::size_t>(3,options_.alternatives));
        options_.max_values=std::min<std::size_t>(options_.max_values,2000000);
        options_.max_d1_values=std::min(options_.max_d1_values,options_.max_values);
        stats_.input_anchors=available.size();
        if(!limit_||!std::isfinite(deadline_)||clock_expired(deadline_))return;
        build_deadline_=now_seconds()+std::max(0.0,std::min(0.9,options_.build_fraction))*(deadline_-now_seconds());
        for(U v:available)if(v&&v<=limit_&&!forbidden_.count(v))anchors_.push_back(v);
        std::sort(anchors_.begin(),anchors_.end());anchors_.erase(std::unique(anchors_.begin(),anchors_.end()),anchors_.end());
        const auto unique=anchors_.size();diversify(anchors_,[](U v){return v;},options_.max_anchors,0xa11ULL);stats_.anchors=anchors_.size();stats_.anchors_truncated=unique-anchors_.size();
        available_.insert(anchors_.begin(),anchors_.end());entries_.reserve(options_.max_values);positions_.reserve(options_.max_values);
        const std::size_t n=anchors_.size();bool stop=false;
        for(std::size_t gap=0;gap<n&&!stop;++gap)for(std::size_t i=0;i<n;++i){std::size_t j=(i+gap)%n;if(i>j)continue;if(!build_allowed()){stop=true;break;}
            stats_.d1_operations+=6;arithmetic(anchors_[i],anchors_[j],[&](const Step&s){Recipe r;r.size=1;r.steps[0]=s;insert(s.r,r,true);});
        }
        for(const auto&e:entries_){Source s;s.value=e.value;for(const auto&r:e.recipes)if(r.size==1)s.recipes.push_back(r);if(!s.recipes.empty())d1_sources_.push_back(std::move(s));}
        diversify(d1_sources_,[](const Source&s){return s.value;},options_.d1_expansion_values,0xd11ULL);stats_.d1_expansion_values=d1_sources_.size();
        stop=false;
        for(std::size_t round=0;round<=n&&!stop;++round)for(const auto&s:d1_sources_){
            if(!build_allowed()||entries_.size()>=options_.max_values){if(entries_.size()>=options_.max_values)++stats_.value_cap_hits;stop=true;break;}
            U p=round==n?s.value:anchors_[(round+(mix(s.value^seed_)%n))%n];
            stats_.d2_operations+=6;arithmetic(s.value,p,[&](const Step&op){if(op.r==s.value)return;for(const auto&r1:s.recipes){Recipe r;r.size=2;r.steps[0]=r1.steps[0];r.steps[1]=op;insert(op.r,r,false);}});
        }
        for(std::size_t i=0;i<entries_.size();++i){for(const auto&r:entries_[i].recipes)if(r.size==2){d2_order_.push_back(i);break;}}
        // Linear-time seeded shuffle avoids spending the query reservation on
        // sorting the much larger D2 bank. Build order already spans anchors.
        U state=mix(seed_^0xd22ULL);
        for(std::size_t i=d2_order_.size();i>1;--i){state=mix(state);std::swap(d2_order_[i-1],d2_order_[state%i]);}
        stats_.values=entries_.size();
    }
    const Stats& stats() const {return stats_;}
    const Options& options() const {return options_;}
    std::vector<Result> find(U goal,int max_ops,std::size_t max_results=8) {
        goal_=goal;max_ops_=max_ops;result_limit_=std::min<std::size_t>(max_results,256);results_.clear();query_used_=0;attempt_start_=stats_.candidate_attempts;
        if(!goal||goal>limit_||max_ops<1||!result_limit_||d2_order_.empty()||clock_expired(deadline_))return {};
        // Separate channel slices prevent a dense five-op query from consuming
        // every six-op opportunity. Limits count actual hash-lookup probes.
        unsigned channels=unsigned(options_.balanced)+unsigned(options_.finishing&&max_ops>=3)+unsigned(options_.scaled_residual&&max_ops>=3)+unsigned(options_.bilinear_residual&&max_ops>=3);
        if(!channels)return {};
        auto slice=options_.max_query_probes/channels;
        unsigned remaining_channels=channels;
        auto begin_phase=[&](){
            double now=now_seconds();
            phase_deadline_=now+std::max(0.0,deadline_-now)/remaining_channels;
            auto remaining_attempts=options_.max_candidate_attempts-(stats_.candidate_attempts-attempt_start_);
            attempt_stop_=stats_.candidate_attempts+remaining_attempts/remaining_channels;
            --remaining_channels;phase_expired_=false;query_checks_=255;
            query_stop_=std::min(options_.max_query_probes,query_used_+slice);
        };
        if(options_.balanced){begin_phase();for(std::size_t i=0;i<d2_order_.size()&&query_allowed();++i)balanced_query(goal,nullptr,5,i);}
        if(options_.finishing&&max_ops>=3){begin_phase();auto finish=finish_targets(goal);stats_.finish_queries+=finish.size();
            // Round-robin target queries, each over a different rotated value order.
            for(std::size_t i=0;i<d2_order_.size()&&query_allowed();++i)for(std::size_t q=0;q<finish.size()&&query_allowed();++q){std::size_t j=(i+mix(finish[q].middle^seed_)%d2_order_.size())%d2_order_.size();balanced_query(finish[q].middle,&finish[q].last,6,j);}
        }
        if(options_.scaled_residual&&max_ops>=3){begin_phase();auto factors=anchors_;diversify(factors,[](U v){return v;},options_.scaled_anchors,0x5ca1ULL);
            for(std::size_t i=0;i<d2_order_.size()&&query_allowed();++i)for(U k:factors){if(!query_allowed())break;scaled_query(goal,k,entries_[d2_order_[(i+mix(k^seed_)%d2_order_.size())%d2_order_.size()]]);}
        }
        if(options_.bilinear_residual&&max_ops>=3){begin_phase();auto sources=d1_sources_;diversify(sources,[](const Source&s){return s.value;},options_.bilinear_d1_values,0xb111ULL);query_stop_=options_.max_query_probes;
            for(std::size_t gap=0;gap<sources.size()&&query_allowed();++gap)for(std::size_t i=0;i<sources.size()&&query_allowed();++i){std::size_t j=(i+gap)%sources.size();if(i<=j)bilinear_query(goal,sources[i],sources[j]);}
        }
        std::vector<Result> out;for(auto&item:results_)out.push_back(std::move(item.second));
        std::sort(out.begin(),out.end(),[&](const Result&a,const Result&b){auto h=[&](const Result&r){U v=seed_;for(const auto&s:r.steps)v=mix(v^s.r^mix(s.a)^s.b^(U)s.op);return v;};return std::make_pair(a.steps.size(),h(a))<std::make_pair(b.steps.size(),h(b));});
        if(out.size()>result_limit_)out.resize(result_limit_);
        stats_.results+=out.size();return out;
    }
};
} // namespace crossd2

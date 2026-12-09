#include "d2_repair.hpp"
#include <cassert>
#include <iostream>
using namespace crossd2;
static void verify(const std::vector<U>& anchors,const std::unordered_set<U>& forbidden,U limit,U goal,int cap,const Result&r){
 std::unordered_set<U> known(anchors.begin(),anchors.end());assert((int)r.steps.size()<=cap);
 for(std::size_t i=0;i<r.steps.size();++i){const auto&s=r.steps[i];assert(known.count(s.a)&&known.count(s.b));assert(!forbidden.count(s.r)||(s.r==goal&&i+1==r.steps.size()));U v=0;assert(evaluate(s.op,s.a,s.b,limit,v)&&v==s.r);assert(!known.count(v));known.insert(v);}assert(known.count(goal));
}
static Options full(){Options o;o.max_values=100000;o.max_d1_values=10000;o.d1_expansion_values=10000;o.max_build_operations=2000000;o.max_query_probes=10000000;o.max_candidate_attempts=100000;o.finish_queries=1000;o.scaled_anchors=100;o.bilinear_d1_values=1000;o.build_fraction=.5;return o;}
int main(){
 {U r;assert(!evaluate(4,8,3,100,r));assert(!evaluate(2,5,5,100,r));assert(!evaluate(3,1000000000000000000ULL,2,1000000000000000000ULL,r));assert(evaluate(4,42,7,100,r)&&r==6);}
 std::vector<U>a{11,13,17,19,23,29};
 {auto o=full();o.finishing=o.scaled_residual=o.bilinear_residual=false;Index x(a,{74560},1000000,19,now_seconds()+3,o);auto rs=x.find(74560,5,64);assert(!rs.empty());assert(rs.front().steps.size()==5);for(auto&r:rs)verify(a,{74560},1000000,74560,5,r);std::cout<<"balanced "<<rs.size()<<"\n";}
 {auto o=full();o.balanced=o.scaled_residual=o.bilinear_residual=false;Index x(a,{74549},1000000,19,now_seconds()+3,o);auto rs=x.find(74549,6,64);assert(!rs.empty());for(auto&r:rs){assert(r.channel==6);verify(a,{74549},1000000,74549,6,r);}std::cout<<"finishing "<<rs.size()<<"\n";}
 {auto o=full();o.balanced=o.finishing=o.bilinear_residual=false;Index x(a,{5106},1000000,19,now_seconds()+3,o);auto rs=x.find(5106,6,64);assert(!rs.empty());for(auto&r:rs){assert(r.channel==7);verify(a,{5106},1000000,5106,6,r);}std::cout<<"scaled_residual "<<rs.size()<<"\n";}
 {auto o=full();o.balanced=o.finishing=o.scaled_residual=false;Index x(a,{},1000000,19,now_seconds()+3,o); // (11*13)*(19*23) + ((17+29)*29)
  U goal=143*437+46*29;auto rs=x.find(goal,6,64);assert(!rs.empty());for(auto&r:rs){assert(r.channel==8);verify(a,{},1000000,goal,6,r);}std::cout<<"bilinear_residual "<<rs.size()<<"\n";}
 {auto o=full();o.finishing=o.scaled_residual=o.bilinear_residual=false;std::vector<U>b{11,13,17,19};Index x(b,{816},1000000,9,now_seconds()+3,o);auto rs=x.find(816,3,64);assert(!rs.empty());for(auto&r:rs)verify(b,{816},1000000,816,3,r);assert(rs.front().steps.size()<=3);std::cout<<"shared_square_or_double "<<rs.size()<<"\n";}
 {auto o=full();o.max_values=32;o.max_d1_values=16;o.max_build_operations=100;o.max_query_probes=100;Index x(a,{160,74560},1000000,2,now_seconds()+1,o);assert(x.stats().values<=32);for(auto&r:x.find(74560,6,8))verify(a,{160,74560},1000000,74560,6,r);Index expired(a,{},1000000,2,now_seconds()-1,o);assert(expired.find(74560,6).empty());std::cout<<"caps_deadline_ok\n";}
 {auto o=full();o.finishing=o.scaled_residual=o.bilinear_residual=false;Index x(a,{74560},1000000,31,now_seconds()+3,o),y(a,{74560},1000000,31,now_seconds()+3,o);auto xs=x.find(74560,5,12),ys=y.find(74560,5,12);assert(xs.size()==ys.size());for(std::size_t i=0;i<xs.size();++i){assert(xs[i].steps.size()==ys[i].steps.size());for(std::size_t j=0;j<xs[i].steps.size();++j)assert(same(xs[i].steps[j],ys[i].steps[j]));}std::cout<<"deterministic_ok\n";}
 std::cout<<"all D2 controls passed\n";
}

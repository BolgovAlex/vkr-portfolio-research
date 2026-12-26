#include <algorithm>
#include <array>
#include <climits>
#include <iostream>
using I=long long;
constexpr int N=4;
std::array<I,N> m,p,q,T;
I TotalT, minB,maxB,minP,maxP,firstB,firstP;
bool firstPass;
void visit(int i,I D,I G,bool good){
  if(i==N){
      if(firstPass){
          if(G>=TotalT){minB=std::min(minB,D);}else{maxB=std::max(maxB,D);}
          if(good){minP=std::min(minP,D);}else{maxP=std::max(maxP,D);}
      }else{
          if(D>maxB)firstB=std::min(firstB,D);
          if(D>maxP)firstP=std::min(firstP,D);
      }
      return;
  }
  for(int d=0;d<=q[i];++d)visit(i+1,D+m[i]*d,G+p[i]*d,good&&p[i]*d>=T[i]);
}
int main(){
    std::array<I,N> L;
    for(int model=0;model<3;++model){
      TotalT=0;
      for(int i=0;i<N;++i){
        std::cin>>m[i]>>L[i]>>q[i];
        T[i]=q[i]*(9990*m[i]-9997*L[i]); TotalT+=T[i];
      }
      for(int shift=-1;shift<=1;++shift){
        for(int i=0;i<N;++i)p[i]=9997*(m[i]+shift-L[i]);
        minB=minP=firstB=firstP=LLONG_MAX;maxB=maxP=LLONG_MIN;
        firstPass=true;visit(0,0,0,true);firstPass=false;visit(0,0,0,true);
        std::cout<<model<<' '<<shift<<' '<<minB<<' '<<maxB<<' '<<firstB<<' '<<minP<<' '<<maxP<<' '<<firstP<<'\n';
      }
    }
}

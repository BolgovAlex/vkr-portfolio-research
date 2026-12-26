#include <algorithm>
#include <array>
#include <climits>
#include <iostream>
using I=long long;
constexpr int N=4;
std::array<I,N> m,p;
std::array<std::array<I,N>,3> q;
I nav[3], E[3];
I A0,B0,amin,amax,cmin,cmax;
int a,b;
void visit(int i,I ga,I gb){
  if(i==N){
      auto la=A0-ga,lb=B0-gb;
      auto v=nav[a]-nav[b]-la+lb;
      amin=std::min(amin,v); amax=std::max(amax,v);
      if(la<=10*E[a]&&lb<=10*E[b]){cmin=std::min(cmin,v); cmax=std::max(cmax,v);}
      return;
  }
  for(int d=0;d<=std::max(q[a][i],q[b][i]);++d){
    visit(i+1,ga+p[i]*std::min<I>(d,q[a][i]),gb+p[i]*std::min<I>(d,q[b][i]));
  }
}
int main(){
  std::array<I,N> L;
  for(int i=0;i<N;++i)std::cin>>m[i]>>L[i]>>q[0][i]>>q[1][i]>>q[2][i];
  for(int j=0;j<3;++j)std::cin>>nav[j];
  I loss[3]{};
  for(int j=0;j<3;++j)for(int i=0;i<N;++i){E[j]+=q[j][i]*m[i];loss[j]+=q[j][i]*(10000*m[i]-9997*L[i]);}
  for(int d=-1;d<=1;++d){
    for(int i=0;i<N;++i)p[i]=9997*(m[i]+d-L[i]);
    for(a=0;a<3;++a)for(b=a+1;b<3;++b){
      A0=loss[a];B0=loss[b];amin=cmin=LLONG_MAX;amax=cmax=LLONG_MIN;
      visit(0,0,0);
      std::cout<<d<<' '<<a<<' '<<b<<' '<<amin<<' '<<amax<<' '<<cmin<<' '<<cmax<<'\n';
    }
  }
}

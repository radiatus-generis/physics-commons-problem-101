"""Replay only the real, fixed-denominator certificates from this project.
No optimization packages or upstream checker imports. All decisions use integers.
"""
from collections import defaultdict
from fractions import Fraction as F
from functools import lru_cache
from pathlib import Path
from math import lcm
import json, sys

D = 1 << 62
def need(x):
    if not x:
        raise ValueError("independent check failed")

# A packed product key has eleven base-64 digits.
E = [64**i for i in range(11)]
X = E[-1]
def power(m,i):
    return m//E[i]%64

@lru_cache(None)
def read_key(t):
    need(len(t)==11)
    a=[int(v,36) for v in t]
    need(sum(a)<=20)
    return sum(i*j for i,j in zip(E,a))

@lru_cache(None)
def dual(m):
    return sum(power(m,i)*E[i^1] for i in range(10))+power(m,10)*X

def dec(item):
    need(item["den"]==D)
    p={read_key(m):v for m,v in item["terms"]}
    need(len(p)==len(item["terms"]) and all(type(v) is int for v in p.values()))
    return p

def normal(poly):
    # Remove one pair per pass rather than precomputing binomial expansions.
    out=defaultdict(int)
    for m,v in poly.items():
        m-=min(power(m,8),power(m,9))*(E[8]+E[9])
        out[m]+=v
    for i,factor in ((0,1),(4,2)):
        todo=list(out.items())
        out=defaultdict(int)
        while todo:
            m,v=todo.pop()
            if power(m,i) and power(m,i+1):
                m-=E[i]+E[i+1]
                todo.append((m,v))
                todo.append((m+E[i+2]+E[i+3],-v*factor))
            else:
                out[m]+=v
    return out

def value(poly,end):
    out=defaultdict(int)
    for m,n in poly.items():
        r=power(m,10)
        if not r or end:
            out[m-r*X]+=n
    return out

def negative_rate(poly,h):
    out=defaultdict(F)
    for m,n in poly.items():
        r=power(m,10)
        if r:
            out[m-X]-=n*r/h
        for i in range(8):
            a=power(m,i)
            if a:
                ground=(i%4<2)
                control=8+((i%2)^int(not ground))
                weight=(1+i//4) if ground else -1
                out[m-E[i]+E[i^2]+E[control]]+=F(n*a*weight,2)
    return out

def test(lhs,squares,start=None,end=None,H=None):
    guards=[{0:F(1)}]
    if start is not None:
        guards.append({X:F(1),2*X:F(-1)})
        for a,b in [(start,end-start),(H-start,start-end)]:
            for e in [2,6]:
                guards.append({0:a*a/4,X:a*b/2,2*X:b*b/4,E[e]+E[e+1]:F(-1)})
    bins=[defaultdict(int) for _ in guards]
    for t in squares:
        g=t["guard"]
        need(t["weight"]==[1,1] and 0<=g<len(guards))
        p=dec(t["poly"])
        if start is None:
            need(all(m<E[8] for m in p))
        v=bins[g]
        # Convolve the upper triangle and explicitly add its reflection.
        terms=list(p.items())
        for i,(m,n) in enumerate(terms):
            a=dual(m)
            v[m+a]+=n*n
            for k,b in terms[:i]:
                v[k+a]+=n*b
                v[m+dual(k)]+=n*b
    L=lcm(*(F(v).denominator for v in lhs.values()),
          *(c.denominator for p in guards for c in p.values()))
    r=defaultdict(int,{m:int(n*L)*D for m,n in lhs.items()})
    for p,w in zip(guards,bins):
        for k,b in p.items():
            z=int(b*L)
            if z:
                for j,a in w.items():
                    r[j+k]-=z*a
    a=normal(r)
    c=a.pop(0,0)
    return F(c-sum(abs(v) for v in a.values()),D*D*L)

def certify(doc,verbose=False,measure=False):
    need(doc["kind"]=="separation" and doc["terminal"]==[])
    knots=[F(*p) for p in doc["knots"]]
    H=knots[-1]
    need(knots[0]==0 and len(knots)==len(doc["cells"])+1==len(doc["interfaces"])+2)
    parts=[]
    for j,cell in enumerate(doc["cells"]):
        h=knots[j+1]-knots[j]
        need(h>0)
        v=dec(cell["value"])
        for a,b in v.items():
            need(power(a,8)==power(a,9)==0 and v.get(dual(a))==b)
        l=value(v,0)
        if j==0:
            initial=sum(t for a,t in l.items() if all(power(a,i)==0 for i in (2,3,6,7)))
        else:
            for m,n in l.items():
                prev[m]-=n
            parts.append(test(prev,doc["interfaces"][j-1]))
        prev=value(v,1)
        parts.append(test(negative_rate(v,h),cell["drift"],knots[j],knots[j+1],H))
        if verbose:
            print(j+1,"drift",float(parts[-1]),"preceding join",float(parts[-2]) if j else None,flush=True)
    end=defaultdict(int)
    for a,n in prev.items():
        if any(power(a,i) for i in (2,3,6,7)):
            continue
        v=power(a,4)-power(a,5)
        end[power(a,0)-power(a,1)+2*v]+=n*(-1 if v%2 else 1)
    eta=F(*doc["margin"])
    sep=F(end.pop(0,0)-initial-sum(map(abs,end.values())),D)
    if measure:return sep,parts
    need(0<eta<=sep and min(parts)>=0)
    print("Strict bound", H, "cells",len(doc["cells"]),"squares",
          sum(len(c["drift"]) for c in doc["cells"])+sum(map(len,doc["interfaces"])))
    print("Minimum drift slack",min(parts[::2]))
    print("Minimum join slack",min(parts[1::2]))
    print("Endpoint separation",sep,"required",eta)

if __name__=="__main__":
    certify(json.loads(Path(sys.argv[1]).read_text()),"--verbose" in sys.argv)

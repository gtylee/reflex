"""Deterministic, openly labelled starter strategies used by the generator.

These are small constructive heuristics, not claimed state-of-the-art solvers.
The generated candidate copies this file unchanged into its isolated folder.
Only the Python standard library is used.
"""
from __future__ import annotations

import itertools
import json
import math
import sys


def _dist(a, b):
    return math.dist((a["x"], a["y"]), (b["x"], b["y"]))


def solve_darp(d):
    nodes = {n["node_id"]: n for n in d["nodes"]}
    pairs = [(n["node_id"], n["paired_node"]) for n in d["nodes"] if n["node_type"] == "pickup"]
    routes = {str(v): [0, 2*d["num_users"]+1] for v in range(d["num_vehicles"])}
    times, rides = {}, {}
    # Regret-free insertion: choose the shortest feasible pickup/dropoff insertion.
    for p, q in pairs:
        best = None
        for v, route in routes.items():
            for i in range(1, len(route)):
                with_pickup = route[:i] + [p] + route[i:]
                for j in range(i+1, len(with_pickup)):
                    cand = with_pickup[:j] + [q] + with_pickup[j:]
                    t, load, onboard, rt, ok = 0.0, 0, {}, {}, True
                    for a, b in zip(cand, cand[1:]):
                        na, nb = nodes[a], nodes[b]
                        t += na["service_duration"] + _dist(na, nb)
                        t = max(t, nb["earliest_time"])
                        if t > nb["latest_time"]: ok = False; break
                        load += nb["load"]
                        if load < 0 or load > d["vehicle_capacity"]: ok = False; break
                        if nb["node_type"] == "pickup": onboard[nb["user_id"]] = t + nb["service_duration"]
                        if nb["node_type"] == "dropoff": rt[nb["user_id"]] = t - onboard[nb["user_id"]]
                    end = nodes[cand[-1]]
                    if t > d["maximum_route_duration"] or any(x > d["maximum_ride_time"] for x in rt.values()): ok = False
                    if ok:
                        cost = sum(_dist(nodes[a], nodes[b]) for a,b in zip(cand,cand[1:]))
                        if best is None or cost < best[0]: best = (cost, v, cand, rt)
        if best is None: continue
        _, v, routes[v], rr = best; rides.update({str(k): val for k,val in rr.items()})
    total = 0.0
    for v, route in routes.items():
        t = 0.0
        for a,b in zip(route, route[1:]): total += _dist(nodes[a],nodes[b]); t += nodes[a]["service_duration"] + _dist(nodes[a],nodes[b])
        for node in route[1:-1]:
            t=max(t,nodes[node]["earliest_time"]); times[str(node)]=t; t+=nodes[node]["service_duration"]
        times["depot_start_"+v]=0.0; times["depot_end_"+v]=t
    return {"objective_value": total, "routes": routes, "service_times": times, "ride_times": rides}


def solve_op(d):
    depot=d["depot"]-1; n=d["n"]
    def dist(a,b): return 0 if a==b else d["travel_times"][f"({min(a,b)+1},{max(a,b)+1})"]
    route=[depot]; left=set(range(n))-{depot}; budget=d["t0"]
    while left:
        best=None
        for c in left:
            for pos in range(1,len(route)+1):
                r=route[:pos]+[c]+route[pos:]
                cost=sum(dist(a,b) for a,b in zip(r,r[1:]))+dist(r[-1],depot)
                old=sum(dist(a,b) for a,b in zip(route,route[1:]))+dist(route[-1],depot)
                inc=cost-old
                if cost<=budget and inc>0:
                    ratio=float(d["prizes"].get(str(c+1),0))/inc
                    cand=(ratio, float(d["prizes"].get(str(c+1),0)), -inc, c, pos)
                    if best is None or cand>best: best=cand
        if best is None: break
        _,_,_,c,pos=best; route.insert(pos,c); left.remove(c)
    tour=[x+1 for x in route]+[depot+1]
    edges=[[a,b] for a,b in zip(tour,tour[1:])]
    prize=sum(float(d["prizes"].get(str(x),0)) for x in set(tour))
    return {"objective_value": prize, "visited_nodes": sorted(set(tour)), "edges": edges, "tour": tour}


def solve_odimcf(d):
    arcs=d["network"]["arcs"]; residual={a["arc_id"]:a["capacity"] for a in arcs}; byid={a["arc_id"]:a for a in arcs}
    out={}
    for a in arcs: out.setdefault(a["from_node"],[]).append(a)
    comm=sorted(d["commodities"]["commodity_list"],key=lambda c:(-c["revenue"]/max(c["demand"],1),-c["revenue"],c["commodity_id"]))
    results={c["commodity_id"]:{"commodity_id":c["commodity_id"],"rejected":True,"path_arcs":[]} for c in comm}
    for c in comm:
        paths=[]
        def walk(node, seen, path):
            if node==c["destination"]:
                if all(residual[a["arc_id"]]>=c["demand"] for a in path): paths.append(path[:])
                return
            for a in out.get(node,[]):
                if a["to_node"] not in seen and residual[a["arc_id"]]>=c["demand"]:
                    walk(a["to_node"],seen|{a["to_node"]},path+[a])
        walk(c["origin"],{c["origin"]},[])
        paths.sort(key=lambda p:(sum(a["cost"] for a in p),len(p),tuple(a["arc_id"] for a in p)))
        if paths:
            path=paths[0]
            for a in path: residual[a["arc_id"]]-=c["demand"]
            results[c["commodity_id"]]={"commodity_id":c["commodity_id"],"rejected":False,"path_arcs":[{"from":a["from_node"],"to":a["to_node"],"arc_id":a["arc_id"]} for a in path]}
    ordered=[results[c["commodity_id"]] for c in d["commodities"]["commodity_list"]]
    objective=sum(c["artificial_arc_cost"] for c,r in zip(d["commodities"]["commodity_list"],ordered) if r["rejected"])
    return {"objective_value":objective,"commodities":ordered}


def solve_spp(d):
    nr=d["dimensions"]["num_rows"]; costs=d["cost_vector"]; cols=d["constraint_matrix_A"]["columns"]
    byrow=[[] for _ in range(nr)]
    for j,col in enumerate(cols):
        for r in col: byrow[r].append(j)
    for row in byrow: row.sort(key=lambda j:(costs[j],j))
    best=(float("inf"),None); chosen=[]; covered=set(); bases=d.get("base_constraints",{}); rows=bases.get("D_matrix",{}).get("rows",[])
    def dfs(cost):
        nonlocal best
        if cost>=best[0]: return
        if len(covered)==nr:
            if rows:
                for b,row in enumerate(rows):
                    val=sum(row[j] for j in chosen)
                    if val < bases["lower_bounds_d1"][b]-1e-9 or val > bases["upper_bounds_d2"][b]+1e-9: return
            best=(cost,chosen[:]); return
        r=min((x for x in range(nr) if x not in covered),key=lambda x:sum(not (set(cols[j])&covered) for j in byrow[x]))
        for j in byrow[r]:
            col=set(cols[j])
            if col & covered: continue
            chosen.append(j); covered.update(col); dfs(cost+costs[j]); chosen.pop(); covered.difference_update(col)
    dfs(0)
    selected=best[1] or []
    return {"objective_value":best[0] if best[1] is not None else 0.0,"selected_rotations":selected,"variable_values":{str(j):float(j in selected) for j in range(len(cols))}}


def solve_scflp(d):
    F=d["num_facilities"]; customers=d["num_customers"]; facilities=d["facilities"]; scenarios=d["scenarios"]; cost=d["transportation_costs"]
    if F>18: raise ValueError("enumeration baseline capped at 18 facilities")
    best=None
    for mask in range(1,1<<F):
        opened=[i for i in range(F) if mask>>i&1]
        if any(sum(facilities[i]["capacity"] for i in opened)+1e-9<sum(s["demands"]) for s in scenarios): continue
        flows={}; trans=0.0; feasible=True
        for s in scenarios:
            rem=[float(x) for x in s["demands"]]; caps={i:facilities[i]["capacity"] for i in opened}; y={str(i):{str(j):0.0 for j in range(customers)} for i in range(F)}
            pairs=sorted(((cost[i][j],i,j) for i in opened for j in range(customers)))
            for unit,i,j in pairs:
                q=min(rem[j],caps[i]); y[str(i)][str(j)]+=q; rem[j]-=q; caps[i]-=q; trans+=s["probability"]*q*unit
            if any(x>1e-7 for x in rem): feasible=False; break
            flows[str(s["id"])]=y
        if feasible:
            obj=sum(facilities[i]["opening_cost"] for i in opened)+trans
            if best is None or obj<best[0]: best=(obj,opened,flows)
    if best is None: return {"objective_value":0.0,"open_facilities":[],"x":{},"y":{}}
    return {"objective_value":best[0],"open_facilities":best[1],"x":{str(i):int(i in best[1]) for i in range(F)},"y":best[2]}


def solve_vrpddp(d):
    C=d["vehicle_capacity"]; n=d["num_customers"]; mat=d["distance_matrix"]
    # Greedy bin packing of whole requests, keeping linehauls before backhauls.
    deliveries=[(i,c["delivery_demand"]) for i,c in enumerate(d["customers"],1) if c["delivery_demand"]]
    pickups=[(i+n,c["pickup_demand"]) for i,c in enumerate(d["customers"],1) if c["pickup_demand"]]
    bins=[]
    for typ,requests in (("d",deliveries),("p",pickups)):
        for node,q in sorted(requests,key=lambda x:(-x[1],x[0])):
            if q>C: raise ValueError("request exceeds vehicle capacity")
            target=next((b for b in bins if b["type"]==typ and b["load"]+q<=C),None)
            if target is None: target={"type":typ,"load":0,"nodes":[]}; bins.append(target)
            target["load"]+=q; target["nodes"].append(node)
    # Pair one outbound and one inbound trip when their peak load fits.
    routes=[]; used=set()
    db=[i for i,b in enumerate(bins) if b["type"]=="d"]; pb=[i for i,b in enumerate(bins) if b["type"]=="p"]
    for i in db:
        b=bins[i]; j=next((j for j in pb if j not in used and b["load"]+bins[j]["load"]<=C),None)
        picked=b["nodes"][:]
        if j is not None: picked += bins[j]["nodes"]; used.add(j)
        routes.append(picked)
    routes.extend(bins[j]["nodes"] for j in pb if j not in used)
    expanded=[]; details=[]; obj=0.0
    for seq in routes:
        # Nearest-neighbor ordering within each role; deliveries precede pickups.
        ordered=[]; cur=0
        for group in ([x for x in seq if x<=n],[x for x in seq if x>n]):
            while group:
                x=min(group,key=lambda z:(mat[cur][z if z<=n else z-n],z)); group.remove(x); ordered.append(x); cur=x if x<=n else x-n
        r=[0]+ordered+[0]; expanded.append(r)
        details.append([{"node":x,"role":"depot" if x==0 else ("linehaul" if x<=n else "backhaul"),"customer":(x if x<=n else x-n),"quantity":0 if x==0 else (next(c["delivery_demand"] if x<=n else c["pickup_demand"] for c in d["customers"] if c["id"]==(x if x<=n else x-n)))} for x in r])
        obj+=sum(mat[(a if a<=n else a-n)][(b if b<=n else b-n)] for a,b in zip(r,r[1:]))
    return {"objective_value":obj,"routes":expanded,"routes_detailed":details}


SOLVERS={"cordeau2006":solve_darp,"fischetti1998":solve_op,"barnhart2000":solve_odimcf,"hoffman1993":solve_spp,"bodur2017":solve_scflp,"nagy2015":solve_vrpddp}


def main():
    import argparse
    p=argparse.ArgumentParser(); p.add_argument("--problem",required=True); p.add_argument("--instance",required=True); p.add_argument("--output",required=True); p.add_argument("--time-limit",type=int,default=60); a=p.parse_args()
    with open(a.instance,encoding="utf-8") as f: data=json.load(f)
    result=SOLVERS[a.problem](data)
    with open(a.output,"w",encoding="utf-8") as f: json.dump(result,f,sort_keys=True)


if __name__=="__main__": main()

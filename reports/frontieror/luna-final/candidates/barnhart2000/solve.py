"""Generated entry point; do not hand-edit candidate artifacts."""
import sys
sys.path.insert(0,__file__.rsplit("/",1)[0])
from solver import SOLVERS, BASELINES, STRATEGY_CHOICES
import argparse, json
p=argparse.ArgumentParser()
p.add_argument("--problem",required=True); p.add_argument("--instance",required=True); p.add_argument("--output",required=True); p.add_argument("--time-limit",type=int,default=60); p.add_argument("--strategy",default="")
a=p.parse_args()
strategy=a.strategy or BASELINES[a.problem]
if strategy not in STRATEGY_CHOICES[a.problem]: raise ValueError("strategy is not in the registered allowlist")
with open(a.instance,encoding="utf-8") as f: data=json.load(f)
result=SOLVERS[a.problem](data,strategy)
with open(a.output,"w",encoding="utf-8") as f: json.dump(result,f,sort_keys=True)

"""Run the first-party FrontierOR research workflow."""
import argparse
import json
from .problems import PROBLEMS
from .runner import run


def main() -> None:
    parser=argparse.ArgumentParser(description="Run REFLEX's bounded FrontierOR practice research workflow.")
    parser.add_argument("--out",default=".reflex-frontieror",help="Output directory for candidates, cases, and audit records.")
    parser.add_argument("--seed",type=int,default=23)
    parser.add_argument("--cpu-seconds",type=int,default=60)
    parser.add_argument("--memory-gb",type=int,default=4)
    parser.add_argument("--list",action="store_true",help="List the six practice problem definitions.")
    args=parser.parse_args()
    if args.list:
        print(json.dumps(PROBLEMS,indent=2,sort_keys=True)); return
    report=run(args.out,args.seed,args.cpu_seconds,args.memory_gb)
    print(json.dumps(report["summary"] | {"output":args.out,"claim_boundary":report["claim_boundary"]},indent=2,sort_keys=True))


if __name__=="__main__": main()

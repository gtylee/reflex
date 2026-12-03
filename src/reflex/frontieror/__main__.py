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
    parser.add_argument("--luna",action="store_true",help="Use the shared read-only Codex CLI provider for a bounded gpt-6-luna strategy proposal and paired evaluation.")
    parser.add_argument("--model",default="gpt-6-luna",help="Codex chat model; FrontierOR research defaults to gpt-6-luna.")
    parser.add_argument("--development-seeds",default="23,31,47")
    parser.add_argument("--heldout-seeds",default="101,103")
    args=parser.parse_args()
    if args.list:
        print(json.dumps(PROBLEMS,indent=2,sort_keys=True)); return
    if args.luna:
        from .research import run_research
        parse_seeds=lambda raw: tuple(int(x.strip()) for x in raw.split(",") if x.strip())
        report=run_research(args.out,model=args.model,development_seeds=parse_seeds(args.development_seeds),
                            heldout_seeds=parse_seeds(args.heldout_seeds),cpu_seconds=args.cpu_seconds,memory_gb=args.memory_gb)
        print(json.dumps(report["summary"] | {"output":args.out,"model":report["model"]},indent=2,sort_keys=True)); return
    report=run(args.out,args.seed,args.cpu_seconds,args.memory_gb)
    print(json.dumps(report["summary"] | {"output":args.out,"claim_boundary":report["claim_boundary"]},indent=2,sort_keys=True))


if __name__=="__main__": main()

"""Refresh/check byte-identical canonical REFLEX core and contract modules.

Run with --repo and --revision at development time; generated applications
need neither Git nor a canonical checkout. Review source changes before commit.
"""
import argparse
import hashlib
import json
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "scaffold" / "src" / "reflex"
MANIFEST = ROOT / "_vendor_manifest.json"

def sha(data):
    return hashlib.sha256(data).hexdigest()

def actual():
    return {str(p.relative_to(ROOT)): sha(p.read_bytes())
            for folder in ("core","contracts") for p in sorted((ROOT/folder).rglob("*.py"))}

def verify():
    expected = json.loads(MANIFEST.read_bytes())["files"]
    if actual() != expected:
        raise SystemExit("Vendored REFLEX source diverges from pinned manifest")

def git(repo, *args):
    return subprocess.check_output(["git","-C",str(repo),*args])

def refresh(repo, revision):
    revision = git(repo,"rev-parse",revision+"^{commit}").decode().strip()
    paths = git(repo,"ls-tree","-r","--name-only",revision,"src/reflex/core","src/reflex/contracts").decode().splitlines()
    files = {p.removeprefix("src/reflex/"): git(repo,"show",f"{revision}:{p}") for p in paths if p.endswith(".py")}
    for folder in ("core","contracts"):
        shutil.rmtree(ROOT/folder,ignore_errors=True)
    for name,data in files.items():
        target = ROOT/name
        target.parent.mkdir(parents=True,exist_ok=True)
        target.write_bytes(data)
    MANIFEST.write_text(json.dumps({"source_commit":revision, "source_paths":["src/reflex/core","src/reflex/contracts"],
                      "license_note":"No LICENSE/COPYING found in pinned repository; no new license granted.",
                      "files": {k:sha(v) for k,v in sorted(files.items())}},indent=2)+"\n")
    verify()

if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo",type=Path)
    parser.add_argument("--revision")
    args=parser.parse_args()
    if bool(args.repo) != bool(args.revision):
        parser.error("--repo and --revision must be supplied together")
    if args.repo:
        refresh(args.repo,args.revision)
    else:
        verify()
    print("Vendored source manifest verified.")

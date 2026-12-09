"""Refresh/check the byte-identical canonical REFLEX standalone source closure.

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
SOURCE_PATHS = (
    "src/reflex/core", "src/reflex/contracts",
    "src/reflex/ontology_sources.py", "src/reflex/ontology_discovery.py",
    "src/reflex/ontology_lifecycle.py", "src/reflex/chat_providers.py",
    "src/reflex/registry.py", "src/reflex/runtime.py",
)
# The generic discovery/lifecycle uses these transitive modules. Canonical
# compatibility shortcuts into dataset examples are not part of that closure.
CLOSURE = {
    "ontology_sources.py": [],
    "ontology_discovery.py": ["ontology_sources.py", "chat_providers.py"],
    "ontology_lifecycle.py": [
        "ontology_sources.py", "ontology_discovery.py", "chat_providers.py",
        "registry.py", "runtime.py", "core", "contracts",
    ],
    "chat_providers.py": [],
    "registry.py": ["core", "contracts"],
    "runtime.py": ["registry.py", "core", "contracts"],
}
OPTIONAL_EXCLUSIONS = [
    "core legacy experiment aliases (not generic core interfaces)",
    "chat_providers.create_chat_provider('deterministic'/'ollama') (legacy Builder)",
    "ontology_cli and its dataset-specific stream-demo route (standalone supplies a local CLI)",
    "auto_ontology_bridge optional example integration",
]


def sha(data):
    return hashlib.sha256(data).hexdigest()


def actual():
    # The scaffold's lightweight reflex/__init__.py is not canonical source.
    return {str(p.relative_to(ROOT)): sha(p.read_bytes())
            for p in sorted(ROOT.rglob("*.py")) if p != ROOT / "__init__.py"}


def verify():
    manifest = json.loads(MANIFEST.read_bytes())
    if (manifest.get("source_paths") != list(SOURCE_PATHS)
            or manifest.get("ontology_local_dependencies") != CLOSURE
            or manifest.get("optional_exclusions") != OPTIONAL_EXCLUSIONS
            or actual() != manifest["files"]):
        raise SystemExit("Vendored REFLEX source diverges from pinned manifest")


def git(repo, *args):
    return subprocess.check_output(["git", "-C", str(repo), *args])


def refresh(repo, revision):
    revision = git(repo, "rev-parse", revision + "^{commit}").decode().strip()
    paths = git(repo, "ls-tree", "-r", "--name-only", revision, *SOURCE_PATHS).decode().splitlines()
    for source in SOURCE_PATHS:
        if not any(path == source or path.startswith(source + "/") for path in paths):
            raise SystemExit(f"Canonical revision is missing required source {source}")
    files = {path.removeprefix("src/reflex/"): git(repo, "show", f"{revision}:{path}")
             for path in paths if path.endswith(".py")}
    for source in SOURCE_PATHS:
        target = ROOT / source.removeprefix("src/reflex/")
        if target.is_dir():
            shutil.rmtree(target)
        elif target.exists():
            target.unlink()
    for name, data in files.items():
        target = ROOT / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    MANIFEST.write_text(json.dumps({
        "source_commit": revision, "source_paths": list(SOURCE_PATHS),
        "ontology_local_dependencies": CLOSURE,
        "optional_exclusions": OPTIONAL_EXCLUSIONS,
        "license_note": "No LICENSE/COPYING found in pinned repository; no new license granted.",
        "files": {k: sha(v) for k, v in sorted(files.items())},
    }, indent=2) + "\n")
    verify()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path)
    parser.add_argument("--revision")
    args = parser.parse_args()
    if bool(args.repo) != bool(args.revision):
        parser.error("--repo and --revision must be supplied together")
    if args.repo:
        refresh(args.repo, args.revision)
    else:
        verify()
    print("Vendored source manifest verified.")

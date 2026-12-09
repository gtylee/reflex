"""Offline CLI boundary for the bundled canonical ontology lifecycle.

The design-time agent or human supplies a proposal JSON file. All profiling,
semantic binding, relationship validation, replay and approval are canonical
REFLEX functions; this CLI performs no inference or external provider call.
"""
from __future__ import annotations

import argparse
from hashlib import sha256
import json
from pathlib import Path

from reflex.ontology_lifecycle import OntologyLifecycle

from .runtime import verified_reflex_bundle


class LocalProposalFile:
    """Feed explicitly authored JSON through canonical typed authoring validation."""

    def __init__(self, path: Path):
        if path.stat().st_size > 1_000_000:
            raise ValueError("local ontology proposal exceeds 1 MB")
        raw = path.read_bytes()
        if len(raw) > 1_000_000:
            raise ValueError("local ontology proposal exceeds 1 MB")
        self.text = raw.decode("utf-8")
        if not isinstance(json.loads(self.text), dict):
            raise ValueError("local ontology proposal must be a JSON object")
        self.digest = sha256(raw).hexdigest()
        # Canonical lifecycle request identity includes model identity; bind
        # the exact local proposal bytes so a changed proposal cannot reuse
        # the earlier authoring result under the same goal/source.
        self.model = "local-proposal.sha256." + self.digest
        self.calls = 0

    def reply(self, messages):
        if self.calls:
            raise RuntimeError("local proposal may be submitted only once per request")
        self.calls += 1
        return self.text

    def provider_metadata(self):
        return {"provider": "local-proposal-file", "model": self.model,
                "proposal_sha256": self.digest, "calls_used": self.calls,
                "external_model_calls": 0, "external_actions": False}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workspace", type=Path, required=True)
    parser.add_argument("--dataset-id", required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    profile = sub.add_parser("profile", help="profile raw local source data")
    profile.add_argument("sources", type=Path, nargs="+")
    profile.add_argument("--sample-limit", type=int, default=5000)
    stage = sub.add_parser("stage", help="validate a locally authored ontology proposal")
    stage.add_argument("proposal", type=Path)
    stage.add_argument("--goal", required=True)
    stage.add_argument("--clarification", default="")
    stage.add_argument("--source-context-file", type=Path)
    for command in ("replay", "approve"):
        child = sub.add_parser(command)
        child.add_argument("candidate_id")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    try:
        verified_reflex_bundle()
        current = args.workspace / "current-profile.json"
        existing = json.loads(current.read_bytes()) if current.exists() else None
        if existing is not None and existing["dataset_id"] != args.dataset_id:
            raise ValueError("workspace belongs to another dataset; choose its own workspace")
        if args.command == "profile":
            lifecycle = OntologyLifecycle(args.workspace, args.dataset_id,
                                          sample_limit=args.sample_limit)
            result = lifecycle.profile(args.sources)
            # Show the measured evidence already persisted by the canonical
            # profile, not a separate, guessed ontology or duplicate profiler.
            result["catalog"] = json.loads(current.read_bytes())["catalog"]
        else:
            if existing is None:
                raise ValueError("profile the local sources before staging or reviewing an ontology")
            lifecycle = OntologyLifecycle(args.workspace, args.dataset_id,
                                          sample_limit=existing["sample_limit"])
            if args.command == "stage":
                local = LocalProposalFile(args.proposal)
                context = (args.source_context_file.read_text(encoding="utf-8")
                           if args.source_context_file else "")
                result = lifecycle.stage(goal=args.goal, clarification=args.clarification,
                    source_context=context, provider="local-proposal-file",
                    model=local.model, chat=local)
            elif args.command == "replay":
                result = lifecycle.replay(args.candidate_id)
            elif args.command == "approve":
                result = lifecycle.approve(args.candidate_id)
            else:
                result = lifecycle.status()
    except (FileNotFoundError, PermissionError, RuntimeError, ValueError) as error:
        parser.exit(2, f"standalone ontology: {error}\n")
    print(json.dumps(result, indent=2, default=str))
    return 2 if result.get("status") == "rejected" else 0


if __name__ == "__main__":
    raise SystemExit(main())

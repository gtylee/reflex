"""Command-line conversational shell for local, review-first lens authoring."""

from __future__ import annotations

import argparse
import json

from .builder import BuilderSession, DeterministicChat, OllamaChat


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="reflex builder", description=__doc__)
    parser.add_argument("--sample", required=True, help="historical JSONL event sample")
    parser.add_argument("--model", choices=("ollama", "deterministic"), default="ollama")
    parser.add_argument("--out", default="reflex-review-lens.json")
    args = parser.parse_args(argv)
    model = OllamaChat() if args.model == "ollama" else DeterministicChat()
    session = BuilderSession(model=model)
    print(f"Loaded {session.load_jsonl(args.sample)} historical events.")
    print(model.reply([{"role": "user", "content": "Introduce this local REFLEX Builder in one sentence and ask me what I want reviewed."}]))
    print("Describe the review goal and reason. The historical sample will fit and calibrate a detector; the review rate is its calibration budget.")
    values = {}
    for name in ("domain", "goal", "rationale", "source_field"):
        values[name] = input(f"{name.replace('_', ' ').title()}: ").strip()
    values["review_rate"] = float(input("Target calibration review rate (for example 0.10): ").strip())
    session.propose(**values)
    print(json.dumps({"proposal": session.spec.model_dump(mode="json"), "replay": session.replay}, indent=2))
    while True:
        command = input("Type refine field=value, approve, or quit: ").strip()
        if command == "quit":
            return 0
        if command == "approve":
            print(f"Saved {session.approve(args.out)}")
            return 0
        if command.startswith("refine ") and "=" in command:
            key, value = command[7:].split("=", 1)
            try:
                if key == "review_rate":
                    value = float(value)
                session.refine(**{key: value})
                print(json.dumps({"proposal": session.spec.model_dump(mode="json"), "replay": session.replay}, indent=2))
            except (ValueError, TypeError) as error:
                print(f"Cannot refine: {error}")
            continue
        print("Use refine field=value, approve, or quit.")


__all__ = ["main"]

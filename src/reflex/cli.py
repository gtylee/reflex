"""Small command router between reusable core operations and experiments."""

from __future__ import annotations

import argparse
import sys

CORE_COMMANDS = {
    "replay", "export-parquet", "state", "lens",
}
EXPERIMENT_COMMANDS = {
    "experiments", "benchmark", "demo-news", "ingest-bpi", "ingest-loghub",
    # Kept as familiar aliases; new examples use ``reflex experiments discovery``.
    "demo", "generate", "discover", "discovery-benchmark",
}


def build_parser() -> argparse.ArgumentParser:
    """Build concise top-level help without importing experiment modules."""
    parser = argparse.ArgumentParser(
        prog="reflex",
        description="REFLEX reusable core tools and opt-in experiment profiles",
        epilog="Use `reflex experiments --help` for research workflows. Dataset adapters and synthetic discovery are experiment commands.",
    )
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("news-watch", help="poll finance news for portfolio exposures and write a PM brief")
    sub.add_parser("builder", help="conversational review-lens authoring")
    sub.add_parser("lab", help="offline, paired synthetic review-policy comparison")
    sub.add_parser("workbench", help="local web UI for review-only agents")
    sub.add_parser("workbench-soak", help="bounded two-worker local saved-sample soak")
    sub.add_parser("workbench-detector-soak", help="measure approved deterministic lens scoring on saved samples")
    sub.add_parser("auto-ontology-demo", help="optional NVIDIA metadata bridge demo with synthetic payments")
    sub.add_parser("ontology", help="profile local sources and author a reviewable semantic ontology")
    sub.add_parser("stream", help="consume append-only local event files into approved Reactions")
    sub.add_parser("listener", help="publish and consume events on local durable topics")
    for name in sorted(CORE_COMMANDS):
        sub.add_parser(name, help="reusable event, SQL Lens, or state operation")
    for name in sorted(EXPERIMENT_COMMANDS):
        help_text = (
            "run experiment profiles"
            if name == "experiments"
            else "compatibility alias; prefer a command under `reflex experiments`"
        )
        sub.add_parser(name, help=help_text)
    return parser


def main(argv: list[str] | None = None) -> int:
    """Route reusable commands to core and every research workflow to experiments."""
    command_args = sys.argv[1:] if argv is None else argv
    if not command_args:
        build_parser().print_help()
        return 0
    if command_args[0] in {"-h", "--help"}:
        build_parser().parse_args(command_args)
        return 0
    if command_args[0] == "builder":
        from .builder_cli import main as builder_main

        return builder_main(command_args[1:])
    if command_args[0] == "lab":
        from .lab import main as lab_main

        return lab_main(command_args[1:])
    if command_args[0] == "workbench":
        import argparse
        parser = argparse.ArgumentParser(prog="reflex workbench", description="Start the localhost-only REFLEX UI")
        parser.add_argument("--host", default="127.0.0.1", help="loopback address only")
        parser.add_argument("--port", type=int, default=8765)
        args = parser.parse_args(command_args[1:])
        from .workbench import serve
        serve(args.host, args.port)
        return 0
    if command_args[0] == "workbench-soak":
        from .workbench_soak import main as soak_main
        return soak_main(command_args[1:])
    if command_args[0] == "workbench-detector-soak":
        from .workbench_detector_soak import main as detector_soak_main
        return detector_soak_main(command_args[1:])
    if command_args[0] == "auto-ontology-demo":
        from .auto_ontology_bridge import main as auto_ontology_main
        return auto_ontology_main(command_args[1:])
    if command_args[0] == "ontology":
        from .ontology_cli import main as ontology_main
        return ontology_main(command_args[1:])
    if command_args[0] == "stream":
        from .stream_cli import main as stream_main
        return stream_main(command_args[1:])
    if command_args[0] == "listener":
        from .event_listener_demo import main as listener_main
        return listener_main(command_args[1:])
    if command_args[0] in CORE_COMMANDS:
        from .core.cli import main as core_main

        return core_main(command_args)
    if command_args[0] == "news-watch":
        from .news_watch.cli import main as watch_main

        return watch_main(command_args[1:])
    from .experiments.cli import main as experiments_main

    return experiments_main(command_args)


if __name__ == "__main__":
    raise SystemExit(main())


__all__ = ["build_parser", "main"]

"""Re-render the saved BPI review report without refitting or rescoring."""

import argparse
import json
from pathlib import Path

from reflex.review_html import render_lens_review_html
from review_context import BPI_REVIEW_CONTEXT


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    report = json.loads(args.report.read_text(encoding="utf-8"))
    args.output.write_text(render_lens_review_html(report, context=BPI_REVIEW_CONTEXT), encoding="utf-8")


if __name__ == "__main__":
    main()

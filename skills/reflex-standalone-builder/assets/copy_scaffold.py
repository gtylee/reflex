"""Create a new standalone project; refuse to overwrite existing files."""
import argparse
import shutil
from vendor_core import verify
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("destination", type=Path)
args = parser.parse_args()
verify()
source = Path(__file__).resolve().parent / "scaffold"
shutil.copytree(source, args.destination, ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
print(args.destination.resolve())

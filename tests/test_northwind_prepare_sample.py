from __future__ import annotations

import importlib.util
from pathlib import Path


SCRIPT = Path(__file__).parents[1] / "examples/reflex-builder/northwind-discovery/prepare_sample.py"
SPEC = importlib.util.spec_from_file_location("northwind_prepare_sample", SCRIPT)
assert SPEC and SPEC.loader
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def test_sql_tuple_parser_keeps_commas_and_apostrophes_inside_strings():
    assert MODULE._split_values("1,N'Example, Inc. (shop)',N'Owner''s store',NULL") == [
        "1", "N'Example, Inc. (shop)'", "N'Owner''s store'", "NULL"
    ]
    assert MODULE._decode("N'Owner''s store'") == "Owner's store"


def test_prepare_sample_writes_only_allowlisted_structural_fields(tmp_path):
    source = tmp_path / "sample.sql"
    output = tmp_path / "out"
    source.write_text('''
CREATE TABLE "Customers" (
  "CustomerID" nchar(5),
  "CompanyName" nvarchar(40),
  "ContactName" nvarchar(30)
)
GO
INSERT "Customers" VALUES('A0001','Example, Inc.','Private Contact')
''', encoding="utf-8")

    counts = MODULE.prepare(source, output)

    assert counts["Customers"] == 1
    contents = (output / "customers.csv").read_text(encoding="utf-8")
    assert contents.splitlines()[0] == "CustomerID"
    assert "Example" not in contents and "Private Contact" not in contents
    assert "CompanyName" not in contents and "ContactName" not in contents

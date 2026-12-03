"""Create a privacy-minimized Northwind CSV set from Microsoft's pinned SQL sample.

Only structural and numeric fields needed for relationship/grain discovery are
written. Customer/supplier names, contacts, addresses, phones, and binary images
are intentionally excluded from generated files and from ontology prompts.
"""
from __future__ import annotations

import argparse
import csv
import re
from pathlib import Path
from typing import Any


TABLES: dict[str, tuple[str, ...]] = {
    "Customers": ("CustomerID",),
    "Orders": ("OrderID", "CustomerID", "EmployeeID", "OrderDate", "ShipVia", "Freight"),
    "Order Details": ("OrderID", "ProductID", "UnitPrice", "Quantity", "Discount"),
    "Products": ("ProductID", "SupplierID", "CategoryID", "UnitPrice", "UnitsInStock", "UnitsOnOrder", "Discontinued"),
    "Suppliers": ("SupplierID",),
    "Shippers": ("ShipperID",),
}


def _table_name(raw: str) -> str:
    return raw.strip().strip("[]\" ").split(".")[-1].strip("[]\" ")


def _columns(sql: str) -> dict[str, list[str]]:
    result: dict[str, list[str]] = {}
    starts = list(re.finditer(r'CREATE\s+TABLE\s+(\[[^]]+\]|"[^"]+"|\S+)\s*\(', sql, re.I))
    for i, match in enumerate(starts):
        end = starts[i + 1].start() if i + 1 < len(starts) else len(sql)
        body = sql[match.end():end]
        cols: list[str] = []
        for line in body.splitlines():
            col = re.match(r'\s*(?:"([^"]+)"|\[([^]]+)\])\s+', line)
            if col:
                name = col.group(1) or col.group(2)
                if name.casefold() not in {"constraint", "primary", "foreign", "unique"}:
                    cols.append(name)
        result[_table_name(match.group(1))] = cols
    return result


def _split_values(text: str) -> list[str]:
    """Split one SQL VALUES tuple, respecting strings and nested parentheses."""
    values: list[str] = []
    start, depth, quoted, i = 0, 0, False, 0
    while i < len(text):
        ch = text[i]
        if ch == "'":
            if quoted and i + 1 < len(text) and text[i + 1] == "'":
                i += 2
                continue
            quoted = not quoted
        elif not quoted:
            if ch == "(": depth += 1
            elif ch == ")": depth -= 1
            elif ch == "," and depth == 0:
                values.append(text[start:i].strip())
                start = i + 1
        i += 1
    values.append(text[start:].strip())
    return values


def _decode(token: str) -> Any:
    token = token.strip()
    if token.upper() == "NULL":
        return ""
    token = re.sub(r"^N(?=')", "", token, flags=re.I)
    if len(token) >= 2 and token[0] == token[-1] == "'":
        return token[1:-1].replace("''", "'")
    if token.lower().startswith("0x"):
        return "<binary omitted>"
    return token


def _inserts(sql: str, ddl_columns: dict[str, list[str]]):
    # SQL sample uses one INSERT per row. Capture balanced VALUES tuple without
    # treating commas/parentheses in escaped text as delimiters.
    pattern = re.compile(r'INSERT\s+(?:INTO\s+)?(\[[^]]+\]|"[^"]+"|\S+)', re.I)
    for match in pattern.finditer(sql):
        table = _table_name(match.group(1))
        if table not in TABLES:
            continue
        pos = match.end()
        explicit: list[str] | None = None
        while pos < len(sql) and sql[pos].isspace(): pos += 1
        if pos < len(sql) and sql[pos] == "(":
            close = sql.find(")", pos)
            if close >= 0 and "VALUES" not in sql[pos:close].upper():
                explicit = [x.strip().strip('"[] ') for x in sql[pos + 1:close].split(",")]
                pos = close + 1
        values_match = re.match(r"\s*VALUES\s*\(", sql[pos:], re.I)
        if not values_match:
            continue
        start = pos + values_match.end()
        i, quoted, depth = start, False, 0
        while i < len(sql):
            ch = sql[i]
            if ch == "'":
                if quoted and i + 1 < len(sql) and sql[i + 1] == "'":
                    i += 2; continue
                quoted = not quoted
            elif not quoted:
                if ch == "(": depth += 1
                elif ch == ")":
                    if depth == 0: break
                    depth -= 1
            i += 1
        if i >= len(sql):
            raise ValueError(f"unterminated VALUES tuple for {table}")
        names = explicit or ddl_columns.get(table, [])
        tokens = _split_values(sql[start:i])
        if len(tokens) != len(names):
            raise ValueError(f"{table}: row has {len(tokens)} values but schema has {len(names)} columns; statement={sql[match.start():min(len(sql), match.start()+240)].splitlines()[0][:160]}")
        yield table, dict(zip(names, map(_decode, tokens)))


def prepare(sql_path: Path, output: Path) -> dict[str, int]:
    sql = sql_path.read_text(encoding="utf-8", errors="replace")
    schema = _columns(sql)
    rows: dict[str, list[dict[str, Any]]] = {name: [] for name in TABLES}
    for table, row in _inserts(sql, schema):
        rows[table].append(row)
    output.mkdir(parents=True, exist_ok=True)
    counts: dict[str, int] = {}
    for table, fields in TABLES.items():
        path = output / f"{table.lower().replace(' ', '_')}.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows({field: row.get(field, "") for field in fields} for row in rows[table])
        counts[table] = len(rows[table])
    return counts


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sql", required=True, type=Path, help="pinned Microsoft instnwnd.sql")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    print(prepare(args.sql, args.output))


if __name__ == "__main__":
    main()

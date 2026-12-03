# Northwind multi-table discovery

This is a reproducible, local demonstration of REFLEX source profiling on Microsoft's Northwind SQL Server sample. Northwind is a teaching database, not real or representative retail activity. Olist was preferred, but its public Kaggle download flow was not available without using an account-based download; this example therefore uses Microsoft's official sample rather than a third-party repack.

The run uses the real SQL sample pinned to commit `2f85f3724ee45776a5183ed34d064488a6e1dc53`. Its SHA-256 is `3cc62b3fca6d244a47dbde698b809331e4f85988a0685b2b370717d431e94871`. The source script is available at [Microsoft SQL Server samples](https://github.com/microsoft/sql-server-samples/tree/2f85f3724ee45776a5183ed34d064488a6e1dc53/samples/databases/northwind-pubs) and as [the pinned SQL file](https://raw.githubusercontent.com/microsoft/sql-server-samples/2f85f3724ee45776a5183ed34d064488a6e1dc53/samples/databases/northwind-pubs/instnwnd.sql).

## Run it

Download the pinned SQL file from the link above to a local path, then extract only the allowlisted structural fields:

```bash
uv run python examples/reflex-builder/northwind-discovery/prepare_sample.py \
  --sql /path/to/instnwnd.sql \
  --output /tmp/reflex-northwind-data
```

The extractor writes six CSV files: customers, orders, order details, products, suppliers, and shippers. It intentionally omits company/contact/address/phone fields and the binary category images. The local data remains on your machine; the ontology provider receives only selected field names, aggregate profile statistics, and the written context/clarification. It does not receive individual row values or ID values.

Run a deterministic profile and inspect the measured relationship hypotheses:

```bash
uv run reflex ontology profile \
  --source /tmp/reflex-northwind-data/customers.csv \
  --source /tmp/reflex-northwind-data/orders.csv \
  --source /tmp/reflex-northwind-data/order_details.csv \
  --source /tmp/reflex-northwind-data/products.csv \
  --source /tmp/reflex-northwind-data/suppliers.csv \
  --source /tmp/reflex-northwind-data/shippers.csv \
  --sample-limit 100000
```

For semantic authoring, use `reflex ontology interpret` with the same six files, the [focused field list](focus-fields.txt), and [source context](authoring-context.txt). Physical columns are mapped under entity fields; calculated quantities belong in a separate typed `derived_measures` list that refers to mapped physical columns and contains only a non-executable explanation. See [RESULTS.md](RESULTS.md) for the bounded Luna attempt; it asked for clarification, so no candidate was staged or approved.

After authoring, compare measured many-to-one candidates against the independent foreign-key list transcribed from the pinned SQL. This evaluator is post-authoring only; do not pass its gold link list to Luna:

```bash
uv run python examples/reflex-builder/northwind-discovery/evaluate_relationship_candidates.py \
  --source /tmp/reflex-northwind-data/customers.csv \
  --source /tmp/reflex-northwind-data/orders.csv \
  --source /tmp/reflex-northwind-data/order_details.csv \
  --source /tmp/reflex-northwind-data/products.csv \
  --source /tmp/reflex-northwind-data/suppliers.csv \
  --source /tmp/reflex-northwind-data/shippers.csv \
  --output /tmp/northwind-candidate-evaluation.json
```

## What to notice

- Row grain differs: one order header per `OrderID`, many order details per order, and one catalog row per `ProductID`.
- REFLEX's deterministic profile found full sample overlap for four same-name relationships. These remain hypotheses; matching values do not establish business meaning.
- `orders.ShipVia` and `shippers.ShipperID` are a useful alias case: the sample's SQL declares this foreign key, but the current CSV profiler does not infer it because the names differ. That is a measured limitation, not a reason to silently add a join.
- Joining order headers to order details repeats header-level freight across lines. Summing it after that join inflates the total by 3.19 times in this sample.
- The pinned SQL source defines a composite key on order details and includes a line extension formula using the order-detail unit price, quantity, and discount. That gives context for interpreting this sample only; `products.UnitPrice` remains a distinct catalog field, and these definitions do not establish currency or time semantics for another dataset.

## Files

- `prepare_sample.py`: small SQL sample extractor; field allowlist is explicit near the top.
- `evaluate_relationship_candidates.py`: deterministic post-authoring precision/recall comparison against independently documented foreign keys.
- `focus-fields.txt` and `authoring-context.txt`: the focused, value-free Luna inputs. The link reference is not included.
- `candidate-evaluation.json`: measured Northwind comparison from this run.
- `RESULTS.md`: measured run, relationship evidence, Luna output/rejections, and limits.
- `../../../tests/test_northwind_prepare_sample.py`: extraction and privacy-minimization checks.

# Northwind discovery run results

## Scope and provenance

The measured data came from Microsoft's Northwind SQL Server teaching sample, not live commerce records. The exact `instnwnd.sql` source is pinned to Microsoft SQL Server samples commit `2f85f3724ee45776a5183ed34d064488a6e1dc53` (SHA-256 `3cc62b3fca6d244a47dbde698b809331e4f85988a0685b2b370717d431e94871`). Olist was not downloaded because its Kaggle download was not available in the no-sign-in workflow; no third-party mirror was used.

The extract contains the complete rows for six selected tables: **91 customers, 830 orders, 2,155 order details, 77 products, 29 suppliers, and 3 shippers**. Unneeded contact/address fields and binary images were omitted. Luna received no raw rows, IDs, or names.

## Deterministic profile

| Table | Rows | Observed grain / key evidence |
|---|---:|---|
| Customers | 91 | `CustomerID` unique in all rows |
| Orders | 830 | `OrderID` unique in all rows |
| Order details | 2,155 | Source SQL declares `(OrderID, ProductID)` composite key; all 2,155 pairs are unique |
| Products | 77 | `ProductID` unique in all rows |
| Suppliers | 29 | `SupplierID` unique in all rows |
| Shippers | 3 | `ShipperID` unique in all rows |

The profiler emitted these matching-name hypotheses from the full extracted tables:

| Hypothesis | Measured overlap | Cardinality from sample | Joined rows |
|---|---:|---|---:|
| `orders.CustomerID → customers.CustomerID` | 89/89 distinct order values; customer field has 91/91 unique values | many-to-one | 830 |
| `order_details.OrderID → orders.OrderID` | 830/830 distinct line-side order values; order field has 830/830 unique values | many-to-one | 2,155 |
| `order_details.ProductID → products.ProductID` | 77/77 distinct line-side product values; product field has 77/77 unique values | many-to-one | 2,155 |
| `products.SupplierID → suppliers.SupplierID` | 29/29 distinct product-side supplier values; supplier field has 29/29 unique values | many-to-one | 77 |

These are exact overlap and uniqueness measurements, not general proof that a join is semantically correct. Reverse-direction profile entries are the same observed joins viewed from the other side and should not be counted as separate relationships.

### Alias and false-join limitation

The source SQL declares `Orders.ShipVia` as a foreign key to `Shippers.ShipperID`. REFLEX did not emit that relationship because these differently named fields do not satisfy its current name-similarity rule. This is a false negative that the run exposes. A numeric overlap alone should not promote it automatically; the next improvement is an explicit documented-alias/evidence path that preserves the same approval and measured-cardinality checks.

The profile did not treat business labels or numeric coincidences as relationships. Still, even a perfect matching ID overlap is only a candidate: sampled overlap cannot establish whether a join is intended, whether its meaning is stable, or whether measures are additive across the joined grain.

## Grain and measure checks

- 693 of 830 orders have multiple detail rows; the median order has 2 detail rows.
- The `Order Details` composite key is unique across all 2,155 rows.
- The SQL sample's own views calculate an extended line amount from order-detail `UnitPrice × Quantity × (1 − Discount)`. Its `Discount` check constraint is from 0 to 1. This is source-specific documented behavior, not a formula inferred from values alone.
- The order-level `Freight` field totals 64,942.69 in the unjoined order headers. Summing it after joining to detail rows yields 207,306.10, a 3.192× inflation because headers repeat once for each detail row. This is a clear fan-out warning.
- `Products.UnitPrice` is a different field at catalog grain. Although the SQL types both prices as money, the source does not establish a shared time basis; the two fields remain separate concepts.
- No anomaly or sales-quality conclusion follows from these deterministic profile statistics. The sample is small, old, and designed for teaching database queries.

## Luna semantic authoring

Luna was run using Codex CLI `gpt-6-luna`, one request per invocation, isolated read-only execution, with no tools or external actions. Three semantic attempts completed at the provider level; none yielded a valid candidate:

1. **Attempt 1:** 17,838 prompt tokens, 1,322 completion tokens, 32.4 seconds. Luna returned clarification questions about measured relationship evidence, discount meaning, whether the unit-price fields share a time/currency basis, and whether discount belongs in a line calculation. REFLEX correctly staged no candidate.
2. **Attempt 2:** 19,320 prompt tokens, 1,930 completion tokens, 44.0 seconds. After the exact measured overlap results were provided, Luna asked about field meanings, the composite line key, and the differently named shipper link. REFLEX correctly staged no candidate.
3. **Attempt 3:** 19,267 prompt tokens, 1,461 completion tokens, 41.8 seconds. After the official source SQL's documented key, constraints, and view formula were supplied as clarification, Luna attempted to map `order_details.line_value` as if it were a source field. Typed validation rejected it: `order_details.line_value maps to an unknown source field`. No candidate was staged or approved.

Across these three calls: 56,425 prompt tokens, 4,713 completion tokens, and 118.2 seconds. Token counts are provider-reported; no monetary cost was reported. The important result is the fail-closed behavior: REFLEX did not turn a derived calculation into an invented source column. The workflow needs a typed way to represent derived measures separately from direct source-field mappings before this use case can produce a valid ontology candidate.

## Reproduction and limits

See [README.md](README.md) for download, extraction, profile, and authoring commands. The tested extractor only writes an explicit field allowlist. The CSV and run workspaces under `reports/reflex-experiments/northwind-discovery/` are local run artifacts and are not required for reproduction.

This run does not claim generalized retail semantics, anomaly detection, production performance, or successful ontology approval. It demonstrates full-sample relational profiling, a concrete fan-out hazard, a known alias false negative, and typed rejection of a model-generated field that does not exist in the source.

## Focused follow-up: typed aliases and derived measures

The source profile now records a type-compatibility basis for each overlap hypothesis. Identically named/inferred types are distinguished from identifier-representation comparisons (for example integer `ShipVia` versus string `ShipperID`). A cross-type comparison is allowed only when one side is key-like or a primary-key candidate. It remains an unverified hypothesis. The catalog fingerprint/schema was advanced to v2 for this evidence change; legacy hypothesis records can still load with an `unrecorded_legacy` type basis.

The relationship evaluator ran after authoring and compared only many-to-one child-to-parent candidate edges against five independently documented links in the pinned SQL. The table below counts distinct directed field pairs; reverse one-to-many views are excluded so they do not double count a candidate.

| Method | Candidates | Correct documented links | False candidates | Missed documented links | Precision | Recall |
|---|---:|---:|---:|---:|---:|---:|
| Same normalized field names | 4 | 4 | 0 | 1 | 100% | 80% |
| Expanded compatible-type + key/uniqueness + overlap candidates | 11 | 5 | 6 | 0 | 45.5% | 100% |

The expanded search recovered the missing documented shipper link. It also surfaced six false candidates, including `Orders.ShipVia → Products.ProductID`, `Orders.ShipVia → Suppliers.SupplierID`, and `Order Details.Quantity → Products.ProductID`. Some have complete source inclusion and a unique target, showing why type/uniqueness/overlap can find candidates but cannot establish meaning. This increase in recall comes with a substantial precision cost; every result stays a hypothesis behind the existing human approval gate. Full per-candidate rates and type/name evidence are in [candidate-evaluation.json](candidate-evaluation.json).

### Physical fields versus derived measures

`OntologyProposal` now has a separate typed `derived_measures` section. Each measure names an entity, references one or more already mapped physical columns, records a plain-language formula description and evidence, and is not executable. Validation rejects a derived label such as `line_value` when it is incorrectly placed in `fields[].source_field`; the documented line calculation can instead be represented separately with the physical order-line columns as inputs. There is no automatic calculation or execution path.

### One bounded Luna attempt

The focused authoring input contained profile aggregates, candidate IDs and compatibility metrics, and trusted formula context. It withheld the independently documented FK list and all raw rows/IDs. Codex CLI `gpt-6-luna` completed one call (19,310 prompt tokens, 1,833 completion tokens, 45.1 seconds). It correctly did not choose among the numeric overlaps and asked:

1. Whether `orders.EmployeeID` refers to an entity outside the supplied tables, since its overlap with product and supplier identifiers does not settle the meaning.
2. Whether `orders.ShipVia` is intended to identify `shippers.ShipperID`, since the observed complete overlap alone does not prove the semantic mapping.

The response passed the typed proposal shape but REFLEX stopped at the model's open questions, before source-field/derived-measure semantic validation. Therefore the run does not establish that Luna's unreviewed measure mapping would pass validation. REFLEX staged no candidate. That is the exact blocker: the authoring set omits the employee dimension, and the authoring context deliberately withholds the independent FK declaration needed to resolve the shipper alias. No second model call was made. The post-authoring evaluator then confirmed which candidate is documented by the SQL; this gold was not used to force or approve the Luna proposal.

The follow-up adds regression coverage for three overlapping numeric-looking target keys (one documented relationship, two false matches) and for keeping a formula separate from source-field mappings. Focused and full-suite test results are reported in the task completion note.

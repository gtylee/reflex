"""Render a package-bound REFLEX review report as an offline HTML dashboard."""

from __future__ import annotations

from html import escape
from typing import Any, Mapping, Sequence


def _text(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return format(value, ".5g")
    return escape(str(value), quote=True)


def _bar_table(rows: list[Mapping[str, Any]], *, label_key: str, count_key: str,
               headers: tuple[str, str], details_keys: Sequence[tuple[str, str]] = ()) -> str:
    largest = max((int(row[count_key]) for row in rows), default=0)
    header = "".join(f"<th>{_text(title)}</th>" for _, title in details_keys)
    body = []
    for row in rows:
        count = int(row[count_key])
        width = 100 * count / largest if largest else 0
        extra = "".join(f"<td>{_text(row.get(key))}</td>" for key, _ in details_keys)
        body.append(f'<tr><th scope="row">{_text(row[label_key])}</th>'
                    f'<td><span class="track" aria-hidden="true"><span class="bar"'
                    f' style="width:{width:.3f}%"></span></span><strong>{count}</strong></td>'
                    f'{extra}</tr>')
    return (f'<table><thead><tr><th>{_text(headers[0])}</th><th>{_text(headers[1])}</th>{header}'
            f'</tr></thead><tbody>{"".join(body)}</tbody></table>')


def _exemplar(item: Mapping[str, Any], labels: Mapping[str, str]) -> str:
    observed = item.get("feature_values") or {}
    reference = item.get("reference_values") or {}
    extra_reference = item.get("reference_details") or {}
    second = extra_reference.get("values") or {}
    scales = extra_reference.get("scales") or {}
    residuals = item.get("feature_residuals") or {}
    contributions = {row["feature"]: row["contribution"]
                     for row in item.get("feature_contributions", [])}
    names = list(observed) or list(contributions)
    rows = "".join(
        f'<tr><th>{_text(labels.get(name, name))}</th>'
        f'<td>{_text(observed.get(name))}</td><td>{_text(reference.get(name))}</td>'
        f'<td>{_text(contributions.get(name))}</td></tr>' for name in names)
    detail_rows = "".join(
        f'<tr><th>{_text(labels.get(name, name))}</th>'
        f'<td>{_text(second.get(name))}</td><td>{_text(scales.get(name))}</td>'
        f'<td>{_text(residuals.get(name))}</td></tr>' for name in names)
    evidence = item.get("supporting_event_ids") or []
    driver = labels.get(item["principal_driver"], item["principal_driver"])
    return (f'<article><h3>{_text(driver)}</h3><p>Case {_text(item.get("subject"))} · '
            f'{_text(item.get("group"))} · score {_text(item.get("score"))} '
            f'(cutoff {_text(item.get("threshold"))})</p>'
            f'<table><thead><tr><th>Feature</th><th>Observed</th>'
            f'<th>{_text(item.get("reference_label") or "Reference")}</th>'
            f'<th>Score contribution</th></tr></thead><tbody>{rows}</tbody></table>'
            f'<details><summary>Reference details and {len(evidence)} supporting events</summary>'
            f'<table><thead><tr><th>Feature</th><th>{_text(extra_reference.get("label") or "Secondary reference")}</th>'
            f'<th>Scale</th><th>Signed residual</th></tr></thead><tbody>{detail_rows}</tbody></table>'
            f'<p class="evidence">{_text(", ".join(str(value) for value in evidence))}</p></details>'
            f'<p class="note">{_text(item.get("contribution_semantics"))}</p></article>')


def render_lens_review_html(report: Mapping[str, Any]) -> str:
    """Make two descriptive bar charts and one evidence exemplar per principal driver.

    All fields come from the report contract; the renderer knows no dataset
    feature or peer definitions. Secondary references never appear by default.
    """
    lens = report["lens"]
    replay = report["replay"]
    driver_report = report["flag_drivers"]
    metadata = {row["name"]: row for row in report.get("feature_metadata", [])}
    labels = {name: row.get("label") or name for name, row in metadata.items()}
    exemplar_labels = {
        name: labels[name] + (f' ({row["unit"]})' if row.get("unit") else "")
        for name, row in metadata.items()
    }
    groups = [dict(row, observed_alert_rate=f'{row["observed_alert_rate"]:.2%}')
              for row in replay["groups"]]
    drivers = [{**row, "label": labels.get(row["feature"], row["feature"]),
                "share": (f'{row["share_of_explained_flag_score"]:.1%}'
                          if row["share_of_explained_flag_score"] is not None else "—")}
               for row in driver_report["features"]]
    group_chart = _bar_table(groups, label_key="group", count_key="alert_count",
                            headers=("Review group", "Flags"),
                            details_keys=[("row_count", "Observations"), ("observed_alert_rate", "Rate")])
    driver_chart = _bar_table(drivers, label_key="label", count_key="principal_flag_count",
                             headers=("Principal driver", "Flags"),
                             details_keys=[("share", "Share of explained score")])
    warnings = [row for row in report["calibration"]["groups"] if row.get("warning")]
    notes = "".join(f'<li>{_text(row["group"])}: {_text(row["alert_count"])} flags / '
                    f'{_text(row["row_count"])} calibration cases'
                    f' ({row["observed_rate"]:.2%} vs {row["requested_pooled_rate"]:.2%} target)</li>'
                    for row in warnings)
    scales = report.get("fit_diagnostics", {}).get("feature_scale_decisions", {})
    zero_spread = "".join(f'<li>{_text(labels.get(name, name))}: {_text(info["decision"])}; '
                          f'scale {_text(info["scale_used"])}</li>'
                          for name, info in scales.items() if info.get("robust_spread") == 0)
    exemplars = "".join(_exemplar(item, exemplar_labels) for item in report["flagged_examples_by_driver"])
    return f'''<!doctype html><html lang="en"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>REFLEX lens review</title><style>
body{{font:16px system-ui,sans-serif;background:#f5f7fa;color:#173049;max-width:1000px;margin:2rem auto;padding:0 1rem}}
section,article{{background:white;border:1px solid #d4dce5;border-radius:12px;padding:1.25rem;margin:1rem 0}}
h1,h2,h3{{margin:.2rem 0 .8rem}} table{{border-collapse:collapse;width:100%;margin:1rem 0}}
th,td{{text-align:left;vertical-align:middle;padding:.6rem;border-bottom:1px solid #e1e6ec}}
td strong{{display:inline-block;min-width:2em;text-align:right}} .track{{display:inline-block;background:#eef0f3;width:70%;height:.8rem;margin-right:.5em}}
.bar{{display:block;height:.8rem;background:#167d83}} .note,summary{{color:#4c6175}} .evidence{{overflow-wrap:anywhere;font-size:.8rem}}
details{{margin:.6rem 0}} summary{{cursor:pointer}} .warning{{border-left:4px solid #bf8400}}
</style><body><header><p>REFLEX · package-bound review</p><h1>{_text(lens["goal"])}</h1>
<p>Version <code>{_text(lens["lens_version"])}</code> · {replay["alert_count"]} flags /
{replay["observation_count"]} held-back observations</p></header>
<section><h2>Flags by review group</h2>{group_chart}
{f'<div class="warning"><h3>Calibration group warnings</h3><ul>{notes}</ul></div>' if notes else ''}
{f'<div class="warning"><h3>Explicit zero-spread scale decisions</h3><ul>{zero_spread}</ul></div>' if zero_spread else ''}
</section><section><h2>What drove the flags</h2>{driver_chart}
<p>{driver_report["attributed_flag_count"]} flags have a complete additive decomposition;
{driver_report["unattributed_flag_count"]} do not. {_text(driver_report["semantics"])}</p></section>
<h2>One example per principal driver</h2>{exemplars or '<p>No exact additive driver examples are available.</p>'}
<footer><p>{_text(" ".join(report["limitations"]))}</p></footer></body></html>'''

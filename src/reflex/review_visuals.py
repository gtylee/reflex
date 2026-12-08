"""Small, accessible charts driven by frozen review evidence, not model calls.

The application chooses the chart meaning and native units. These renderers
require explicit measured values; they do not infer baselines or categories.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from html import escape
from math import isfinite


def _e(value):
    return escape(str(value), quote=True)


def _number(value):
    if isinstance(value, bool) or not isinstance(value, (float, int)) or not isfinite(value) or value < 0:
        raise ValueError("chart values must be finite and nonnegative")
    return value


def _fmt(value):
    return f"{value:,}" if isinstance(value, int) else f"{value:,.1f}".rstrip("0").rstrip(".")


@dataclass(frozen=True)
class BarRow:
    label: str
    value: float
    detail: str = ""
    reference: float | None = None


@dataclass(frozen=True)
class BarChart:
    title: str
    rows: tuple[BarRow, ...]
    unit: str
    note: str
    maximum: float | None = None
    reference: float | None = None
    reference_label: str = ""
    cutoff: float | None = None
    cutoff_label: str = ""
    lollipop: bool = False

    def render(self):
        values = [_number(r.value) for r in self.rows]
        values += [_number(r.reference) for r in self.rows if r.reference is not None]
        values += [_number(v) for v in (self.reference, self.cutoff) if v is not None]
        if not self.rows:
            return ""
        scale = _number(self.maximum) if self.maximum is not None else (max(values, default=0) or 1)
        if scale < max(values) or scale <= 0:
            raise ValueError("chart scale must contain all observations and comparisons")
        def pos(value):
            return f"{value/scale*100:.6f}%"
        rows = []
        for row in self.rows:
            ref = row.reference if row.reference is not None else self.reference
            exact = f"{_fmt(row.value)} {_e(self.unit)}".strip()
            details = f'<small>{_e(row.detail)}</small>' if row.detail else ""
            marks = ""
            if ref is not None:
                marks += f'<i class="vc-ref" style="left:{pos(ref)}" aria-hidden="true"></i>'
                details += f'<small>Reference: {_fmt(ref)} {_e(self.unit)}</small>'
            if self.cutoff is not None:
                marks += f'<i class="vc-cutoff" style="left:{pos(self.cutoff)}" aria-hidden="true"></i>'
            style = "lollipop" if self.lollipop else "bar"
            rows.append(f'<li><div class="vc-row-label"><b>{_e(row.label)}</b><strong>{exact}</strong></div>'
                        f'<div class="vc-track" aria-hidden="true"><span class="vc-{style}" '
                        f'style="width:{pos(row.value)}"></span>{marks}</div>{details}</li>')
        legend = []
        if self.reference is not None or any(r.reference is not None for r in self.rows):
            legend.append(f'<span><i class="vc-legend-ref"></i>{_e(self.reference_label or "Reference")}</span>')
        if self.cutoff is not None:
            legend.append(f'<span><i class="vc-legend-cutoff"></i>{_e(self.cutoff_label or "Cutoff")} ({_fmt(self.cutoff)} {_e(self.unit)})</span>')
        return _figure(self.title, '<ul class="vc-rows">'+"".join(rows)+'</ul>'
                       + f'<div class="vc-scale"><span>0</span><span>{_fmt(scale)} {_e(self.unit)}</span></div>'
                       + '<div class="vc-legend">'+"".join(legend)+'</div>', self.note)


@dataclass(frozen=True)
class DotRow:
    label: str
    marked: int
    total: int


@dataclass(frozen=True)
class DotComparison:
    title: str
    rows: tuple[DotRow, ...]
    marked_label: str
    unmarked_label: str
    note: str

    def render(self):
        rows = []
        for row in self.rows:
            if (type(row.total) is not int or type(row.marked) is not int or
                    not 0 <= row.marked <= row.total <= 60 or row.total == 0):
                raise ValueError("dot comparison requires bounded exact integer counts")
            dots = ''.join('<span class="vc-dot '+('marked' if i < row.marked else 'unmarked')+'"></span>'
                           for i in range(row.total))
            rows.append(f'<div class="vc-dot-row"><div class="vc-row-label"><b>{_e(row.label)}</b>'
                        f'<strong>{row.marked}/{row.total} ({row.marked/row.total:.1%})</strong></div>'
                        f'<div class="vc-dots" aria-hidden="true">{dots}</div></div>')
        legend = (f'<div class="vc-legend"><span><i class="vc-dot marked"></i>{_e(self.marked_label)}</span>'
                  f'<span><i class="vc-dot unmarked"></i>{_e(self.unmarked_label)}</span></div>')
        return _figure(self.title, ''.join(rows)+legend, self.note)


@dataclass(frozen=True)
class FlowStage:
    label: str
    count: int
    detail: str = ""


@dataclass(frozen=True)
class FlowChart:
    title: str
    stages: tuple[FlowStage, ...]
    note: str

    def render(self):
        # Arrows show explicitly defined stages; counts need not all share a
        # unit (source records may map many-to-one into a review observation).
        nodes = []
        for stage in self.stages:
            if type(stage.count) is not int or stage.count < 0:
                raise ValueError("flow counts must be nonnegative integers")
            nodes.append(f'<li><strong>{stage.count:,}</strong><b>{_e(stage.label)}</b><small>{_e(stage.detail)}</small></li>')
        return _figure(self.title, '<ol class="vc-flow">'+''.join(nodes)+'</ol>', self.note)


@dataclass(frozen=True)
class PartitionChart:
    title: str
    parts: tuple[FlowStage, ...]
    note: str

    def render(self):
        if any(type(row.count) is not int or row.count < 0 for row in self.parts):
            raise ValueError("partition counts must be nonnegative integers")
        total = sum(row.count for row in self.parts)
        if total == 0:
            return ""
        segments = ''.join(f'<span class="vc-part part-{i%4}" style="width:{r.count/total*100:.8f}%"></span>'
                           for i,r in enumerate(self.parts))
        keys = ''.join(f'<li><i class="vc-part part-{i%4}"></i><b>{_e(r.label)}</b><strong>{r.count:,} ({r.count/total:.1%})</strong></li>'
                       for i,r in enumerate(self.parts))
        return _figure(self.title, f'<div class="vc-partition" aria-hidden="true">{segments}</div><ul class="vc-parts">{keys}</ul>', self.note)


@dataclass(frozen=True)
class TimePoint:
    start: str
    observed: float
    reference: float
    flagged: bool


@dataclass(frozen=True)
class TimeChart:
    title: str
    points: tuple[TimePoint, ...]
    unit: str
    observed_label: str
    reference_label: str
    note: str
    interval_seconds: int
    clock_label: str

    def render(self):
        if not self.points:
            return ""
        points = self.points
        times = [datetime.fromisoformat(p.start) for p in points]
        if any(b <= a for a,b in zip(times,times[1:])) or self.interval_seconds <= 0:
            raise ValueError("chart times must be strictly ordered with a positive interval")
        ymax = max(_number(v) for p in points for v in (p.observed,p.reference)) * 1.08 or 1
        span = max(self.interval_seconds,(times[-1]-times[0]).total_seconds())
        x = lambda t: 38+294*(t-times[0]).total_seconds()/span
        y = lambda v: 166-148*v/ymax
        chunks, current = [], []
        for t,p in zip(times,points):
            if current and t-current[-1][0] != timedelta(seconds=self.interval_seconds):
                chunks.append(current);current=[]
            current.append((t,p))
        if current: chunks.append(current)
        def series(field, color, dashed=False):
            return ''.join((f'<circle cx="{x(chunk[0][0]):.2f}" cy="{y(getattr(chunk[0][1],field)):.2f}" r="2" fill="{color}"/>'
                           if len(chunk)==1 else '<polyline fill="none" stroke="'+color+'" stroke-width="2.2" '+('stroke-dasharray="5 4" ' if dashed else '')+'points="'+
                           ' '.join(f'{x(t):.2f},{y(getattr(p,field)):.2f}' for t,p in chunk)+'"/>') for chunk in chunks)
        dots=''.join(f'<circle cx="{x(t):.2f}" cy="{y(p.observed):.2f}" r="3.8" fill="#b45423" stroke="white" stroke-width="1"/>' for t,p in zip(times,points) if p.flagged)
        svg=(f'<svg role="img" aria-label="{_e(self.title)}; {sum(p.flagged for p in points)} flagged points; exact data below" viewBox="0 0 344 193">'
             f'<path d="M38 12V166H332" fill="none" stroke="#b5c5ce"/><text x="3" y="17">{_fmt(ymax)}</text><text x="5" y="31">{_e(self.unit)}</text><text x="16" y="168">0</text>'
             +series('observed','#137a77')+series('reference','#657b90',True)+dots
             +f'<text x="38" y="184">{_e(times[0].strftime("%d %b %H:%M"))}</text><text text-anchor="end" x="332" y="184">{_e(times[-1].strftime("%d %b %H:%M"))} {_e(self.clock_label)}</text></svg>')
        legend=(f'<div class="vc-legend"><span><i class="vc-line"></i>{_e(self.observed_label)}</span>'
                f'<span><i class="vc-line ref"></i>{_e(self.reference_label)}</span><span><i class="vc-dot marked"></i>Marked hour</span></div>')
        data=''.join(f'<li>{_e(p.start)}: observed {_e(p.observed)} {_e(self.unit)}; reference {_e(p.reference)} {_e(self.unit)}; {"marked" if p.flagged else "not marked"}</li>' for p in points)
        return _figure(self.title, svg+legend+f'<details><summary>Exact plotted values ({_e(self.clock_label)})</summary><ul class="vc-exact">{data}</ul></details>', self.note)


def _figure(title, inner, note):
    return f'<figure class="vc-figure"><figcaption>{_e(title)}</figcaption>{inner}<p class="vc-note">{_e(note)}</p></figure>'


CHART_CSS = """
.vc-figure{background:#fff;border:1px solid #dce6eb;border-radius:12px;margin:12px 0;padding:13px;min-width:0;overflow-wrap:anywhere}
.vc-figure figcaption{font-size:1.05rem;font-weight:750;color:#193047;line-height:1.3;margin:0 0 10px}
.vc-note,.vc-figure small{font-size:.8rem;color:#4a6175;display:block;line-height:1.4;margin:6px 0 0}
.vc-rows,.vc-flow,.vc-parts,.vc-exact{list-style:none;padding:0;margin:0}.vc-rows li{margin:0 0 10px}.vc-row-label{display:flex;justify-content:space-between;align-items:baseline;gap:8px;font-size:.86rem}.vc-row-label strong{text-align:right;flex-shrink:0;font-variant-numeric:tabular-nums}
.vc-track{position:relative;height:12px;background:#edf3f5;border-radius:4px;margin-top:6px}.vc-bar,.vc-lollipop{display:block;position:absolute;background:#237e81;height:100%;border-radius:4px}.vc-lollipop{height:3px;top:4.5px}.vc-lollipop:after{content:'';position:absolute;right:-4px;top:-3px;width:9px;height:9px;background:#176d70;border:1px solid white;border-radius:50%}
.vc-ref,.vc-cutoff{position:absolute;top:-3px;bottom:-3px;border-left:2px dashed #657b90}.vc-cutoff{border-left:2px solid #ac582c}.vc-scale,.vc-legend{display:flex;justify-content:space-between;gap:8px;color:#4a6175;font-size:.74rem}.vc-legend{justify-content:flex-start;flex-wrap:wrap;margin-top:8px}.vc-legend span{display:inline-flex;align-items:center;gap:5px}.vc-legend-ref,.vc-legend-cutoff{display:inline-block;height:10px;border-left:2px dashed #657b90}.vc-legend-cutoff{border-left:2px solid #ac582c}
.vc-dot-row{margin:10px 0}.vc-dots{display:grid;grid-template-columns:repeat(12,minmax(0,1fr));gap:4px;margin:7px 0}.vc-dot{display:inline-block;width:12px;height:12px;border-radius:50%;background:#d4dfe5;border:1px solid #8ba0af}.vc-dots .vc-dot{width:100%;height:auto;aspect-ratio:1}.vc-dot.marked{background:#b15b2f;border-color:#9b4c26}.vc-partition{height:16px;display:flex;border-radius:5px;overflow:hidden;background:#ecf0f3}.vc-part{display:inline-block;flex-shrink:0}.part-0{background:#aabac7}.part-1{background:#2b8183}.part-2{background:#b15b2f}.part-3{background:#78658c}.vc-parts li{display:grid;grid-template-columns:12px minmax(0,1fr) auto;gap:6px;align-items:center;font-size:.8rem;margin:8px 0}.vc-parts i{height:10px;width:10px;border-radius:2px}.vc-parts strong{text-align:right}
.vc-flow li{background:#eff5f6;border:1px solid #dce6eb;border-radius:8px;padding:9px;position:relative;text-align:center}.vc-flow li+li{margin-top:19px}.vc-flow li+li:before{content:'↓';position:absolute;top:-23px;left:calc(50% - 7px);color:#557684;font-size:1.15rem}.vc-flow strong{font-size:1.25rem;color:#116b65;margin-right:5px}.vc-flow b{font-size:.85rem}.vc-flow small{margin:2px 0 0}.vc-figure svg{width:100%;height:auto;background:#f7fafb;border-radius:8px}.vc-figure svg text{font-size:9px;fill:#405d72}.vc-line{width:16px;border-top:3px solid #137a77}.vc-line.ref{border-top:2px dashed #657b90}.vc-exact li{font-size:.8rem;margin:5px 0;overflow-wrap:anywhere}
@media(min-width:640px){.vc-flow{display:flex;gap:20px}.vc-flow li{flex:1}.vc-flow li+li{margin-top:0}.vc-flow li+li:before{content:'→';top:calc(50% - 15px);left:-19px}}
@media(max-width:360px){.vc-figure{padding:10px}.vc-row-label{font-size:.8rem}.vc-row-label strong{max-width:45%;overflow-wrap:anywhere}.vc-parts li{font-size:.76rem}}
"""

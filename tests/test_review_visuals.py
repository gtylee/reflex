"""Charts must represent saved evidence faithfully, not invent comparisons."""
import pytest
from reflex.review_visuals import BarChart, BarRow, DotComparison, DotRow, FlowChart, FlowStage, PartitionChart, TimeChart, TimePoint


def test_bar_values_references_and_axis():
    h = BarChart("Orders",(BarRow("Order 1",35),),"days","Compare prior records",
                 reference=7,cutoff=29,cutoff_label="Above",maximum=40).render()
    assert "35 days" in h and "Reference: 7 days" in h and "Above (29 days)" in h
    assert "87.500000%" in h and "17.500000%" in h and "72.500000%" in h
    with pytest.raises(ValueError):
        BarChart("Orders",(BarRow("Order 1",35),),"days","",maximum=30).render()


def test_rate_chart_uses_actual_denominator_label():
    h=BarChart("Rate",(BarRow("Group 4",100*88/530,"88 of 530 applications"),),"%","",maximum=20,lollipop=True).render()
    assert "16.6 %" in h and "88 of 530 applications" in h and 'vc-lollipop' in h


def test_dots_and_partition_exact_counts():
    h=DotComparison("Coverage",(DotRow("A",10,12),DotRow("B",4,12)),"Tagged","Other","One per record").render()
    assert h.count('class="vc-dot marked"')==15 # fourteen actual marks and one legend icon
    assert h.count('class="vc-dot unmarked"')==11
    assert "10/12 (83.3%)" in h and "4/12 (33.3%)" in h
    with pytest.raises(ValueError):
        DotComparison("Invalid",(DotRow("A",13,12),),"Tagged","Other","").render()
    h=PartitionChart("Coverage",(FlowStage("Abstain",238),FlowStage("Clear",41),FlowStage("Marked",1)),"Exact counts").render()
    assert "238 (85.0%)" in h and "41 (14.6%)" in h and "1 (0.4%)" in h


def test_flow_different_units_and_time_gap_are_explicit():
    h=FlowChart("Order flow",(FlowStage("Rows",6),FlowStage("Orders",2)),"Different units.").render()
    assert "6</strong><b>Rows" in h and "2</strong><b>Orders" in h
    chart=TimeChart("Recorded",(TimePoint("2021-01-01T01:00:00+00:00",8,4,True),
                                TimePoint("2021-01-01T02:00:00+00:00",9,4,False),
                                TimePoint("2021-01-01T06:00:00+00:00",3,4,False)),"bp","Observed","Past-only", "Gap exists",3600,"UTC")
    h=chart.render()
    assert h.count("<polyline") == 2 # two series for first contiguous run, no bridging gap
    assert h.count("<circle") == 3 # two singleton series points plus marked hour
    assert "2021-01-01T06:00:00+00:00" in h and "Past-only" in h
    with pytest.raises(ValueError):
        TimeChart("Invalid",chart.points[::-1],"bp","Observed","Past","",3600,"UTC").render()

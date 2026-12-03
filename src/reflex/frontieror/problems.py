"""Public practice-problem catalog and schema-faithful synthetic instances.

The challenge's public files and checkers require sign-in, so no account or
submission is created here. Synthetic records use the published JSON shapes.
"""

from __future__ import annotations

import math
import random
from typing import Any


PROBLEMS = {
    "cordeau2006": {"name": "Dial-a-Ride Problem", "sense": "min", "family": "routing", "paper": "Cordeau (2006)"},
    "fischetti1998": {"name": "Orienteering Problem", "sense": "max", "family": "routing", "paper": "Fischetti, Salazar González & Toth (1998)"},
    "barnhart2000": {"name": "Origin-Destination Integer Multicommodity Flow", "sense": "min", "family": "network design", "paper": "Barnhart, Hane & Vance (2000)"},
    "hoffman1993": {"name": "Set Partitioning for Airline Crew Scheduling", "sense": "min", "family": "scheduling", "paper": "Hoffman & Padberg (1993)"},
    "bodur2017": {"name": "Stochastic Capacitated Facility Location", "sense": "min", "family": "stochastic location", "paper": "Bodur, Dash, Günlük & Luedtke (2016)"},
    "nagy2015": {"name": "Vehicle Routing with Divisible Deliveries and Pickups", "sense": "min", "family": "routing", "paper": "Nagy et al. (2013)"},
}


def synthetic_instances(seed: int = 23) -> dict[str, dict[str, Any]]:
    """Return one tiny deterministic instance per published schema."""
    rng = random.Random(seed)
    # Coordinates and windows are deliberately small so feasibility can be audited.
    px=rng.randint(1,4); dx=px+rng.randint(1,4)
    darp_nodes = [
        {"node_id": 0, "x": 0, "y": 0, "earliest_time": 0, "latest_time": 100, "service_duration": 0, "load": 0, "node_type": "origin_depot"},
        {"node_id": 1, "x": px, "y": 0, "earliest_time": 0, "latest_time": 50, "service_duration": 1, "load": 1, "node_type": "pickup", "user_id": 0, "paired_node": 2, "request_type": "outbound"},
        {"node_id": 2, "x": dx, "y": 0, "earliest_time": 0, "latest_time": 70, "service_duration": 1, "load": -1, "node_type": "dropoff", "user_id": 0, "paired_node": 1, "request_type": "outbound"},
        {"node_id": 3, "x": 0, "y": 0, "earliest_time": 0, "latest_time": 100, "service_duration": 0, "load": 0, "node_type": "destination_depot"},
    ]
    darp = {"num_vehicles": 1, "num_users": 1, "vehicle_capacity": 2, "maximum_ride_time": 20, "num_nodes": 4, "nodes": darp_nodes, "maximum_route_duration": 100}
    opcoords=[]
    while len(opcoords)<4:
        point=(rng.randint(0,6),rng.randint(0,6))
        if point not in opcoords: opcoords.append(point)
    op = {"n": 4, "depot": 1, "t0": 25, "prizes": {"1": 0, **{str(i):rng.randint(3,10) for i in range(2,5)}}, "travel_times": {f"({i},{j})": int(math.ceil(math.dist(opcoords[i-1],opcoords[j-1]))) for i in range(1,5) for j in range(i+1,5)}}
    od = {"network": {"num_nodes": 3, "num_arcs": 4, "nodes": [0, 1, 2], "arcs": [
        {"arc_id": 0, "from_node": 0, "to_node": 1, "capacity": 3, "cost": 0}, {"arc_id": 1, "from_node": 1, "to_node": 2, "capacity": 3, "cost": 0},
        {"arc_id": 2, "from_node": 0, "to_node": 2, "capacity": 2, "cost": 0}, {"arc_id": 3, "from_node": 0, "to_node": 1, "capacity": 3, "cost": 0}],},
        "commodities": {"num_commodities": 2, "commodity_list": [{"commodity_id": 0, "origin": 0, "destination": 2, "demand": rng.randint(1,2), "revenue": rng.randint(6,11), "artificial_arc_cost": 9}, {"commodity_id": 1, "origin": 0, "destination": 2, "demand": rng.randint(1,2), "revenue": rng.randint(4,8), "artificial_arc_cost": 5}]}, "objective": "minimize"}
    spp = {"dimensions": {"num_rows": 3, "num_cols": 4}, "cost_vector": [rng.randint(2,9) for _ in range(4)], "constraint_matrix_A": {"columns": [[0, 1], [2], [0], [1, 2]]}, "has_base_constraints": False, "base_constraints": {"num_bases": 0, "num_constraints": 0, "D_matrix": {"rows": []}, "lower_bounds_d1": [], "upper_bounds_d2": []}}
    facs = [{"id": i, "opening_cost": rng.randint(4,9), "capacity": 15, "location_x": rng.randint(0,8), "location_y": rng.randint(0,8)} for i in range(2)]
    customers = [{"id": j, "deterministic_demand": 3 + j, "demand_std_fraction": .1, "location_x": rng.randint(0,8), "location_y": rng.randint(0,8)} for j in range(3)]
    costs = [[math.dist((f["location_x"], f["location_y"]), (c["location_x"], c["location_y"])) for c in customers] for f in facs]
    scenarios = [{"id": 0, "probability": .5, "demands": [3, 4, 5]}, {"id": 1, "probability": .5, "demands": [4, 3, 5]}]
    scflp = {"num_facilities": 2, "num_customers": 3, "num_scenarios": 2, "capacity_factor": 1.1, "variance_level": "normal", "facilities": facs, "customers": customers, "transportation_costs": costs, "scenarios": scenarios}
    coords = [(0, 0)] + [(rng.randint(1, 8), rng.randint(0, 6)) for _ in range(3)]
    dmat = [[int(math.floor(math.dist(a, b) + .5)) for b in coords] for a in coords]
    vrp = {"num_customers": 3, "vehicle_capacity": 5, "depot": {"id": 0, "x": 0, "y": 0}, "customers": [
        {"id": i, "x": coords[i][0], "y": coords[i][1], "delivery_demand": d, "pickup_demand": p} for i, (d, p) in enumerate([(2, 1), (3, 2), (1, 2)], 1)], "distance_matrix": dmat}
    return {"cordeau2006": darp, "fischetti1998": op, "barnhart2000": od, "hoffman1993": spp, "bodur2017": scflp, "nagy2015": vrp}


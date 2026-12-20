"""Crew formation: which volunteers can work on which plan day, with which vehicle.

Volunteers with their own vehicle start and end at home. Available volunteers WITHOUT a vehicle may drive an idle
donation-centre vehicle (assumption, configurable): an assignment problem maximises capacity within a commute limit.
Their routes start and end at that centre; the commute itself is not modelled.
"""
from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd
from scipy.optimize import linear_sum_assignment

from ..common import window
from ..schemas import PlanningSnapshot
from .distance_matrix import TravelMatrix


@dataclass
class Crew:
    volunteer_id: str
    base: str                 # matrix id where routes start and end
    vehicle: str              # bicycle | two_wheeler | car | van | centre_vehicle
    capacity: float
    shift: tuple[int, int]    # minutes of day
    hours: float              # total working hours in the planning window
    max_km: float
    availability: str

    def works_on(self, date: pd.Timestamp) -> bool:
        weekend = date.day_of_week >= 5
        return not (self.availability == "weekdays" and weekend) and not (self.availability == "weekends" and not weekend)


def plan_dates(s: PlanningSnapshot) -> list[pd.Timestamp]:
    return list(pd.date_range(s.plan_start_date, periods=s.days))


def form_crews(s: PlanningSnapshot, m: TravelMatrix, cfg: dict) -> list[Crew]:
    vc = cfg["volunteers"]
    dates = plan_dates(s)
    crews, drivers = [], []
    for v in s.volunteers:
        if v.status != "available" or v.hours_in_window <= 0 or not np.isfinite(m.time_min[m.pos[v.volunteer_id]]).sum() > 1:
            continue
        c = Crew(v.volunteer_id, v.volunteer_id, v.vehicle_type, v.capacity_units, window(vc["shifts"][v.availability]),
                 v.hours_in_window, vc["max_daily_km"].get(v.vehicle_type, 0), v.availability)
        if not any(c.works_on(d) for d in dates):
            continue
        (crews if v.vehicle_type != "none" and v.capacity_units > 0 else drivers).append(c)
    slots = [(c.centre_id, c.vehicle_capacity_units / c.vehicle_count) for c in s.centres for _ in range(c.vehicle_count)]
    if vc["use_centre_vehicles"] and drivers and slots:
        km = np.array([[m.km(d.volunteer_id, c) for c, _ in slots] for d in drivers])
        cap = np.array([q for _, q in slots])
        hrs = np.array([d.hours for d in drivers])
        score = np.where(km <= vc["max_driver_commute_km"], cap[None] * hrs[:, None] - km, -1e6)
        for i, j in zip(*linear_sum_assignment(-score)):
            if score[i, j] > -1e5:
                d = drivers[i]
                crews.append(Crew(d.volunteer_id, slots[j][0], "centre_vehicle", float(cap[j]), d.shift, d.hours,
                                  vc["max_daily_km"]["centre_vehicle"], d.availability))
    return sorted(crews, key=lambda c: c.volunteer_id)


def fleet_capacity_minutes(crews: list[Crew], s: PlanningSnapshot, cfg: dict) -> float:
    """Usable capacity-minutes in the window: Σ capacity × working minutes × efficiency."""
    dates, tot = plan_dates(s), 0.0
    for c in crews:
        per_day = min(cfg["volunteers"]["max_daily_hours"] * 60, c.shift[1] - c.shift[0])
        tot += c.capacity * min(c.hours * 60, per_day * sum(c.works_on(d) for d in dates))
    return tot * cfg["solver"]["transport_efficiency"]

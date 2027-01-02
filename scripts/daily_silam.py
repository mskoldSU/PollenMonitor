"""Validate complete UTC forecast days and aggregate SILAM pollen grids."""
from datetime import datetime, timedelta, timezone
import re

import numpy as np


HORIZONS = {"regional": 2, "europe": 5}


def run_time(source):
    match = re.search(r"_(\d{10})\.nc4$", source)
    if not match:
        raise ValueError(f"Unrecognized SILAM run URL: {source}")
    run = datetime.strptime(match[1], "%Y%m%d%H").replace(tzinfo=timezone.utc)
    if run.hour != 0:
        raise ValueError(f"Expected a 00 UTC SILAM run: {run.isoformat()}")
    return run


def complete_days(source, dates, region):
    """Return exact endpoint indices for every required full UTC forecast day."""
    run = run_time(source)
    if region not in HORIZONS:
        raise ValueError(f"Unknown SILAM region: {region}")
    actual = [datetime(d.year, d.month, d.day, d.hour, d.minute, d.second,
                       tzinfo=timezone.utc) for d in dates]
    if any(b - a != timedelta(hours=1) for a, b in zip(actual, actual[1:])):
        raise ValueError("SILAM time axis is not hourly and contiguous")
    result = []
    for offset in range(HORIZONS[region]):
        day = run + timedelta(days=offset)
        endpoints = [day + timedelta(hours=h) for h in range(1, 25)]
        try:
            start = actual.index(endpoints[0])
        except ValueError as error:
            raise ValueError(f"Missing complete UTC forecast day {day:%Y-%m-%d}") from error
        if actual[start:start + 24] != endpoints:
            raise ValueError(f"Incomplete UTC forecast day {day:%Y-%m-%d}: expected hours +1 through +24")
        result.append((day, start, start + 24))
    return result


def aggregate_day(concentration, heat_sum, pollen_left):
    """Mean concentration over available hours; state variables use endpoint +24.

    Values are Float32; exact zero remains zero. Missing concentration hours are
    omitted from the mean, but a cell with no valid concentration stays missing.
    Heat and pollen-left are never summed or interpolated: only endpoint +24 is used.
    """
    c = np.ma.asarray(concentration, dtype=np.float32).filled(np.nan)
    h = np.ma.asarray(heat_sum, dtype=np.float32).filled(np.nan)
    p = np.ma.asarray(pollen_left, dtype=np.float32).filled(np.nan)
    if c.ndim != 3 or c.shape[0] != 24 or h.shape != c.shape or p.shape != c.shape:
        raise ValueError("Daily aggregation requires three matching 24 x y x grids")
    finite = np.isfinite(c)
    count = finite.sum(axis=0)
    total = np.where(finite, c, 0).sum(axis=0, dtype=np.float64)
    mean = np.full(c.shape[1:], np.nan, dtype=np.float32)
    np.divide(total, count, out=mean, where=count > 0, casting="unsafe")
    return np.stack((mean, h[23], p[23])).astype("<f4", copy=False)

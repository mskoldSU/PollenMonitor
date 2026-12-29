"""Archive Open-Meteo station weather separately from pollen and SILAM."""

import argparse
import gzip
import json
import math
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from station_pollen import write_json

FORECAST = "https://api.open-meteo.com/v1/forecast"
ARCHIVE = "https://archive-api.open-meteo.com/v1/archive"
VARIABLES = {
    "temperature_2m": "°C", "relative_humidity_2m": "%",
    "precipitation_probability": "%", "vapour_pressure_deficit": "kPa",
    "wind_speed_10m": "m/s", "rain": "mm", "cloud_cover_low": "%",
    "wind_direction_10m": "°", "wind_gusts_10m": "m/s",
    "direct_radiation": "W/m²", "weather_code": "wmo code",
    "precipitation": "mm",
}
SOURCES = {"era5": "ERA5 reanalysis", "recent": "Open-Meteo recent model data",
           "forecast": "Open-Meteo forecast"}
SOURCE_INDEX = {source: i for i, source in enumerate(SOURCES)}
PROBABILITY = list(VARIABLES).index("precipitation_probability")
PAST_DAYS = 10
FORECAST_DAYS = 16
BATCH_SIZE = 4
HOUR = timedelta(hours=1)


def request(endpoint, params, *, timeout=80, attempts=3):
    url = f"{endpoint}?{urlencode(params)}"
    for attempt in range(attempts):
        try:
            headers = {"Accept": "application/json", "User-Agent": "PollenMonitor station archive"}
            with urlopen(Request(url, headers=headers), timeout=timeout) as response:
                return json.load(response)
        except (URLError, OSError, ValueError) as error:
            if isinstance(error, HTTPError) and error.code not in (408, 429, 500, 502, 503, 504):
                raise
            if attempt == attempts - 1:
                raise
            delay = 2 ** (attempt + 1)
            if isinstance(error, HTTPError):
                retry = error.headers.get("Retry-After", "")
                if retry.isdecimal():
                    if int(retry) > 30:
                        raise
                    delay = max(delay, int(retry))
            time.sleep(delay)


def midnight(day):
    return datetime.combine(day, datetime.min.time(), timezone.utc)


def key_for(hour):
    return str(int((hour - midnight(date(hour.year, 1, 1))) / HOUR))


def load_batch(fetch, stations, endpoint, start, end):
    selected = [k for k in VARIABLES if endpoint == FORECAST or k != "precipitation_probability"]
    params = {
        "latitude": ",".join(str(item["latitude"]) for _, item in stations),
        "longitude": ",".join(str(item["longitude"]) for _, item in stations),
        "hourly": ",".join(selected), "timezone": "GMT", "wind_speed_unit": "ms",
        "start_date": start, "end_date": end,
    }
    if endpoint == ARCHIVE:
        params["models"] = "era5"
    response = fetch(endpoint, params)
    sites = response if isinstance(response, list) else [response]
    if len(sites) != len(stations):
        raise ValueError(f"Expected {len(stations)} response locations, got {len(sites)}")
    length = 24 * ((end - start).days + 1)
    first = midnight(start)
    hours = [first + i * HOUR for i in range(length)]
    expected = [hour.strftime("%Y-%m-%dT%H:%M") for hour in hours]
    result = {}
    for (station, item), site in zip(stations, sites):
        if site["utc_offset_seconds"] != 0 or site["hourly"]["time"] != expected:
            raise ValueError(f"{station}: missing or misaligned UTC hours")
        if abs(site["latitude"] - item["latitude"]) > 0.6 or abs(site["longitude"] - item["longitude"]) > 0.9:
            raise ValueError(f"{station}: unexpected model grid coordinates")
        values = []
        for variable, unit in VARIABLES.items():
            raw = site["hourly"].get(variable)
            if variable not in selected or raw is None:
                values.append([None] * length)
                continue
            if site["hourly_units"].get(variable) != unit or len(raw) != length:
                raise ValueError(f"{station}: unexpected units or length for {variable}")
            if any(value is not None and (type(value) not in (int, float) or not math.isfinite(value))
                   for value in raw):
                raise ValueError(f"{station}: invalid {variable} values")
            values.append(raw)
        result[station] = zip(hours, zip(*values))
    return result


def store(data, station, hour, source, stamp, values):
    if all(value is None for value in values):
        return
    series = data.setdefault(str(hour.year), {}).setdefault(station, {}).setdefault(source, {})
    key = key_for(hour)
    old = series.get(key)
    # Keep one coherent row (and timestamp) when a response drops any prior value.
    if old and (source == "firstDay" or any(a is not None and b is None for a, b in zip(old[1:], values))):
        return
    series[key] = [stamp, *values]


def missing_archive_start(data, year, stations, end, today):
    first = date(year, 1, 1)
    # Revisit the recent overlap to replace preliminary values and bridge the ERA5 lag.
    revisit = max(first, today - timedelta(days=14))
    start = revisit if revisit <= end else end + timedelta(days=1)
    length = 24 * ((end - first).days + 1)
    for station, _ in stations:
        series = data.get(str(year), {}).get(station, {}).get("era5", {})
        gap = next((i for i in range(length) if str(i) not in series or series[str(i)][-1] is None), None)
        if gap is not None:
            start = min(start, first + timedelta(days=gap // 24))
    return start


def refresh(data, meta, fetch, now, clock=None):
    today = now.date()
    requested = sorted({today.year, *(int(year) for year in meta["years"] if int(year) >= 1940)})
    locations = [(station, item) for station, item in sorted(meta["stations"].items())
                 if all(isinstance(item.get(k), (int, float)) for k in ("latitude", "longitude"))]
    if not locations:
        raise ValueError("No station coordinates are available")
    successes = 0
    next_request = 0

    def ingest(batch, endpoint, start, end):
        nonlocal successes, next_request
        if clock:
            delay = next_request - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            # Budget up to eight weighted calls/second, below the public minute limit.
            days = (end - start).days + 1
            weight = len(batch) * max(1, days / 14) * (1.1 if endpoint == FORECAST else 1)
            next_request = time.monotonic() + weight / 8
        try:
            result = load_batch(fetch, batch, endpoint, start, end)
        except (URLError, OSError, KeyError, TypeError, ValueError) as error:
            print(f"Weather source failed ({endpoint}, {start} to {end}, {len(batch)} stations): {error}",
                  flush=True)
            return
        retrieved = (clock() if clock else now).astimezone(timezone.utc)
        stamp = retrieved.isoformat(timespec="seconds")
        count = 0
        for station, rows in result.items():
            for hour, values in rows:
                if all(value is None for value in values):
                    continue
                count += 1
                source = "era5" if endpoint == ARCHIVE else ("forecast" if hour >= retrieved else "recent")
                store(data, station, hour, source, stamp, values)
                if source == "forecast" and hour <= retrieved + timedelta(days=1):
                    store(data, station, hour, "firstDay", stamp, values)
        print(f"{endpoint}, {start} to {end}: {count:,} populated station hours", flush=True)
        successes += count > 0

    for offset in range(0, len(locations), BATCH_SIZE):
        batch = locations[offset:offset + BATCH_SIZE]
        ingest(batch, FORECAST, today - timedelta(days=PAST_DAYS), today + timedelta(days=FORECAST_DAYS - 1))
        for year in requested:
            end = min(date(year, 12, 31), today - timedelta(days=6))
            if end.year != year:
                continue
            start = missing_archive_start(data, year, batch, end, today)
            if start <= end:
                ingest(batch, ARCHIVE, start, end)
    if not successes:
        raise ValueError("No Open-Meteo batch returned a usable hour")
    return data


def publish(data, dest):
    years = {}
    forecast_through = {}
    for year, sites in data.items():
        years[year] = sorted(station for station, streams in sites.items()
                             if any(streams.get(source) for source in SOURCES))
        for station in years[year]:
            streams = sites[station]
            for index, row in streams.get("forecast", {}).items():
                timestamp = (midnight(date(int(year), 1, 1)) + int(index) * HOUR).isoformat()
                horizon = forecast_through.setdefault(station, {})
                for variable, value in zip(VARIABLES, row[1:]):
                    if value is not None and timestamp > horizon.get(variable, ""):
                        horizon[variable] = timestamp
            # By hour: supersede stored forecasts with recent model data, then ERA5.
            by_hour = {}
            for source in ("forecast", "recent", "era5"):
                for index, row in streams.get(source, {}).items():
                    hour = int(index)
                    prior = by_hour.get(hour)
                    # Preserve a more complete lower-priority row during a partial response.
                    # ERA5 does not define precipitation probability.
                    if prior and any(
                        old is not None and new is None and (source != "era5" or i != PROBABILITY)
                        for i, (old, new) in enumerate(zip(prior[1][1:], row[1:]))
                    ):
                        continue
                    by_hour[hour] = (source, row)
            start, end = min(by_hour), max(by_hour)
            retrievals = []
            retrieval_index = {}
            rows = []
            for hour in range(start, end + 1):
                if hour not in by_hour:
                    rows.append(None)
                    continue
                source, (stamp, *values) = by_hour[hour]
                if stamp not in retrieval_index:
                    retrieval_index[stamp] = len(retrievals)
                    retrievals.append(stamp)
                rows.append([SOURCE_INDEX[source], retrieval_index[stamp], *values])
            write_json(dest / year / station / "weather.json", {
                "schema": 1, "year": int(year), "regionId": station, "firstHour": start,
                "retrievedAt": retrievals, "hours": rows,
            })
    if years:
        write_json(dest / "weather-metadata.json", {
            "schema": 1, "years": years, "variables": list(VARIABLES),
            "units": VARIABLES, "sources": list(SOURCES.values()),
            "provider": "Open-Meteo", "license": "https://creativecommons.org/licenses/by/4.0/",
            "timeZone": "UTC", "endpoints": [FORECAST, ARCHIVE], "forecastThrough": forecast_through,
        })

def load_archive(path):
    with gzip.open(path, "rt", encoding="utf-8") as file:
        snapshot = json.load(file)
    if snapshot["schema"] != 1:
        raise ValueError("Unsupported weather archive schema")
    data = snapshot["years"]
    if snapshot["variables"] == list(VARIABLES)[:-1]:
        for sites in data.values():
            for streams in sites.values():
                for rows in streams.values():
                    for row in rows.values():
                        row.append(None)
    elif snapshot["variables"] != list(VARIABLES):
        raise ValueError("Unsupported weather variable schema")
    return data


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--site", required=True, type=Path)
    parser.add_argument("--stations", type=Path, help="Pollenrapporten metadata.json")
    parser.add_argument("--publish-only", action="store_true")
    args = parser.parse_args()
    data = {}
    if args.archive.exists():
        data = load_archive(args.archive)
    elif args.publish_only:
        parser.error("Cannot publish a missing weather archive")
    if not args.publish_only:
        if not args.stations:
            parser.error("--stations is required to fetch Open-Meteo data")
        metadata = json.loads(args.stations.read_text(encoding="utf-8"))
        try:
            now = datetime.now(timezone.utc)
            refresh(data, metadata, request, now, lambda: datetime.now(timezone.utc))
        except ValueError as error:
            print(f"Weather refresh failed: {error}", flush=True)
            return 1
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.archive.with_suffix(".tmp")
        with gzip.open(temporary, "wt", encoding="utf-8", compresslevel=5) as file:
            json.dump({"schema": 1, "variables": list(VARIABLES), "years": data}, file,
                      ensure_ascii=False, separators=(",", ":"))
        os.replace(temporary, args.archive)
    publish(data, args.site)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

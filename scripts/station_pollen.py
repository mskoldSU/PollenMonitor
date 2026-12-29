"""Archive daily Pollenrapporten observations and export a static station viewer."""

import argparse
import gzip
import json
import os
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import UUID
from zoneinfo import ZoneInfo

API = "https://api.pollenrapporten.se/v1"
STOCKHOLM = ZoneInfo("Europe/Stockholm")
PAGE_SIZE = 10000
SOURCE = {
    "name": "Palynological Laboratory, Swedish Museum of Natural History",
    "api": API + "/pollen-count",
    "license": "https://creativecommons.org/licenses/by-sa/4.0/",
    "timeZone": "Europe/Stockholm",
    "units": "particles/m³",
}


class SourceError(ValueError):
    """The source request failed or could not be verified."""


def request(endpoint, params):
    url = f"{API}/{endpoint}?{urlencode(params)}"
    for attempt in range(3):
        try:
            headers = {"Accept": "application/json", "User-Agent": "PollenMonitor station archive"}
            with urlopen(Request(url, headers=headers), timeout=25) as response:
                return json.load(response)
        except (HTTPError, URLError, OSError, ValueError) as error:
            retryable = not isinstance(error, HTTPError) or error.code in (408, 429, 500, 502, 503, 504)
            retry_after = error.headers.get("Retry-After", "") if isinstance(error, HTTPError) else ""
            if attempt == 2 or not retryable:
                raise SourceError(f"{endpoint} {params}: {error}") from error
            delay = min(30, int(retry_after)) if retry_after.isdecimal() else 2 ** (attempt + 1)
            print(f"{endpoint}: attempt {attempt + 1} failed ({error}), retrying in {delay}s", flush=True)
            time.sleep(delay)


def pages(fetch, endpoint, *, limit=100, **filters):
    offset = 0
    total = None
    previous_page = None
    for _ in range(1000):
        payload = fetch(endpoint, {**filters, "offset": offset, "limit": limit})
        meta, items = payload["_meta"], payload["items"]
        reported = meta["totalRecords"]
        if total is None:
            total = reported
        if (type(total) is not int or total < 0 or reported != total or
                meta["offset"] != offset or meta["count"] != len(items) or
                len(items) > limit or offset + len(items) > total or
                (not items and offset < total) or items == previous_page):
            raise SourceError(f"{endpoint}: inconsistent pagination at offset {offset} of {total}")
        yield from items
        previous_page = items
        offset += len(items)
        if offset == total:
            return
    raise SourceError(f"{endpoint}: exceeded the pagination limit")


def api_id(raw):
    return str(UUID(raw))


def catalogs(fetch):
    stations = {}
    regions = set()
    for row in pages(fetch, "regions"):
        key = api_id(row["id"])
        if key in regions:
            raise SourceError(f"Duplicate region {key}")
        regions.add(key)
        lat, lon = row["latitude"], row["longitude"]
        if lat is None and lon is None and row["name"] == "Sverige":
            continue  # National forecast region, not a trap location.
        lat = None if lat is None else float(lat)
        lon = None if lon is None else float(lon)
        if ((lat is not None and not -90 <= lat <= 90) or
                (lon is not None and not -180 <= lon <= 180)):
            raise SourceError(f"Invalid coordinates for {key}")
        stations[key] = {"name": row["name"], "latitude": lat, "longitude": lon}
    taxa = {}
    for row in pages(fetch, "pollen-types"):
        key = api_id(row["id"])
        if key in taxa:
            raise SourceError(f"Duplicate taxon {key}")
        taxa[key] = {
            "name": row["name"], "hasPollenCounts": row["hasPollenCounts"],
            "upperBounds": [row.get(f"threshold{level}") for level in
                            ("Low", "Medium", "High", "VeryHigh")],
        }
    if not stations or not taxa:
        raise SourceError("Station or taxon catalog was empty")
    return stations, taxa, regions


def observations(fetch, start, end, stations, taxa, regions):
    records = {}
    for row in pages(fetch, "pollen-count", limit=PAGE_SIZE, start_date=start, end_date=end):
        station, taxon = api_id(row["regionId"]), api_id(row["pollenId"])
        day = datetime.fromisoformat(row["date"]).date()
        if station not in regions or taxon not in taxa or not start <= day <= end:
            raise SourceError(f"Unexpected observation {station}/{taxon}/{day}")
        value = row["dailyCount"]
        if type(row["technicalError"]) is not bool or (
            value is not None and (type(value) is not int or value < 0)
        ):
            raise SourceError(f"Invalid observation {station}/{taxon}/{day}")
        if row["technicalError"]:
            value = None
        if station not in stations:
            continue
        key = (station, taxon, day.isoformat())
        if key in records and value != records[key]:
            raise SourceError(f"Conflicting observations for {key}")
        records[key] = value
    return records


def empty_archive():
    return {"schema": 1, "source": SOURCE, "stations": {}, "taxa": {}, "years": {}}


def windows(archive, today, historical=None):
    years = archive["years"]
    if historical is not None:
        yield date(historical, 1, 1), min(today, date(historical, 12, 31))
        return
    year = today.year
    jan = date(year, 1, 1)
    current = years.get(str(year))
    if current and (today - date.fromisoformat(current["fullCheckedAt"][:10])).days < 7:
        covered = date.fromisoformat(current["through"])
        yield max(jan, min(today, covered) - timedelta(days=20)), today
    else:
        yield jan, today
    previous = str(year - 1)
    if current and previous not in years:
        yield date(year - 1, 1, 1), jan - timedelta(days=1)
    else:
        for old, info in sorted(years.items(), key=lambda item: item[1]["fullCheckedAt"]):
            if int(old) >= year:
                continue
            age = (today - date.fromisoformat(info["fullCheckedAt"][:10])).days
            if age >= (7 if old == previous and today.month == 1 else 31):
                yield date(int(old), 1, 1), date(int(old), 12, 31)
                break


def refresh(archive, fetch, now, historical=None):
    today = now.astimezone(STOCKHOLM).date()
    stations, taxa, regions = catalogs(fetch)
    stamp = now.astimezone(STOCKHOLM).isoformat(timespec="seconds")
    levels = {str(row["level"]): row["name"] for row in pages(fetch, "pollen-level-definitions")}
    # Keep retired catalog entries so previously measured series remain accessible.
    result = {**archive, "catalogRetrievedAt": stamp, "pollenLevels": levels,
              "stations": {**archive["stations"], **stations},
              "taxa": {**archive["taxa"], **taxa}, "years": archive["years"].copy()}
    for start, end in windows(archive, today, historical):
        year = str(start.year)
        old = archive["years"].get(year, {})
        records = observations(fetch, start, end, stations, taxa, regions)
        lower, upper = start.isoformat(), end.isoformat()
        data = {}
        for station, series in old.get("data", {}).items():
            data[station] = {taxon: days.copy() for taxon, days in series.items()}
        missing = 0
        for station, series in data.items():
            for taxon, days in series.items():
                missing += sum(lower <= day <= upper and
                               records.get((station, taxon, day)) is None for day in days)
        for (station, taxon, day), value in records.items():
            if value is not None:
                data.setdefault(station, {}).setdefault(taxon, {})[day] = value
        if not records and missing:
            raise SourceError(f"{start} to {end}: empty response would omit {missing:,} archived observations")
        checked = {"through": max(upper, old.get("through", "")),
                   "retrievedAt": stamp,
                   "fullCheckedAt": stamp if start.month == start.day == 1 else old["fullCheckedAt"],
                   "data": data}
        result["years"][year] = checked
        print(f"{start} to {end}: {len(records):,} source rows, "
              f"{sum(value is not None for value in records.values()):,} valid, "
              f"{missing:,} earlier values retained", flush=True)
    return result


def write_json(path, payload):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":"), sort_keys=True) + "\n",
                    encoding="utf-8")


def publish(archive, dest):
    years = {}
    for year, info in archive["years"].items():
        years[year] = {key: info[key] for key in ("through", "retrievedAt", "fullCheckedAt")}
        for station, series in info["data"].items():
            first = date(int(year), 1, 1)
            compact = {taxon: sorted([(date.fromisoformat(day) - first).days, value]
                                     for day, value in days.items())
                       for taxon, days in series.items()}
            write_json(dest / year / station / "pollen.json", {
                "schema": 1, "regionId": station, "year": int(year), "series": compact,
                "retrievedAt": info["retrievedAt"],
            })
        years[year]["stationsWithData"] = sorted(info["data"])
    write_json(dest / "metadata.json", {
        **archive, "years": years,
    })


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--site", required=True, type=Path, help="Destination stations/ directory")
    parser.add_argument("--year", type=int, help="Refresh this entire historical or current calendar year")
    parser.add_argument("--publish-only", action="store_true", help="Export the existing archive without calling the API")
    args = parser.parse_args()
    now = datetime.now(timezone.utc)
    if args.year is not None and not 1900 <= args.year <= now.astimezone(STOCKHOLM).year:
        parser.error("--year must be between 1900 and the current Swedish calendar year")
    archive = empty_archive()
    if args.archive.exists():
        with gzip.open(args.archive, "rt", encoding="utf-8") as file:
            archive = json.load(file)
        if archive["schema"] != 1:
            parser.error("Unsupported archive schema")
    elif args.publish_only:
        parser.error("Cannot publish a missing archive")
    if not args.publish_only:
        try:
            updated = refresh(archive, request, now, args.year)
        except (SourceError, KeyError, TypeError, ValueError) as error:
            print(f"Station refresh failed: {error}", flush=True)
            return 1
        args.archive.parent.mkdir(parents=True, exist_ok=True)
        temporary = args.archive.with_suffix(".tmp")
        with gzip.open(temporary, "wt", encoding="utf-8") as file:
            json.dump(updated, file, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
        os.replace(temporary, args.archive)
        archive = updated
    publish(archive, args.site)
    print(f"Published {len(archive['stations'])} stations and {len(archive['taxa'])} taxa "
          f"across {len(archive['years'])} years", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

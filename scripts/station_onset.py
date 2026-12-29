"""Build station M7 probabilities from training-compatible daily Open-Meteo data."""

import argparse
import csv
import json
import math
import subprocess
import time
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from station_pollen import STOCKHOLM, write_json
from station_pollen_models import json_gzip, read_gzip, station_coordinates, upload_vintage
from station_weather import ARCHIVE, VARIABLES, key_for, load_archive, request

DAILY = {"temperature_2m_mean": "°C", "precipitation_sum": "mm",
         "wind_speed_10m_mean": "km/h", "vapour_pressure_deficit_max": "kPa"}
PREDICTORS = {"birch": ("doy", "gdd", "chill", "temp", "precip", "wind", "vpd"),
              "hazel": ("gdd0_jan1", "temp", "vpd")}
MODELS = {"birch": "model-birch-m7-v1", "hazel": "model-corylus-m7-v1"}
TRAINING = "ERA5-Seamless (Open-Meteo daily API)"
DAY = timedelta(days=1)
HOUR = timedelta(hours=1)
SCHEMA = 1


def dates(first, last):
    return [first + i*DAY for i in range((last-first).days+1)]


def local_midnight(day):
    return datetime.combine(day, datetime.min.time(), STOCKHOLM).astimezone(timezone.utc)


def number(value):
    return type(value) in (float, int) and math.isfinite(value)


def era5_daily(fetch, batch, first, last):
    query = {"latitude": ",".join(str(c[0]) for _,c in batch),
             "longitude": ",".join(str(c[1]) for _,c in batch),
             "start_date": first, "end_date": last, "daily": ",".join(DAILY),
             "models": "era5_seamless", "timezone": STOCKHOLM.key, "wind_speed_unit": "kmh"}
    answer = fetch(ARCHIVE, query)
    sites = answer if isinstance(answer, list) else [answer]
    expected = [day.isoformat() for day in dates(first,last)]
    if len(sites) != len(batch):
        raise ValueError("Incomplete ERA5-Seamless location batch")
    result = {}
    for (station, coords), site in zip(batch,sites):
        fields = site["daily"]
        if (fields["time"] != expected or site["timezone"] != STOCKHOLM.key
                or abs(site["latitude"] - coords[0]) > 0.6 or abs(site["longitude"] - coords[1]) > 0.9):
            raise ValueError(f"{station}: unexpected ERA5-Seamless time axis or grid point")
        for key,unit in DAILY.items():
            if site["daily_units"][key] != unit or len(fields[key]) != len(expected):
                raise ValueError(f"{station}: unexpected {key} units or length")
        result[station] = {day: list(row) for day,row in zip(expected,zip(*(fields[k] for k in DAILY)))}
    return result


def refresh_training(existing, stations, first, last, fetch, now, clock=None):
    if last < first:
        return
    next_request = 0
    for offset in range(0,len(stations),4):
        batch = list(stations.items())[offset:offset+4]
        wanted = dates(first,last)
        # Fill old holes and refresh the recent reanalysis overlap.
        refresh_from = max(first,last-8*DAY)
        for station,_ in batch:
            stored = existing.get(station,{})
            gap = next((day for day in wanted if not all(map(number,stored.get(day.isoformat(),[None])[:4]))), None)
            if gap:
                refresh_from = min(refresh_from,gap)
        # Limit large requests to one year each and pace weighted public API calls.
        while refresh_from <= last:
            end = min(last,refresh_from+364*DAY)
            if clock:
                delay = next_request-time.monotonic()
                if delay>0:
                    time.sleep(delay)
                next_request = time.monotonic()+len(batch)*max(1,((end-refresh_from).days+1)/14)/7
            try:
                result = era5_daily(fetch,batch,refresh_from,end)
                stamp = (clock() if clock else now).isoformat()
                count = 0
                for station, rows in result.items():
                    stored = existing.setdefault(station,{})
                    for day,values in rows.items():
                        previous = stored.get(day,[])
                        if any(map(number,values)) and not any(number(old) and not number(new)
                                                               for old,new in zip(previous,values)):
                            stored[day] = [*values,stamp]
                            count += 1
                print(f"ERA5-Seamless {refresh_from} to {end}: {count:,} station-days", flush=True)
            except (OSError, KeyError, TypeError, ValueError) as error:
                print(f"ERA5-Seamless {refresh_from} to {end}: {error}", flush=True)
            refresh_from = end+DAY


def weather_record(data, station, when, as_of):
    streams = data.get(str(when.year),{}).get(station,{})
    key = key_for(when)
    # Never substitute ordinary ERA5 for Seamless, or a prior issue for observed history.
    recent = streams.get("recent",{}).get(key)
    if when <= as_of and recent:
        return "recent",recent
    row = streams.get("forecast",{}).get(key)
    if row:
        retrieved = datetime.fromisoformat(row[0])
        today = as_of.astimezone(STOCKHOLM).date()
        if when >= retrieved and retrieved.astimezone(STOCKHOLM).date()==today:
            return "forecast",row


def aggregate_day(day, station, weather, as_of):
    begin, end = local_midnight(day),local_midnight(day+DAY)
    count = int((end-begin)/HOUR)
    instants = [weather_record(weather,station,begin+i*HOUR,as_of) for i in range(count)]
    totals = [weather_record(weather,station,begin+(i+1)*HOUR,as_of) for i in range(count)]
    names = list(VARIABLES)

    def column(records,var,fn):
        ix = names.index(var)+1
        values = [row[1][ix] if row else None for row in records]
        return fn(values) if all(map(number,values)) else None

    values = [column(instants,"temperature_2m",lambda a: math.fsum(a)/count),
              column(totals,"precipitation",math.fsum),
              column(instants,"wind_speed_10m",lambda a: 3.6*math.fsum(a)/count),
              column(instants,"vapour_pressure_deficit",max)]
    records = [row for row in instants+totals if row]
    sources = sorted({row[0] for row in records})
    return values, sources, max((row[1][0] for row in records),default=None)


def build_inputs(stations, training, weather, years, as_of, end):
    latest = as_of.astimezone(STOCKHOLM).date()
    first = date(min(years)-1,11,1)
    result = {}
    for station in stations:
        archive = training.get(station,{})
        result[station] = days = {}
        for day in dates(first,end):
            key = day.isoformat()
            if key in archive and day < latest:
                days[day] = (archive[key][:4],["era5_seamless"],archive[key][-1])
            elif day >= latest-11*DAY:
                days[day] = aggregate_day(day,station,weather,as_of)
    return result


def design(daily, season, taxon, end):
    start = date(season,1,1)
    lo, hi = (1,100) if taxon == "hazel" else (60,300)
    # Match the fitting recipe: fixed DOY 60, including February 29 in leap years.
    risk_start, risk_end = start+(lo-1)*DAY,start+(hi-1)*DAY
    winter = [daily.get(d) for d in dates(date(season-1,11,1),date(season,3,1)-DAY)]
    chill = sum(0<=row[0][0]<=5 for row in winter) if all(row and number(row[0][0]) for row in winter) else None
    blocked = taxon == "birch" and chill is None
    gdd = 0
    for day in dates(start,min(end,date(season,12,31))):
        doy = (day-start).days+1
        if day < risk_start:
            yield day, "before-risk", None
            continue
        if day > risk_end:
            yield day, "after-risk", None
            continue
        row = daily.get(day)
        preceding = [daily.get(d) for d in dates(day-6*DAY,day)] if taxon=="birch" else []
        complete = (row and number(row[0][0]) and number(row[0][3]) and all(
            item and number(item[0][1]) and number(item[0][2]) for item in preceding))
        if blocked or not complete:
            blocked = True
            yield day, "unavailable", None
            continue
        temp,_,_,vpd = row[0]
        if taxon == "birch":
            gdd += max(temp-3.5,0)
            # The fitting script passes na_rm=TRUE to sum(), which adds one.
            # Preserve the fitted predictor convention; archived precipitation stays in mm.
            precip = 1 + math.fsum(item[0][1] for item in preceding)
            fields = (doy,gdd,chill,temp,precip,
                      math.fsum(item[0][2] for item in preceding)/7,vpd)
        else:
            gdd += max(temp,0)
            fields = (gdd,temp,vpd)
        yield day, "risk", fields


def predict(station_inputs, years, end, model_dir, work):
    output = {}
    for taxon, names in PREDICTORS.items():
        base = work/f"{taxon}.csv"
        raw = work/f"{taxon}-predicted.csv"
        pending = []
        dated = {}
        for station, daily in station_inputs.items():
            required = (0,3) if taxon=="hazel" else (0,1,2,3)
            covered = max((day for day,row in daily.items() if all(number(row[0][i]) for i in required)),
                          default=date.min)
            for year in years:
                group = (station,year)
                rows = list(design(daily,year,taxon,end))
                rows = [(day,"unavailable",None) if day>covered else (day,status,fields)
                        for day,status,fields in rows]
                dated[group] = rows
                for day,status,fields in rows:
                    if status == "risk":
                        pending.append((station,year,day.isoformat(),*fields))
        result = {}
        if pending:
            with base.open("w",newline="") as file:
                writer = csv.writer(file)
                writer.writerow(("station","season","date",*names))
                writer.writerows(pending)
            model = model_dir/("M7.rds" if taxon=="birch" else "corylusM7.rds")
            subprocess.run(["Rscript","--vanilla",str(Path(__file__).with_name("predict_station_onset.R")),
                            str(model),str(base),str(raw)],check=True)
            with raw.open() as file:
                for row in csv.DictReader(file):
                    result[(row["station"],row["date"])] = (float(row["hazard"]),float(row["cdf"]),row["outside"])
            if len(result)!=len(pending):
                raise ValueError("Incomplete or duplicated R model output")
        for (station,year),rows in dated.items():
            last_cdf = None
            daily = station_inputs[station]
            target = output.setdefault(str(year),{}).setdefault(station,{})[taxon] = {}
            inherited_sources = set()
            if taxon=="birch" and date(year,1,1)+59*DAY<=end:
                # Chilling can include forecast hours if the issue precedes the last February day.
                for day in dates(date(year-1,11,1),date(year,3,1)-DAY):
                    inherited_sources.update(daily.get(day,([],[],None))[1])
            for day,status,fields in rows:
                stamp = None
                if status=="before-risk":
                    hazard,cdf,outside = 0.0,0.0,""
                    sources = []
                elif status=="risk":
                    hazard,cdf,outside = result[(station,day.isoformat())]
                    last_cdf = cdf
                    dependencies = dates(day-6*DAY,day) if taxon=="birch" else [day]
                    for needed in dependencies:
                        inherited_sources.update(daily[needed][1])
                    stamp = daily[day][2]
                    sources = sorted(inherited_sources)
                else:
                    hazard,cdf,outside = None,last_cdf if status=="after-risk" else None,""
                    sources = sorted(inherited_sources) if cdf is not None else []
                # A break within risk makes the rest of the cumulative season unavailable.
                if status=="unavailable":
                    last_cdf = None
                target[day.isoformat()] = [hazard,cdf,sources,status,stamp,outside,
                                             dict(zip(names,fields)) if fields else None]
    return output


def publish(snapshot, site):
    years = {}
    through = {}
    for year, sites in snapshot["predictions"].items():
        years[year] = sorted(sites)
        for station,taxa in sites.items():
            end = max((day for rows in taxa.values() for day,row in rows.items() if row[1] is not None),default="")
            if end > through.get(station,""):
                through[station] = end
            write_json(site/year/station/"onset.json", {"schema": SCHEMA, "year": int(year),
                       "regionId": station, "models": MODELS, "builtAt": snapshot["builtAt"],
                       "series": taxa})
    write_json(site/"onset-metadata.json", {"schema": SCHEMA, "years": years, "models": MODELS,
              "builtAt": snapshot["builtAt"], "history": TRAINING,
              "hazelProvisional": True, "dayBoundary": STOCKHOLM.key, "through": through})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive",required=True,type=Path)
    parser.add_argument("--site",required=True,type=Path)
    parser.add_argument("--stations",type=Path)
    parser.add_argument("--weather",type=Path)
    parser.add_argument("--models",type=Path)
    parser.add_argument("--work",type=Path)
    parser.add_argument("--as-of")
    parser.add_argument("--reuse-training",action="store_true",help="Recompute from saved daily training weather")
    parser.add_argument("--publish-only",action="store_true")
    parser.add_argument("--write-releases",action="store_true")
    args = parser.parse_args()
    state = read_gzip(args.archive) if args.archive.exists() else {"training":{}}
    if not args.publish_only:
        if not all((args.models/name).is_file() for name in ("M7.rds","corylusM7.rds")):
            raise ValueError("Both pinned M7 objects are required")
        metadata = json.loads(args.stations.read_text())
        weather = load_archive(args.weather)
        now = datetime.fromisoformat(args.as_of) if args.as_of else datetime.now(timezone.utc)
        today = now.astimezone(STOCKHOLM).date()
        horizon = now.date()+timedelta(days=15)
        years = sorted({today.year,horizon.year,*(int(y) for y in metadata["years"] if int(y)>=1941)})
        stations = station_coordinates(metadata)
        if not args.reuse_training:
            refresh_training(state["training"],stations,date(min(years)-1,11,1),now.date()-6*DAY,
                             request,now,lambda: datetime.now(timezone.utc))
        if not state["training"]:
            raise ValueError("No matching historical training weather has been retrieved")
        args.work.mkdir(parents=True,exist_ok=True)
        station_inputs = build_inputs(stations,state["training"],weather,years,now,horizon)
        result = predict(station_inputs,years,horizon,args.models,args.work)
        # Preserve a successful historical series if a newly absent input breaks that season.
        prior = state.get("predictions",{})
        for year,sites in result.items():
            for station,taxa in sites.items():
                for taxon,rows in taxa.items():
                    old = prior.get(year,{}).get(station,{}).get(taxon,{})
                    if any(row[3]=="risk" and row[2]==["era5_seamless"] and
                           date.fromisoformat(day)<today and rows.get(day,[None,None])[1] is None
                           for day,row in old.items()):
                        raise ValueError(f"{station}/{year}/{taxon}: verified historical series became unavailable")
        stamp = now.isoformat()
        state.update(schema=SCHEMA,builtAt=stamp,predictions=result)
        if args.write_releases:
            issued = {year:{station:{taxon:{d:row for d,row in rows.items() if d>=today.isoformat()}
                                     for taxon,rows in taxa.items()} for station,taxa in sites.items()}
                      for year,sites in result.items() if int(year)>=today.year}
            # Only store today's issue and its actual dependencies, separately from revised history.
            path = args.work/f"onset-{now:%Y%m%dT%H%M%SZ}.json.gz"
            json_gzip(path,{"schema":SCHEMA,"builtAt":stamp,"models":MODELS,"history":TRAINING,
                            "dayBoundary":STOCKHOLM.key,"predictions":issued,
                            "riskDays":{"birch":[60,300],"hazel":[1,100]}})
            month = now.strftime("%Y-%m")
            upload_vintage(path,f"station-onset-issued-{month}",f"Station onset forecast vintages {month}",
                           "Immutable daily station M7 forecasts. Inputs: Open-Meteo and ERA5-Seamless. "
                           "Corylus risk window is provisional. See docs/station-onset.md.")
        json_gzip(args.archive,state)
    if "predictions" not in state:
        return 1
    publish(state,args.site)
    return 0


if __name__=="__main__":
    raise SystemExit(main())

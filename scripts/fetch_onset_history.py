import json, datetime, subprocess, sys
from pathlib import Path
forecast=json.loads(Path(sys.argv[1]).read_text())
first=datetime.date.fromisoformat(forecast["first"])
season=first.year+(first.month>=11)
start=datetime.date(season-1,11,1)
end=first-datetime.timedelta(days=1)
pattern="regional*.nc"
if sys.argv[3:]==["hazel"]:
    start=datetime.date.fromisoformat(forecast["last"]).replace(month=1,day=1)
    if first>=start+datetime.timedelta(days=100):
        print("Outside hazel season")
        sys.exit(0)
    pattern="regional-????-??-??.nc"
    Path(sys.argv[2],"hazel-active").touch()
cursor=start
while cursor<=end:
    tag=f"weather-{cursor:%Y-%m}"
    print("Downloading",tag,flush=True)
    subprocess.run(["gh","release","download",tag,"--pattern",pattern,"--skip-existing","--dir",sys.argv[2]],check=True)
    cursor=(cursor.replace(day=28)+datetime.timedelta(days=4)).replace(day=1)
print("Historical files:",len(list(Path(sys.argv[2]).glob("*.nc"))))

import json, datetime, subprocess, sys
from pathlib import Path
first=datetime.date.fromisoformat(json.loads(Path(sys.argv[1]).read_text())["first"])
season=first.year+(first.month>=11)
start=datetime.date(season-1,11,1)
end=first-datetime.timedelta(days=1)
cursor=start
while cursor<=end:
    tag=f"weather-{cursor:%Y-%m}"
    print("Downloading",tag,flush=True)
    subprocess.run(["gh","release","download",tag,"--pattern","regional*.nc","--dir",sys.argv[2]],check=True)
    cursor=(cursor.replace(day=28)+datetime.timedelta(days=4)).replace(day=1)
print("Historical files:",len(list(Path(sys.argv[2]).glob("*.nc"))))

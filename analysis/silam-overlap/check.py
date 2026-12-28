"""Validate the public outputs independently of the temporary input cache."""
import csv
from pathlib import Path
import re
import netCDF4 as nc
import numpy as np
from PIL import Image

root=Path(__file__).parent
for md in root.glob('*.md'):
    for path in re.findall(r'\]\(([^)]*)\)',md.read_text()):
        assert path.startswith('https://') or (root/path).exists(),path
for file in (root/'figures').glob('*.png'):
    with Image.open(file) as pic:
        pic.verify()
assert len(list((root/'figures').glob('*.png')))==14
def table(name):
    with (root/(name+'.csv')).open() as f:
        return list(csv.DictReader(f))

for file in root.glob('*.csv'):
    rows=table(file.stem)
    assert rows and all(None not in row and not {'nan','inf','-inf'}.intersection(row.values()) for row in rows),file
for filename,count in [('series',6*4*72),('overlap',20),('daily',40),('extension',100),('by_lead',960)]:
    assert len(table(filename))==count
with nc.Dataset(root/'maps.nc') as ds:
    for row in table('summary'):
        name=row['variable']
        for field in ['bias','rmse']:
            v=ds[name+'_'+field]
            a=v[:]
            assert a.shape==(800,750) and a.count()==600000
            value=a.mean() if field=='bias' else np.sqrt((a**2).mean())
            assert abs(value-float(row['mean' if field=='bias' else 'rmse']))<v.scale_factor
        leads=[float(r['rmse']) for r in table('by_lead') if r['variable']==name]
        assert np.isclose(np.sqrt(np.mean(np.square(leads))),float(row['rmse']))
print('Figures, links, tables and gridded summaries verified')

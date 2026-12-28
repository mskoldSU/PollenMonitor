"""Retrieve physical files or verify restored copies. Use --record to create inventory."""
from pathlib import Path
import csv
import hashlib
import subprocess
import sys
import zipfile

dest=Path('.overlap-cache')
dest.mkdir(exist_ok=True)
inventory=Path(__file__).with_name('inputs.csv')
if '--record' in sys.argv:
    sources=[dict(file=f'{model}-{day}.nc4',url='https://thredds.silam.fmi.fi/thredds/fileServer/'
                  f'silam_{model}_pollen_v6_1/files/SILAM-POLLEN-{model}_v6_1_202612{day}00.nc4')
             for day in range(25,29) for model in ['regional','europe']]
    sources.extend([dict(file='land.zip',url='https://naturalearth.s3.amazonaws.com/10m_physical/ne_10m_land.zip'),
                    dict(file='elev.zip',url='https://geodata.ucdavis.edu/climate/worldclim/2_1/base/wc2.1_2.5m_elev.zip')])
else:
    sources=list(csv.DictReader(inventory.open()))
for row in sources:
    path=dest/row['file']
    if not path.exists():
        temp=path.with_suffix('.download')
        subprocess.run(['curl','-fsSL','--retry','2',row['url'],'-o',str(temp)],check=True)
        temp.rename(path)
    with path.open('rb') as f:
        digest=hashlib.file_digest(f,'sha256').hexdigest()
    if 'sha256' in row and digest!=row['sha256']:
        raise ValueError(f'Input checksum mismatch for {path}')
    row.update(sha256=digest,bytes=path.stat().st_size)
with zipfile.ZipFile(dest/'elev.zip') as archive:
    archive.extract('wc2.1_2.5m_elev.tif',dest)
if '--record' in sys.argv:
    with inventory.open('w',newline='') as f:
        w=csv.DictWriter(f,fieldnames=sources[0],lineterminator='\n')
        w.writeheader()
        w.writerows(sources)

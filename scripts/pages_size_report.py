"""Summarize actual published SILAM Pages payloads by map horizon and component."""
import json
from pathlib import Path
import sys


def file_bytes(path):
    return sum(item.stat().st_size for item in path.rglob('*') if item.is_file()) if path.exists() else 0


def summarize(site):
    site=Path(site)
    report={'daily_maps':{},'history':{},'components':{},'total_bytes':file_bytes(site)}
    for region in ('regional','europe'):
        root=site/'forecast'/region
        manifest=json.loads((root/'manifest.json').read_text())
        report['daily_maps'][region]=[
            {'date':day['date'],'tile_count':day['tile_count'],
             'compressed_bytes':day['compressed_bytes']}
            for day in manifest['days']]
        history=json.loads((site/'history/index.json').read_text())[region]['days']
        report['history'][region]=[
            {'date':day,'compressed_bytes':layers.get('pollen',{}).get('size',0)}
            for day,layers in sorted(history.items()) if layers.get('pollen')]
    for name,path in {
        'frontend':site,
        'station_archives':site/'stations',
        'onset_forecasts':site/'forecast'/'birch',
    }.items():
        if name=='frontend':
            frontend=('index.html','birch-viewer.js','weather.js','history.js',
                      'point-series.js','stations.js','station-charts.js','station-forecast-charts.js')
            report['components'][name]=sum((site/file).stat().st_size for file in frontend if (site/file).is_file())
        else:
            report['components'][name]=file_bytes(path)
    report['components']['hazel_onset_forecast']=file_bytes(site/'forecast'/'hazel')
    report['components']['static_masks_and_lakes']=sum(
        (site/name).stat().st_size for name in ('source-mask.json','source-mask-europe.json',
                                                'data/ne_50m_lakes.geojson') if (site/name).is_file())
    report['components']['daily_map_forecasts']=sum(
        day['compressed_bytes'] for rows in report['daily_maps'].values() for day in rows)
    report['components']['daily_map_history']=sum(
        day['compressed_bytes'] for rows in report['history'].values() for day in rows)
    report['components']['hourly_full_grid_weather_tiles']=sum(
        path.stat().st_size for path in (site/'forecast').rglob('*.bin.gz')
        if 'weather' in path.parts)
    return report


if __name__=='__main__':
    print(json.dumps(summarize(sys.argv[1]),indent=2))

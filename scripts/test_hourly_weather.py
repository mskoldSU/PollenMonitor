"""Check packed weather values including NetCDF masks, rounding and range guards."""
import numpy as np
from hourly_weather import encode, MISSING

for name, raw, expected in [
    ("temp_2m", [273.15, 263.14, 293.17], [0, -100, 200]),
    ("relat_humid_2m", [-.001, .852, 1.001], [0, 852, 1000]),
    ("prec_rate", [0, .001, .00001], [0, 360, 4]),
    ("windspeed_10m", [0, 5.13, 30], [0, 51, 300]),
]:
    values = np.ma.array(raw + [np.nan, 99999], mask=[False]*4 + [True])
    result = encode(name, values)
    assert result.dtype == "<i2"
    assert result.tolist() == expected + [MISSING, MISSING]
for name, value in [("temp_2m", 4000), ("relat_humid_2m", 1.1), ("prec_rate", -.001)]:
    with np.testing.assert_raises(ValueError):
        encode(name, [value])

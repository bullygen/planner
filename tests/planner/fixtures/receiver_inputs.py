"""Explicit historical RF/IF values for numerical regression, outside the library."""

def receiver_bands():
    return {name: {'rf_range_ghz': list(limits), 'max_bandwidth_hz': 4e9} for name, limits in [('GP2', (33., 50.)), ('GP3', (84., 116.)), ('GP4', (211., 275.)), ('GP5', (300., 373.))]}

__test__ = False

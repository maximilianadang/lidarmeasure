"""Shared fixed calibration and raw counts/R⁴ weighting (no hardware or plotting)."""
import numpy as np

C = 299792458.0
METERS_PER_PS = C / 2e12
WRAPPED_RANGE_LABEL = 'Calibrated range within one SYNC period (m)'


def t2_period_ps(profile, sync_rate_hz, tick_ps):
    """Match the folding period to the timestamp grid used by raw T2."""
    if not profile.get('raw_t2') or profile.get('kind') == 'background':
        return None
    if not sync_rate_hz or not tick_ps or not np.isfinite([sync_rate_hz, tick_ps]).all():
        return None
    if sync_rate_hz <= 0 or tick_ps <= 0:
        return None
    ticks = round(1e12 / (sync_rate_hz * tick_ps))
    return ticks * tick_ps if ticks else None


def wrapped_range_edges(width_ps, period_ps):
    return np.append(np.arange(0, period_ps, width_ps), period_ps) * METERS_PER_PS


def wrapped_bin_indices(delay_ps, config, width_ps, period_ps):
    """Gate raw delays, then fold and bin in picoseconds before converting the axis."""
    zero_ps = config['reference_delay_ns'] * 1000 - config['reference_distance_m'] / METERS_PER_PS
    phase = np.remainder(delay_ps - zero_ps, period_ps)
    bins = (phase / width_ps).astype(np.intp)
    lo, hi = config['delay_window_ns']
    bins[(delay_ps < lo * 1000) | (delay_ps >= hi * 1000)] = -1
    return bins


def range_axis(config, period_ps, default_upper):
    lower = config.get('range_axis_min_m', 0)
    upper = config.get('waterfall_range_max_m', default_upper)
    if period_ps is not None:
        limit = period_ps * METERS_PER_PS
        upper = limit if upper is None else min(upper, limit)
        if lower >= upper:
            raise ValueError('The range axis does not intersect the calibrated SYNC period')
    return lower, upper


def range_data(time_ps, counts, config):
    """Use a fixed calibration, never re-anchor the peak of a new capture."""
    delay_ns = np.asarray(time_ps) / 1000
    ranges = to_range(time_ps, config)
    lo, hi = config['delay_window_ns']
    mask = (delay_ns >= lo) & (delay_ns < hi) & (ranges > 0)
    if not np.any(mask): raise ValueError('No positive-range bins in the configured plotting window')
    raw = np.asarray(counts)[mask]
    return delay_ns[mask], ranges[mask], raw, weight_counts(raw, ranges[mask])


def to_range(time_ps, config):
    return config['reference_distance_m'] + (np.asarray(time_ps) / 1000 - config['reference_delay_ns']) * 1e-9 * C / 2


def weight_counts(counts, ranges): return np.asarray(counts) / np.asarray(ranges) ** 4

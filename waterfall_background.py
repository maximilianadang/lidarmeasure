"""Select off-target range bins and estimate their additive photon background."""

import numpy as np

EXCESS_THRESHOLD = 5


def excess_over_background(counts, exposure):
    """Measure excess above a typical bin rate in units of background spread."""
    rates = counts / exposure
    level = np.median(rates)
    spread = 1.4826 * np.median(np.abs(rates - level))
    expected = level * exposure
    scale = np.maximum(spread * exposure, np.sqrt(np.maximum(expected, 1)))
    return (counts - expected) / scale


def background_bins(counts, edges, exposure, guard_m, *, target_m=None, band_m=None):
    """Choose exposed reference bins from a time-integrated histogram."""
    if target_m is not None and band_m is not None:
        raise ValueError('Specify either --target-range-m or --background-range-m')
    observed = exposure > 0
    if not np.any(observed):
        raise ValueError('No exposed range bins are available for background subtraction')
    if band_m is not None:
        lo, hi = band_m
        if not np.isfinite(band_m).all() or lo < 0 or lo >= hi:
            raise ValueError('--background-range-m requires finite, increasing nonnegative bounds')
    else:
        if target_m is None:
            excess = np.full(counts.shape, -np.inf)
            excess[observed] = excess_over_background(counts[observed], exposure[observed])
            # The weaker member of a pair sets its score so an isolated spike
            # cannot dominate a physically resolved pulse.
            pair = np.minimum(excess[:-1], excess[1:])
            if not len(pair) or pair.max() < EXCESS_THRESHOLD:
                raise ValueError('No return supported by adjacent range bins. Supply --target-range-m or --background-range-m')
            peak = np.argmax(pair)
            peak += int(excess[peak+1] > excess[peak])
            target_m = float((edges[peak] + edges[peak+1]) / 2)
        if not np.isfinite(target_m) or not 0 <= target_m < edges[-1]:
            raise ValueError('--target-range-m must be nonnegative and below the last recorded range edge')
        lo, hi = target_m + guard_m, edges[-1]
    candidates = observed & (edges[:-1] >= lo) & (edges[1:] <= hi)
    # Omit bright range bins once for the whole capture. Using the same mask
    # for each time window keeps the estimate from clipping shot noise there.
    if np.any(candidates):
        candidates[candidates] = excess_over_background(counts[candidates], exposure[candidates]) <= EXCESS_THRESHOLD
    if exposure[candidates].sum() < 5 - 1e-8:
        raise ValueError('Background needs at least five bins worth of exposure. Check --target-range-m or --background-range-m')
    return candidates, target_m


def subtract_background(counts, exposure, bins):
    """Return signed residual counts along the last (range) axis."""
    level = counts[..., bins].sum(axis=-1, dtype=float) / exposure[bins].sum()
    return counts - level[..., None] * exposure

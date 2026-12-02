import unittest

import numpy as np

from histogram_data import range_bin_exposure
from range_transform import wrapped_bin_indices, wrapped_range_edges
from waterfall_background import background_bins, subtract_background


class WaterfallBackgroundTests(unittest.TestCase):
    def test_auto_uses_supported_peak_and_rejects_contaminated_background(self):
        edges = np.arange(31)
        exposure = np.ones(30)
        counts = np.full(30, 100, dtype=np.uint64)
        counts[5:7] = [250, 300]
        counts[18] = 2000  # Brighter, but isolated.
        bins, target = background_bins(counts, edges, exposure, 1)
        self.assertEqual(target, 6.5)
        self.assertEqual(np.flatnonzero(bins)[0], 8)
        self.assertFalse(bins[18])
        self.assertEqual(subtract_background(counts, exposure, bins)[6], 200)

    def test_uses_bin_exposure_and_separate_time_window_baselines(self):
        edges = np.arange(13)
        exposure = np.array([1, 1, 1, 1, 1, .5, 0, 1, 1, 1, 1, 1])
        counts = np.array([20, 40])[:, None] * exposure
        counts[:, 0] += [9, -3]
        bins, target = background_bins(counts.sum(axis=0), edges, exposure, 1, band_m=(3, 12))
        self.assertIsNone(target)
        self.assertFalse(bins[6])
        residual = subtract_background(counts, exposure, bins)
        np.testing.assert_array_equal(residual[:, 0], [9, -3])
        np.testing.assert_array_equal(residual[:, 1:], 0)

    def test_raw_t2_delay_gate_does_not_supply_false_zero_background(self):
        profile = dict(bin_width_ps=800)
        config = dict(reference_distance_m=9.75, reference_delay_ns=98.7, delay_window_ns=[0, 960])
        period, tick = 1_000_000, 80
        edges = wrapped_range_edges(800, period)
        exposure = range_bin_exposure(edges, profile, config, period, tick)
        self.assertEqual(np.count_nonzero(exposure == 0), 49)
        indices = wrapped_bin_indices(np.arange(0, period, tick), config, 800, period)
        counts = np.bincount(indices[indices >= 0], minlength=len(exposure))
        bins, _ = background_bins(counts, edges, exposure, 0.5, target_m=9.75)
        np.testing.assert_allclose(subtract_background(counts, exposure, bins), 0)

    def test_auto_declines_single_bin_spike_and_short_far_band(self):
        edges = np.arange(21)
        exposure = np.ones(20)
        counts = np.full(20, 100)
        counts[3] = 500
        with self.assertRaisesRegex(ValueError, 'No return supported'):
            background_bins(counts, edges, exposure, 1)
        with self.assertRaisesRegex(ValueError, 'at least five bins'):
            background_bins(counts, edges, exposure, 1, target_m=17)

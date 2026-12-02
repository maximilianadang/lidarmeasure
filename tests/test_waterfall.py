import unittest
import numpy as np
from histogram_data import Summary, capture_histograms
from range_transform import METERS_PER_PS, t2_period_ps


class WaterfallTests(unittest.TestCase):
    def test_raw_t2_uniform_background_stays_flat_at_sync_boundary(self):
        profile = dict(duration_ms=1000, window_ms=100, bin_width_ps=800, raw_t2=True)
        period = t2_period_ps(profile, 10000020, 80)
        self.assertEqual(period, 100000)
        config = dict(channel=1, reference_distance_m=0, reference_delay_ns=38, delay_window_ns=[0, 960])
        summary = Summary(profile, config, period)
        delays = np.arange(0, period, 80)
        summary.add(np.zeros_like(delays), delays, np.ones_like(delays))
        np.testing.assert_array_equal(summary.histogram, np.full(125, 10))
        self.assertEqual(summary.total, 1250)

    def test_wrapped_calibration_keeps_early_echo_and_applies_raw_delay_gate(self):
        profile = dict(duration_ms=1000, window_ms=100, bin_width_ps=800, raw_t2=True)
        config = dict(channel=1, reference_distance_m=9.75, reference_delay_ns=98.7, delay_window_ns=[0, 960])
        near, fixed, excluded = 36720, 98720, 960000
        for rate in (10000020, 1000000):
            with self.subTest(rate=rate):
                period = t2_period_ps(profile, rate, 80)
                summary = Summary(profile, config, period)
                summary.add(np.zeros(3), np.array([near, fixed, excluded]), np.ones(3))
                self.assertAlmostEqual(summary.re[-1], period * METERS_PER_PS)
                self.assertEqual(summary.total, 3)
                self.assertEqual(summary.histogram.sum(), 2)
                for distance in (.46, 9.75):
                    index = np.searchsorted(summary.re, distance, side='right') - 1
                    self.assertEqual(summary.histogram[index], 1)

    def test_boundaries_empty_windows_and_count_conservation(self):
        profile = dict(duration_ms=350, window_ms=100, expected_bin_width_ps=80)
        config = dict(channel=1, reference_distance_m=18.3, reference_delay_ns=58.4,
                      delay_window_ns=[58.4, 58.64])
        # Include a window boundary, empty window, partial final window, other channel,
        # an event at the exclusive acquisition end, and an out-of-range photon.
        times = np.array([0, .1, .3, .35, .15, .12])
        delays = np.array([58400, 58480, 58560, 58400, 58400, 60000])
        channels = np.array([1, 1, 1, 1, 2, 1])
        summary = Summary(profile, config)
        summary.add(times, delays, channels)
        te, re, counts = summary.te, summary.re, summary.counts
        np.testing.assert_allclose(te, [0, .1, .2, .3, .35])
        np.testing.assert_array_equal(counts.sum(axis=1), [1, 1, 0, 1])
        self.assertEqual(counts.sum(), 3)

    def test_no_photons_retains_empty_windows(self):
        p = dict(duration_ms=1000, window_ms=100, expected_bin_width_ps=80)
        c = dict(channel=1, reference_distance_m=18.3, reference_delay_ns=58.4,
                 delay_window_ns=[0, 100])
        summary = Summary(p, c)
        summary.add(np.array([]), np.array([]), np.array([]))
        te, counts = summary.te, summary.counts
        self.assertEqual(len(te), 11)
        self.assertEqual(counts.shape[0], 10)
        self.assertEqual(counts.sum(), 0)


if __name__ == '__main__':
    unittest.main()


class SavedCaptureTests(unittest.TestCase):
    def test_replot_rebins_saved_delays_with_the_measured_sync_period(self):
        import json
        import tempfile
        from pathlib import Path
        profile = dict(duration_ms=1000, window_ms=100, bin_width_ps=800, raw_t2=True)
        config = dict(channel=1, reference_distance_m=0, reference_delay_ns=38,
                      delay_window_ns=[0, 960], histogram_interval={'start_s': 0, 'duration_s': 1})
        events = dict(elapsed_s=np.array([.1, .2, .3, .4]),
                      delay_ps=np.array([38000, 18000, 118000, 97040]), channels=np.ones(4))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            (path/'blocks').mkdir()
            np.savez(path/'blocks'/'00000000.npz', **events)
            prior = Summary(profile, config)
            prior.add(events['elapsed_s'], events['delay_ps'], events['channels'])
            prior.save(path, 1)
            (path/'stream-progress.json').write_text(json.dumps(dict(elapsed_s=1, blocks=1)))
            (path/'summary.json').write_text(json.dumps({
                'sync_rate_for_timestamps_hz': 10000020, 'config': {'BaseResolution': 80},
            }))
            _, edges, counts, histogram, *_ = capture_histograms(path, profile, config)
            np.testing.assert_allclose(edges[[0, -1]], [0, 100000 * METERS_PER_PS])
            np.testing.assert_array_equal(np.flatnonzero(histogram), [0, 73, 100])
            np.testing.assert_array_equal(histogram[histogram > 0], [1, 1, 2])
            self.assertEqual(counts.sum(), 4)

    def test_exact_interval_with_condensed_overview_and_both_formats(self):
        import json
        import tempfile
        from pathlib import Path
        profile = dict(duration_ms=350, window_ms=100, bin_width_ps=80, preview_max_columns=2)
        config = dict(channel=1, reference_distance_m=18.3, reference_delay_ns=58.4,
                      delay_window_ns=[58.4, 58.64])
        events = dict(elapsed_s=np.array([.1, .15, .2, .25, .35]),
                      delay_ps=np.full(5, 58400), channels=np.ones(5))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)
            np.savez(path/'decoded-events.npz', **events)
            legacy = capture_histograms(path, profile, config, .15, .25)
            (path/'blocks').mkdir()
            np.savez(path/'blocks'/'00000000.npz', **events)
            (path/'stream-progress.json').write_text(json.dumps(dict(elapsed_s=.35, blocks=1)))
            streamed = capture_histograms(path, profile, config, .15, .25)
            for result in (legacy, streamed):
                te, re, counts, histogram, total, window, interval = result
                np.testing.assert_allclose(te, [0, .2, .35])
                self.assertEqual(counts.sum(), 4)
                self.assertEqual(histogram.sum(), 2)
                self.assertEqual(total, 4)
                self.assertEqual(interval, (.15, .25))
            np.testing.assert_array_equal(legacy[2], streamed[2])
            for start, end in [(.4, .5), (0, float('inf')), (.2, .1)]:
                with self.assertRaises(ValueError):
                    capture_histograms(path, profile, config, start, end)

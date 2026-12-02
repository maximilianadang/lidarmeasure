import json
import signal
import tempfile
import unittest
from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
import numpy as np
import acquisition
from capture_config import load_settings


class LifecycleTests(unittest.TestCase):
    def test_timed_capture_closes_preview_before_reporting_complete(self):
        with tempfile.TemporaryDirectory() as tmp:
            settings, profile = load_settings('measurement', ['--preview'])
            settings['output_dir'] = tmp
            sn = Mock(deviceConfig={})
            sn.getCountRates.return_value = np.array([10000000, 1])
            preview = MagicMock()
            preview.__enter__.return_value = True

            def report(*args, **kwargs):
                if args and args[0] == 'COMPLETE':
                    preview.__exit__.assert_called_once()

            with (
                patch('acquisition.load_settings', return_value=(settings, profile)),
                patch('acquisition.preview_server', return_value=preview),
                patch('acquisition.device_session', return_value=nullcontext((sn, Mock()))),
                patch('acquisition.record_mount', return_value=nullcontext()),
                patch('acquisition.events', return_value={'stream': {'input_records': 0}}),
                patch('acquisition.check_rates'),
                patch('acquisition.check_acquisition', return_value={'measurement_description': {'NumRecs': 0}}),
                patch('acquisition.measurement_clock', return_value={}),
                patch('acquisition.time.sleep', side_effect=[None]),
                patch('acquisition.print', side_effect=report, create=True) as printed,
                patch.dict('os.environ', LIDAR_RUNTIME_DIR=tmp, LIDAR_RUN_DIR=''),
            ):
                acquisition.run('measurement')

            preview.__exit__.assert_called_once()
            self.assertEqual(printed.call_args.args[0], 'COMPLETE')

    def test_until_stopped_at_10_mhz_saves_final_batch_and_closes_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            config = root / 'aiming.json'
            config.write_text(json.dumps({
                'extends': str(acquisition.ROOT / 'lidar-settings.json'),
                'output_dir': tmp,
                'expected_sync_rate_hz': 1000000,
                'sync_rate_tolerance_hz': 100000,
                'profiles': {'measurement': {'duration_ms': 100}},
                'mount': {'enabled': False},
            }))
            sn = Mock(deviceConfig={'BaseResolution': 80})
            sn.getCountRates.return_value = np.array([10000000, 1])
            measurement = Mock()
            measurement.isFinished.side_effect = [False, True]
            preview = MagicMock()
            preview.__enter__.return_value = True

            def get_block():
                if measurement.getBlock.call_count == 1:
                    signal.raise_signal(signal.SIGINT)
                    return np.array([0x8000000a, 510], dtype=np.uint32)
                return np.array([0xfe000100, 0x8000000a, 510], dtype=np.uint32)

            measurement.getBlock.side_effect = get_block
            with (
                patch('sys.argv', ['lidarmeasure.py', '--settings', str(config), '--until-stopped', '--preview']),
                patch('acquisition.preview_server', return_value=preview),
                patch('acquisition.device_session', return_value=nullcontext((sn, measurement))),
                patch('acquisition.measurement_clock', return_value={}),
                patch('acquisition.check_acquisition', return_value={'measurement_description': {'NumRecs': 5}}),
                patch('acquisition.time', wraps=acquisition.time) as clock,
                patch('stream_capture.shutil.disk_usage', return_value=Mock(free=10**12)),
                patch.dict('os.environ', LIDAR_RUNTIME_DIR=tmp, LIDAR_RUN_DIR='', MPLCONFIGDIR=tmp),
            ):
                clock.sleep.side_effect = [None]
                acquisition.run('measurement')

            measurement.startBlock.assert_called_once()
            self.assertEqual(measurement.startBlock.call_args.kwargs['acqTime'], 0)
            measurement.stopMeasure.assert_called_once()
            preview.__exit__.assert_called_once()
            out = Path((root / 'latest-measurement.txt').read_text())
            summary = json.loads((out / 'summary.json').read_text())
            self.assertIsNone(summary['duration_ms'])
            self.assertEqual(summary['status'], 'stopped')
            self.assertEqual(summary['rates_before_Hz'][0], 10000000)
            self.assertEqual(summary['stream']['stop_reason'], 'user')
            self.assertEqual(summary['stream']['committed_records'], 2)
            self.assertTrue((out / 'preview.json').exists())
            with np.load(out / 'waterfall.npz') as waterfall:
                self.assertGreater(waterfall['time_edges_s'][-1], 0.1)
                self.assertEqual(waterfall['counts'].sum(), 2)

    def test_preview_start_failure_still_records_and_plots(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = dict(output_dir=root, settings_source='test.json')
            profile = dict(duration_ms=100, window_ms=100, mode='T2')
            sn = Mock(deviceConfig={})
            sn.getCountRates.return_value.tolist.return_value = [1000000, 1]

            def snapshot(settings, out):
                for name in ('lidar-settings.json', 'device.ini', 'system.ini', 'system-source.ini'):
                    (out / name).write_text('{}')

            def capture(sn, measurement, settings, profile, out, rates):
                (out / 'blocks').mkdir()
                (out / 'blocks/00000000.npz').touch()
                return {'records': 1}

            with (
                patch('acquisition.load_settings', return_value=(settings, profile)),
                patch('acquisition.snapshot_settings', snapshot),
                patch('acquisition.preview_server', side_effect=RuntimeError('Address already in use')),
                patch('acquisition.device_session', return_value=nullcontext((sn, Mock()))),
                patch('acquisition.record_mount', return_value=nullcontext()),
                patch('acquisition.events', side_effect=capture) as events,
                patch('acquisition.check_rates'),
                patch('acquisition.check_acquisition', return_value={}),
                patch('acquisition.measurement_clock', return_value={}),
                patch('acquisition.generate_plots') as plot,
                patch.dict('os.environ', LIDAR_RUNTIME_DIR='/tmp', LIDAR_RUN_DIR=''),
                patch('acquisition.time.sleep') as sleep,
            ):
                acquisition.run('measurement')

            out = Path((root / 'latest-measurement.txt').read_text())
            summary = json.loads((out / 'summary.json').read_text())
            self.assertEqual(summary['status'], 'complete')
            self.assertEqual(summary['records'], 1)
            self.assertEqual(summary['preview_start_error'], 'Address already in use')
            events.assert_called_once()
            plot.assert_called_once_with(out, script='plot_waterfall.py')
            sleep.assert_called_once_with(.3)

    def test_both_wet_sweep_modes_plot_returns_and_export_after_hardware_closes(self):
        cases = [
            ['--outlet-range-m', '2.7', '--far-m', '5', '--wind-port', '/dev/test'],
            [],
        ]
        for args in cases:
            with self.subTest(live=bool(args)), tempfile.TemporaryDirectory() as tmp:
                settings, profile = load_settings('measurement', [*args, '--save-scan-replay'], moving=True)
                settings['output_dir'] = tmp
                self.assertEqual('wind_scan' in settings['motion'], bool(args))
                self.assertTrue(settings['save_scan_replay'])
                sn = Mock(deviceConfig={})
                sn.getCountRates.return_value = np.array([10000000, 1])
                preview, device, mount = MagicMock(), MagicMock(), MagicMock()
                device.__enter__.return_value = (sn, Mock())
                mount.__enter__.return_value = (Mock(), Mock())

                def capture(sn, measurement, settings, profile, out, rates, **motion):
                    (out / 'blocks').mkdir()
                    (out / 'blocks/00000000.npz').touch()
                    return {'stream': {'input_records': 0}, 'motion_complete': True}

                def replay(command, *, env, check):
                    preview.__exit__.assert_called_once()
                    device.__exit__.assert_called_once()
                    mount.__exit__.assert_called_once()
                    out = Path(command[-1])
                    plot.assert_called_once_with(out, script='plot_waterfall.py')
                    self.assertEqual(command[-3:-1], ['-m', 'lidar_feedback.replay'])
                    self.assertTrue(check)
                    (out / 'scan-replay.gif').touch()

                with (
                    patch('acquisition.load_settings', return_value=(settings, profile)),
                    patch('acquisition.preview_server', return_value=preview),
                    patch('acquisition.device_session', return_value=device),
                    patch('acquisition.record_mount', return_value=mount),
                    patch('acquisition.events', side_effect=capture),
                    patch('acquisition.check_rates'),
                    patch('acquisition.check_acquisition',
                          return_value={'measurement_description': {'NumRecs': 0}}),
                    patch('acquisition.measurement_clock', return_value={}),
                    patch('acquisition.time.sleep'),
                    patch('acquisition.generate_plots') as plot,
                    patch('acquisition.subprocess.run', side_effect=replay) as native,
                    patch.dict('os.environ', LIDAR_RUNTIME_DIR=tmp, LIDAR_RUN_DIR=''),
                ):
                    acquisition.run('measurement', moving=True)

                native.assert_called_once()
                out = Path((Path(tmp) / 'latest-measurement.txt').read_text())
                summary = json.loads((out / 'summary.json').read_text())
                self.assertEqual(summary['scan_replay'], 'scan-replay.gif')

    def test_motion_dry_run_delegates_to_sweep_without_hardware(self):
        settings, profile = load_settings('measurement', ['--dry-run'], moving=True)
        with patch('acquisition.load_settings', return_value=(settings, profile)), patch('subprocess.run') as run, patch('acquisition.device_session') as device:
            acquisition.run('measurement', moving=True)
        self.assertEqual(Path(run.call_args.args[0][1]).name, 'sweep.py')
        self.assertEqual(run.call_args.args[0][2:], settings['motion']['sweep_argv'])
        device.assert_not_called()

    def test_close_even_when_stop_fails(self):
        sn = Mock()
        sn.histogram.stopMeasure.side_effect = RuntimeError('stop failed')
        fake_module = SimpleNamespace(snAPI=Mock(return_value=sn))
        with patch.dict('sys.modules', {'snAPI': SimpleNamespace(), 'snAPI.Main': fake_module}), patch('acquisition.configure'):
            with self.assertRaisesRegex(RuntimeError, 'stop failed'):
                with acquisition.device_session({}, {}, Path('/tmp')):
                    pass
        sn.closeDevice.assert_called_once()

    def test_configuration_failure_closes_device(self):
        sn = Mock()
        with patch.dict('sys.modules', {'snAPI': SimpleNamespace(), 'snAPI.Main': SimpleNamespace(snAPI=Mock(return_value=sn))}), patch('acquisition.configure', side_effect=ValueError('invalid config')):
            with self.assertRaises(ValueError):
                with acquisition.device_session({}, {}, Path('/tmp')):
                    pass
        sn.closeDevice.assert_called_once()

    def test_plot_failure_preserves_data_and_records_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = dict(settings_source='test.json')
            profile = dict(duration_ms=1, mode='T3')
            sn = Mock(deviceConfig={})
            sn.getCountRates.return_value.tolist.return_value = [10000000]
            def snapshot(settings, out):
                for name in ('lidar-settings.json', 'device.ini', 'system.ini', 'system-source.ini'):
                    (out/name).write_text('{}')
            from contextlib import contextmanager
            @contextmanager
            def session(*args):
                yield sn, Mock()
            def capture(sn, measurement, settings, profile, out, rates):
                (out/'histogram.npz').write_bytes(b'raw data')
                return {}
            with patch('acquisition.ROOT', root), patch('acquisition.load_settings', return_value=(settings, profile)), patch('acquisition.snapshot_settings', snapshot), patch('acquisition.device_session', session), patch('acquisition.histogram', capture), patch('acquisition.check_rates'), patch('acquisition.check_acquisition', return_value={}), patch('acquisition.measurement_clock', return_value={'source': 'test'}), patch('acquisition.generate_plots', side_effect=RuntimeError('plot failed')), patch.dict('os.environ', LIDAR_RUNTIME_DIR='/tmp'), patch('acquisition.time.sleep'):
                with self.assertRaisesRegex(RuntimeError, 'plot failed'):
                    acquisition.run('capture')
            out = next((root/'output').iterdir())
            self.assertEqual(json.loads((out/'summary.json').read_text())['status'], 'failed')
            self.assertTrue((out/'histogram.npz').exists())
            self.assertFalse((root/'output'/'latest-measurement.txt').exists())

    def test_acquisition_failure_still_plots_and_preserves_original_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            settings = dict(settings_source='test.json')
            profile = dict(duration_ms=1, mode='T3')
            sn = Mock(deviceConfig={})
            sn.getCountRates.return_value.tolist.return_value = [10000000]
            def snapshot(settings, out):
                for name in ('lidar-settings.json', 'device.ini', 'system.ini', 'system-source.ini'):
                    (out/name).write_text('{}')
            from contextlib import contextmanager
            @contextmanager
            def session(*args):
                yield sn, Mock()
            def capture(sn, measurement, settings, profile, out, rates):
                (out/'histogram.npz').write_bytes(b'raw data')
                raise RuntimeError('mount cancelled')
            with patch('acquisition.ROOT', root), patch('acquisition.load_settings', return_value=(settings, profile)), patch('acquisition.snapshot_settings', snapshot), patch('acquisition.device_session', session), patch('acquisition.histogram', capture), patch('acquisition.check_rates'), patch('acquisition.check_acquisition', return_value={}), patch('acquisition.measurement_clock', return_value={'source': 'test'}), patch('acquisition.generate_plots') as plot, patch.dict('os.environ', LIDAR_RUNTIME_DIR='/tmp'), patch('acquisition.time.sleep'):
                with self.assertRaisesRegex(RuntimeError, 'mount cancelled'):
                    acquisition.run('capture')
            plot.assert_called_once()
            out = next((root/'output').iterdir())
            self.assertEqual(json.loads((out/'summary.json').read_text())['status'], 'failed')
            self.assertTrue((out/'histogram.npz').exists())
            self.assertFalse((root/'output'/'latest-measurement.txt').exists())

    def test_invalid_duration_rejected_before_hardware(self):
        settings = json.loads((acquisition.ROOT/'lidar-settings.json').read_text())
        settings['profiles']['measurement']['duration_ms'] = 0
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'settings.json'
            path.write_text(json.dumps(settings))
            with self.assertRaisesRegex(ValueError, 'duration_ms'):
                load_settings('measurement', ['--settings', str(path)])

class AcquisitionDataTests(unittest.TestCase):
    def test_histogram_exports_and_selected_channel_summary(self):
        sn = Mock()
        measurement = Mock()
        measurement.getData.return_value = (np.array([[0, 0], [1, 2], [8, 3]]), np.array([0, 80]))
        with tempfile.TemporaryDirectory() as tmp:
            result = acquisition.histogram(sn, measurement, {'plot': {'channel': 2}},
                       dict(duration_ms=1, save_ptu=False, export_bins=2, expected_bin_width_ps=80, mode='T3'), Path(tmp), [])
            self.assertEqual(result['peak_channel'], 2)
            self.assertEqual(result['peak_counts'], 8)
            self.assertEqual(result['channel_counts'], [0, 3, 11])
            self.assertTrue((Path(tmp)/'histogram.npz').exists())

    def test_hardware_flags_use_selected_device(self):
        sn = Mock(deviceConfig={'Index': 3}, measDescription={'WarningsFlag': 0, 'StopReason': 'TimeOver'})
        library = Mock()
        library.MH_GetFlags.return_value = 0
        with patch('acquisition.ct.CDLL', return_value=library), patch.dict('os.environ', LIDAR_RUNTIME_DIR='/tmp'):
            acquisition.check_acquisition(sn, 'T3')
        self.assertEqual(library.MH_GetFlags.call_args.args[0].value, 3)

    def test_start_epoch_preserves_all_96_bits_and_reports_errors(self):
        import ctypes as ct
        epoch = 1789150000 * 10**12 + 123456789012
        library = Mock()
        def get_start(index, *words):
            self.assertEqual(index, 3)
            for pointer, shift in zip(words, (64, 32, 0)):
                ct.cast(pointer, ct.POINTER(ct.c_uint32))[0] = (epoch >> shift) & 0xffffffff
            return 0
        library.MH_GetStartTime.side_effect = get_start
        with patch('acquisition.ct.CDLL', return_value=library), patch.dict('os.environ', LIDAR_RUNTIME_DIR='/tmp'):
            clock = acquisition.measurement_clock(Mock(deviceConfig={'Index': 3}))
            self.assertEqual(int(clock['measurement_start_unix_ps']), epoch)
            self.assertEqual(clock['measurement_start_unix_seconds'], 1789150000)
            self.assertEqual(clock['measurement_start_subsecond_ps'], 123456789012)
            library.MH_GetStartTime.side_effect = None
            library.MH_GetStartTime.return_value = -1
            with self.assertRaisesRegex(RuntimeError, 'MH_GetStartTime failed'):
                acquisition.measurement_clock(Mock(deviceConfig={'Index': 3}))
            library.MH_GetStartTime.return_value = 0
            with self.assertRaisesRegex(RuntimeError, 'returned zero'):
                acquisition.measurement_clock(Mock(deviceConfig={'Index': 3}))

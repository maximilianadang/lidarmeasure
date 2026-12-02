import json
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from plot_motion import plot_motion


class MotionPlotTests(unittest.TestCase):
    def test_damp_run_replots_from_mount_and_wind_logs(self):
        with TemporaryDirectory() as temp:
            out = Path(temp)
            (out / 'logs').mkdir()
            (out / 'summary.json').write_text(json.dumps({'mode': 'damp', 'status': 'completed'}))
            coordinates = [
                {'started_monotonic_s': 10, 'finished_monotonic_s': 10.01,
                 'azimuth_deg': 0, 'elevation_deg': 0},
                {'started_monotonic_s': 11, 'finished_monotonic_s': 11.01,
                 'azimuth_deg': 10, 'elevation_deg': 0},
            ]
            events = [
                {'event': 'plan', 'began_monotonic_s': 10},
                {'event': 'target', 'issued_at': 10, 'commanded_azel': [0, 0]},
                {'event': 'target', 'issued_at': 11, 'commanded_azel': [10, 0]},
                {'event': 'wind', 'received_monotonic_s': 10, 'speed_m_s': .5, 'wind_from_deg': 241},
                {'event': 'target', 'issued_at': 11.5, 'commanded_azel': None},
                {'event': 'wind', 'received_monotonic_s': 11.5, 'speed_m_s': 0, 'wind_from_deg': None},
            ]
            for path, rows in [(out / 'mount-coordinates.jsonl', coordinates),
                               (out / 'logs' / 'sweep.jsonl', events)]:
                path.write_text(''.join(json.dumps(row) + '\n' for row in rows))

            plot_motion(out)

            self.assertTrue((out / 'motion.png').read_bytes().startswith(b'\x89PNG'))

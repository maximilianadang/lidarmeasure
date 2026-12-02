"""Plot mount motion and any LiDAR data on their shared time origin."""
import argparse
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parent))
from plotting import mark_incomplete
import numpy as np
import matplotlib
matplotlib.use('Agg')
from matplotlib import pyplot as plt
from histogram_data import capture_histograms, capture_period_ps
from range_transform import WRAPPED_RANGE_LABEL, range_axis


def _plot_damp_motion(directory, summary, start_s, end_s):
    """Plot commanded and measured pointing on the mount's own clock."""
    coordinates = [json.loads(line) for line in
                   (directory / 'mount-coordinates.jsonl').read_text().splitlines()]
    if not coordinates:
        raise ValueError('Motion plotting needs a mount sample')
    events = [json.loads(line) for line in
              (directory / 'logs' / 'sweep.jsonl').read_text().splitlines()]
    began = next((row['began_monotonic_s'] for row in events if row['event'] == 'plan'),
                 coordinates[0]['started_monotonic_s'])
    measured = np.array([
        ((row['started_monotonic_s'] + row['finished_monotonic_s']) / 2 - began,
         row['azimuth_deg'], row['elevation_deg'])
        for row in coordinates
    ])
    commanded = np.array([(row['issued_at'] - began, *(row['commanded_azel'] or (None, None)))
                          for row in events if row['event'] == 'target'], dtype=float)
    wind = np.array([(row['received_monotonic_s'] - began, row['speed_m_s'], row['wind_from_deg'])
                     for row in events if row['event'] == 'wind'], dtype=float)

    fig, axes = plt.subplots(4 if wind.size else 2, sharex=True,
                             figsize=(10, 8 if wind.size else 5), layout='constrained')
    try:
        for index, label in enumerate(('Azimuth (°)\n+ right', 'Elevation (°)')):
            axis = axes[index]
            axis.axhline(0, color='0.7', linewidth=.8)
            if commanded.size:
                axis.plot(commanded[:, 0], commanded[:, index + 1], '--', label='Commanded')
            axis.plot(measured[:, 0], measured[:, index + 1], '.-', markersize=2, label='Measured')
            axis.set_ylabel(label)
            axis.legend(loc='best')
        if wind.size:
            axes[2].plot(wind[:, 0], wind[:, 1], '.-', markersize=3)
            axes[2].set_ylabel('Wind speed (m/s)')
            axes[3].plot(wind[:, 0], wind[:, 2], '.', markersize=3)
            axes[3].set_ylabel('Wind from (°)')
        axes[-1].set_xlabel('Time from sweep start (s)')
        if start_s is not None or end_s is not None:
            axes[-1].set_xlim(left=start_s, right=end_s)
        fig.suptitle(f"Damp run · {summary['status']}")
        fig.savefig(directory / 'motion.png', dpi=180)
    finally:
        plt.close(fig)
    print('PLOT', directory / 'motion.png', flush=True)


def plot_motion(directory, start_s=None, end_s=None, color_max=None):
    directory = Path(directory)
    summary_path = directory / 'summary.json'
    if summary_path.is_file():
        summary = json.loads(summary_path.read_text())
        if summary.get('mode') == 'damp':
            return _plot_damp_motion(directory, summary, start_s, end_s)
    settings = json.loads((directory / 'lidar-settings.json').read_text())
    profile, config = settings['profiles']['measurement'], settings['plot']

    if profile.get('kind') == 'background':
        print('MOTION plot skipped: background events have no range')
        return
    if color_max is not None and (not np.isfinite(color_max) or color_max <= 0):
        raise ValueError('color-max must be finite and positive')

    clock = json.loads((directory / 'clock.json').read_text())
    rows = [json.loads(line) for line in (directory / 'mount-coordinates.jsonl').read_text().splitlines()]

    if len(rows) < 2: raise ValueError('Motion plotting needs at least two mount samples')

    # Subtract integer epoch seconds first to avoid adding Unix magnitude to photon times.
    mt = np.array([(r['started_unix_s'] - clock['measurement_start_unix_seconds'] +
                    r['finished_unix_s'] - clock['measurement_start_unix_seconds']) / 2 for r in rows])
    mt -= clock['measurement_start_subsecond_ps'] / 1e12
    if np.any(np.diff(mt) <= 0): raise ValueError('Mount Unix timestamps are not strictly increasing')

    t, r, counts, histogram, _, _, interval = capture_histograms(directory, profile, config, start_s, end_s)
    centers, ranges = (t[:-1] + t[1:]) / 2, (r[:-1] + r[1:]) / 2

    angles = np.array([[row['azimuth_deg'], row['elevation_deg']] for row in rows])
    az, el = [np.interp(centers, mt, values, left=np.nan, right=np.nan) for values in angles.T]
    selected = np.isfinite(el)
    selected_az = np.isfinite(az)
    period_ps = capture_period_ps(directory, profile)
    lower, upper = range_axis(config, period_ps, 50)
    range_label = WRAPPED_RANGE_LABEL if period_ps is not None else 'Range (m)'
    visible = (ranges >= lower) & (ranges <= upper) if upper is not None else ranges >= lower
    fig = plt.figure(figsize=(18, 7), layout='constrained')
    gs = fig.add_gridspec(3, 3, width_ratios=[2, 1, 1])

    waterfall, hist, polar, azimuth, motion = (fig.add_subplot(gs[:, 0]), fig.add_subplot(gs[0, 1:]),
                                    fig.add_subplot(gs[1, 1], projection='polar'), fig.add_subplot(gs[2, 1], projection='polar'), fig.add_subplot(gs[1, 2]))

    mesh = waterfall.pcolormesh(t, r, counts.T, cmap='inferno', vmin=0, vmax=color_max, rasterized=True)
    fig.colorbar(mesh, ax=waterfall, label='Photon counts per time/range bin')
    waterfall.set(xlabel='Acquisition time (s)', ylabel=range_label, ylim=(lower, upper), title='Full recording')
    hist.stairs(histogram, r)
    hist.set(xlabel=range_label, ylabel='Photon counts', xlim=(lower, upper), title=f'Histogram: {interval[0]:g}–{interval[1]:g} s')

    if selected.any() and visible.any():
        theta, radius = np.meshgrid(np.deg2rad(el[selected]), ranges[visible], indexing='ij')
        polar.scatter(theta.ravel(), radius.ravel(), c=counts[np.ix_(selected, visible)].ravel(),
                      cmap='inferno', norm=mesh.norm, s=5, rasterized=True)
        polar.set_thetamin(min(-10, float(el[selected].min()) - 1))
        polar.set_thetamax(max(10, float(el[selected].max()) + 1))
    else: polar.text(.5, .5, 'No aligned samples in recording', transform=polar.transAxes, ha='center')
    polar.set_ylim(0, upper if upper is not None else r[-1])
    polar.set_title('Full capture: elevation / range (m)\nAzimuth varies; repeated directions overlap', fontsize=9)

    if selected_az.any() and visible.any():
        theta, radius = np.meshgrid(np.deg2rad(az[selected_az]), ranges[visible], indexing='ij')
        azimuth.scatter(theta.ravel(), radius.ravel(), c=counts[np.ix_(selected_az, visible)].ravel(),
                      cmap='inferno', norm=mesh.norm, s=5, rasterized=True)
        azimuth.set_thetamin(min(-10, float(az[selected_az].min()) - 1))
        azimuth.set_thetamax(max(10, float(az[selected_az].max()) + 1))
    else: azimuth.text(.5, .5, 'No aligned samples in recording', transform=azimuth.transAxes, ha='center')
    azimuth.set_ylim(0, upper if upper is not None else r[-1])
    azimuth.set_title('Full capture: azimuth', fontsize=9)

    motion.plot(mt, angles[:, 0], label='Azimuth')
    motion.plot(mt, angles[:, 1], label='Elevation')
    motion.set(xlabel='Acquisition time (s)', ylabel='Angle (degrees)', xlim=(t[0], t[-1]))
    motion.legend()

    mark_incomplete(fig, directory)
    fig.savefig(directory / 'motion.png', dpi=180)
    plt.close(fig)
    np.savetxt(directory / 'motion-alignment.csv', np.column_stack((centers, az, el)), delimiter=',',
               header='acquisition_time_s,azimuth_deg,elevation_deg', comments='')
    print('PLOT', directory / 'motion.png', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture_directory', type=Path)
    parser.add_argument('--start-seconds', type=float)
    parser.add_argument('--end-seconds', type=float)
    parser.add_argument('--color-max', type=float)
    args = parser.parse_args()
    plot_motion(args.capture_directory, args.start_seconds, args.end_seconds, args.color_max)

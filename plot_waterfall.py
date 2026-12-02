"""Build a waterfall from a saved continuous recording without hardware."""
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
from range_transform import METERS_PER_PS, WRAPPED_RANGE_LABEL, range_axis, weight_counts

from histogram_data import capture_histograms, capture_timing, range_bin_exposure
from run_paths import ROOT, read_settings
from waterfall_background import background_bins, subtract_background


def latest_capture(output):
    runs = sorted(output.glob('[0-9]*T*Z*'), key=lambda run: run.name.split('Z', 1)[0], reverse=True)
    for run in runs:
        if not (run / 'lidar-settings.json').is_file():
            continue
        progress = run / 'stream-progress.json'
        if progress.is_file():
            if not (run / 'blocks' / '00000000.npz').is_file():
                continue
            state = json.loads(progress.read_text())
            if state.get('blocks', 0) > 0 and state.get('status') not in ('acquiring', 'stopping', 'processing'):
                return run
        elif (run / 'decoded-events.npz').is_file():
            return run
    return None


def plot_capture(directory, start_s=None, end_s=None, raw_counts=True, color_max=None, *,
                 remove_background=False, target_range_m=None, background_range_m=None, range_m=None):
    if color_max is not None and (not np.isfinite(color_max) or color_max <= 0):
        raise ValueError('color-max must be a finite positive number')
    if range_m is not None and (not np.isfinite(range_m).all() or range_m[0] >= range_m[1]):
        raise ValueError('--range-m requires finite, increasing limits')
    directory = Path(directory)
    settings = json.loads((directory / 'lidar-settings.json').read_text())
    profiles = settings['profiles']
    profile, config = profiles.get('measurement', profiles.get('waterfall')), settings['plot']
    remove_background = remove_background or target_range_m is not None or background_range_m is not None
    if remove_background and profile.get('kind') == 'background':
        raise ValueError('Background subtraction requires a recording with range data')
    if range_m is not None and profile.get('kind') == 'background':
        raise ValueError('Background recordings have no distance axis')
    time_edges, range_edges, counts, histogram, selected_total, effective_window, interval = capture_histograms(
        directory, profile, config, start_s, end_s)
    if profile.get('kind') == 'background':
        if not raw_counts: raise ValueError('Background counts have no range or R⁴ transform')
        counts = counts[:, 0]
        np.savez(directory / 'background.npz', time_edges_s=time_edges, counts=counts)
        np.savetxt(directory / 'background.csv', np.column_stack((time_edges[:-1], time_edges[1:], counts)),
                   delimiter=',', header='start_s,end_s,photon_counts', comments='')
        fig, ax = plt.subplots(figsize=(10, 5), constrained_layout=True)
        ax.stairs(counts, time_edges)
        ax.set(xlabel='Acquisition time (s)', ylabel='Photon counts per window',
               title=f'CH{config["channel"]} background counts — {effective_window:g} ms windows', ylim=(0, None))
        mark_incomplete(fig, directory)
        fig.savefig(directory / 'background.png', dpi=180)
        plt.close(fig)
        print('PLOT', (directory / 'background.png').resolve(), flush=True)
        return
    start_s, end_s = interval
    period_ps, tick_ps = capture_timing(directory, profile)
    range_label = WRAPPED_RANGE_LABEL if period_ps is not None else 'Range (m), fixed reference calibration'
    lower, upper = range_axis(config, period_ps, 20) if range_m is None else range_m
    ranges = (range_edges[:-1] + range_edges[1:]) / 2 if period_ps is not None else range_edges[:-1]
    weighted = weight_counts(counts, ranges)
    integrated = counts.sum(axis=0)
    suffix = '-background-subtracted' if remove_background else ''
    csv_columns = [range_edges[:-1], range_edges[1:], histogram,
                   np.full(len(histogram), start_s), np.full(len(histogram), end_s)]
    csv_header = 'range_start_m,range_end_m,photon_counts,interval_start_s,interval_end_s'
    csv_formats = ['%.12g', '%.12g', '%d', '%.12g', '%.12g']
    extra_arrays, background_metadata = {}, {}
    values = counts if raw_counts else weighted
    hist_values = histogram if raw_counts else weight_counts(histogram, ranges)
    if remove_background:
        exposure = range_bin_exposure(range_edges, profile, config, period_ps, tick_ps)
        pulse_ns = settings.get('experiment', {}).get('laser_pulse_width_ns', 3.5)
        guard_m = max(np.diff(range_edges)[0], pulse_ns * 1000 * METERS_PER_PS)
        bins, target_m = background_bins(integrated, range_edges, exposure, guard_m,
                                         target_m=target_range_m, band_m=background_range_m)
        net = subtract_background(counts, exposure, bins)
        net_histogram = subtract_background(histogram, exposure, bins)
        values = net if raw_counts else weight_counts(net, ranges)
        hist_values = net_histogram if raw_counts else weight_counts(net_histogram, ranges)
        extra_arrays = dict(background_subtracted_counts=net, background_subtracted_histogram_counts=net_histogram,
                            background_bins=bins, range_bin_exposure=exposure)
        csv_columns.append(net_histogram)
        csv_formats.append('%.12g')
        csv_header += ',background_subtracted_counts'
        background_metadata = dict(target_range_m=target_m, requested_range_m=background_range_m,
                                   target_guard_m=guard_m if target_m is not None else None,
                                   used_range_m=[range_edges[:-1][bins][0], range_edges[1:][bins][-1]],
                                   used_bins=int(bins.sum()))
    np.savetxt(directory / f'histogram{suffix}.csv', np.column_stack(csv_columns),
               delimiter=',', header=csv_header, fmt=csv_formats, comments='')
    np.savez(directory / f'waterfall{suffix}.npz', time_edges_s=time_edges, range_edges_m=range_edges,
             counts=counts, counts_over_r4=weighted, histogram_counts=histogram,
             histogram_interval_s=[start_s, end_s], integrated_counts=integrated, **extra_arrays)
    stem = ('waterfall' if raw_counts else 'waterfall-counts-over-r4') + suffix
    quantity = 'Net photon counts' if remove_background else 'Photon counts'
    color_label = (f'{quantity} per time/range bin' if raw_counts else
                   f'{quantity} / R⁴ per time/range bin (counts m⁻⁴)')
    fig, (ax, hist_ax) = plt.subplots(1, 2, figsize=(15, 6), constrained_layout=True,
                                      gridspec_kw={"width_ratios": [1.5, 1]})
    mesh = ax.pcolormesh(time_edges, range_edges, np.ma.masked_less_equal(values.T, 0),
                        shading='flat', cmap='inferno',
                        vmin=0 if remove_background or color_max is not None else None, vmax=color_max)
    ax.set_facecolor('#080510')
    fig.colorbar(mesh, ax=ax, label=color_label)
    ax.set(xlabel='Elapsed acquisition time (s)', ylabel=range_label,
           title=f'CH{config["channel"]} continuous lidar waterfall\n{time_edges[-1]-time_edges[0]:g} s displayed; {effective_window:g} ms windows')
    ax.set_ylim(lower, upper)
    if lower < range_edges[0]:
        ax.axhspan(lower, range_edges[0], color='0.92', hatch='//', label='Outside selected range branch')
        ax.legend(loc='upper right')
    ax.axvspan(start_s, end_s, facecolor='cyan', alpha=0.15)
    ax.axvline(start_s, color='cyan', linewidth=1)
    ax.axvline(end_s, color='cyan', linewidth=1)
    hist_ax.stairs(hist_values, range_edges, color='#167c9c')
    hist_ax.set(xlabel=range_label,
                ylabel=f'{quantity} per range bin' if raw_counts else f'{quantity} / R⁴ (counts m⁻⁴)',
                title=f'CH{config["channel"]} histogram: {start_s:g}–{end_s:g} s\n'
                      f'{end_s-start_s:g} s integration', xlim=(lower, upper))
    if remove_background:
        hist_ax.axhline(0, color='0.5', linewidth=.75)
    else:
        hist_ax.set_ylim(bottom=0)
    hist_ax.grid(alpha=.2)
    mark_incomplete(fig, directory)
    fig.savefig(directory / f'{stem}.png', dpi=180)
    plt.close(fig)
    metadata = dict(color_max_requested=color_max, color_limits=list(mesh.get_clim()),
                    range_limits_m=list(ax.get_ylim()),
                    effective_window_ms=effective_window, requested_window_ms=profile['window_ms'], reference_calibration=config, windows=len(time_edges)-1,
                    counts_plotted=int(counts.sum()), selected_channel_records=selected_total,
                    records_outside_plot=int(selected_total-counts.sum()),
                    time_axis='Elapsed acquisition seconds; hardware timestamp origin retained',
                    window_durations_s=np.diff(time_edges).tolist(),
                    color='raw counts, linear scale' if raw_counts else 'raw counts / range_m**4, linear scale',
                    histogram_interval_s=[start_s, end_s], histogram_counts=int(histogram.sum()),
                    background_subtracted=remove_background,
                    zero_counts='masked as dark background',
                    partial_final_window='raw counts, not normalized by exposure duration')
    if remove_background:
        metadata.update(background=background_metadata, color=color_label + ', linear scale',
                        zero_counts='nonpositive waterfall values masked as dark background',
                        partial_final_window='net counts per window, without exposure normalization')
    if period_ps is not None:
        metadata.update(fold_period_ps=period_ps, range_ambiguity_m=period_ps * METERS_PER_PS)
    (directory / f'{stem}-summary.json').write_text(json.dumps(metadata, indent=2)+'\n')
    print('PLOT', directory / f'{stem}.png', flush=True)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('capture_directory', nargs='?', type=Path,
                        help='Capture directory (default: newest saved capture with detector data)')
    parser.add_argument('--start-seconds', type=float, help='Histogram interval start; waterfall always shows full capture')
    parser.add_argument('--end-seconds', type=float, help='Histogram interval end (exclusive)')
    colors = parser.add_mutually_exclusive_group()
    colors.add_argument('--raw-counts', dest='raw_counts', action='store_true', default=True,
                        help='Plot raw photon counts (default)')
    colors.add_argument('--counts-over-r4', dest='raw_counts', action='store_false',
                        help='Divide photon counts by range to the fourth power')
    parser.add_argument('--color-max', type=float, help='Colorbar maximum; larger values saturate (default: automatic)')
    parser.add_argument('--range-m', type=float, nargs=2, metavar=('MIN', 'MAX'),
                        help='Distance limits in meters for waterfall and histogram (default: saved settings)')
    parser.add_argument('--subtract-background', action='store_true',
                        help='Estimate background beyond the strongest supported return and subtract it')
    background = parser.add_mutually_exclusive_group()
    background.add_argument('--target-range-m', type=float, metavar='DISTANCE',
                            help='Subtract background beyond the specified target distance in meters')
    background.add_argument('--background-range-m', type=float, nargs=2, metavar=('START', 'END'),
                            help='Subtract background estimated in this range band in meters')
    args = parser.parse_args()
    directory = args.capture_directory
    if directory is None:
        settings = read_settings(ROOT / 'lidar-settings.json')
        output = Path(settings.get('output_dir', ROOT / 'output'))
        directory = latest_capture(output)
        if directory is None:
            parser.error(f'No saved capture with detector data in {output}. Pass a capture directory explicitly.')
    try:
        plot_capture(directory, args.start_seconds, args.end_seconds, args.raw_counts, args.color_max,
                     remove_background=args.subtract_background, target_range_m=args.target_range_m,
                     background_range_m=args.background_range_m, range_m=args.range_m)
    except ValueError as exc:
        parser.error(str(exc))

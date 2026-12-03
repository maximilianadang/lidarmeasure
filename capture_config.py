"""Shared capture configuration; importing this module does not open hardware."""
import argparse
import configparser
import csv
import json
import math
import sys
from dataclasses import asdict
from io import StringIO
from pathlib import Path
from run_paths import read_settings

ROOT = Path(__file__).resolve().parent


_WIND_OPTIONS = (
    ('outlet_range_m', float, 'Slant range from the LiDAR to the outlet at zero'),
    ('far_m', float, 'End distance along the scan direction from the outlet in meters'),
    ('near_m', float, 'Start distance along the scan direction from the outlet in meters'),
    ('height_m', float, 'Traverse height above the outlet in meters'),
    ('wind_port', str, 'Thies anemometer serial device'),
    ('wind_baud', int, 'Thies anemometer baud rate'),
    ('wind_north_deg', float, 'Clockwise angle from the zero heading to sensor north'),
    ('baseline_elevation_deg', float, 'Elevation of the zero beam in degrees'),
    ('baseline_roll_deg', float, 'Roll of the zero frame in degrees'),
)


def _add_wind_scan_arguments(parser):
    group = parser.add_argument_group('live near-to-far wind scan')
    group.add_argument('--wind-scan', type=Path, help='Read scan geometry and wind settings from a JSON file')
    for name, convert, help_text in _WIND_OPTIONS:
        group.add_argument('--' + name.replace('_', '-'), type=convert, help=help_text)
    group.add_argument('--traverse-s', type=float, help='Sweep duration in seconds')
    group.add_argument('--approach-s', type=float, help='Seconds to approach the start of the sweep (default: 0)')


def _wind_scan_settings(args):
    overrides = {name: getattr(args, name) for name, _, _ in _WIND_OPTIONS if getattr(args, name) is not None}
    if args.wind_scan is None and not overrides:
        return None
    if args.delta:
        raise ValueError('Wind scans use absolute pointing')
    if args.wind_scan:
        wind_path = args.wind_scan.resolve()
        wind = json.loads(wind_path.read_text())
        if not isinstance(wind, dict):
            raise ValueError('Wind scan JSON must contain an object')
        if 'wind_reader' in wind:
            wind['wind_reader'] = str((wind_path.parent / wind['wind_reader']).resolve())
    else:
        required = ('outlet_range_m', 'far_m', 'wind_port')
        missing = ['--' + name.replace('_', '-') for name in required if name not in overrides]
        if missing:
            raise ValueError('Wind scan requires ' + ', '.join(missing))
        wind = {}
    wind.update(overrides)
    from mount_motion import feedback_module
    return asdict(feedback_module('downwind').DownwindScanConfig(**wind))


def _apply_motion_timing(motion, args, settings_path, read_waypoints):
    if args.traverse_s is None:
        if args.approach_s is not None:
            raise ValueError('--approach-s requires --traverse-s')
        if args.path is None and not motion.get('path'):
            raise ValueError('Specify --path or supply wind scan timing with --traverse-s')
        csv_path = args.path.resolve() if args.path else (settings_path.parent / motion['path']).resolve()
        points = read_waypoints(csv_path)
        motion.update(path=str(csv_path), csv_source=csv_path.read_text())
    else:
        if 'wind_scan' not in motion:
            raise ValueError('--traverse-s requires a wind scan')
        if args.path is not None:
            raise ValueError('Choose --traverse-s or --path for sweep timing')
        approach_s = 0 if args.approach_s is None else args.approach_s
        if not math.isfinite(approach_s) or approach_s < 0:
            raise ValueError('--approach-s must be finite and nonnegative')
        if not math.isfinite(args.traverse_s) or args.traverse_s <= 0:
            raise ValueError('--traverse-s must be finite and positive')
        if not math.isfinite((approach_s + args.traverse_s) * 1000):
            raise ValueError('Wind scan duration is too large')
        # Live targets come from the wind. The sweep consumes only these segment durations.
        points = [(0, 0, args.traverse_s)]
        if approach_s:
            points.insert(0, (0, 0, approach_s))
        snapshot = StringIO()
        writer = csv.writer(snapshot, lineterminator='\n')
        writer.writerow(('az', 'el', 'duration'))
        writer.writerows(points)
        motion.pop('path', None)
        motion['csv_source'] = snapshot.getvalue()
    motion['targets'] = [dict(azimuth=az, elevation=el, duration_s=duration)
                         for az, el, duration in points]


def load_settings(profile_name, argv=None, moving=False):
    bootstrap = argparse.ArgumentParser(add_help=False)
    bootstrap.add_argument('--settings', type=Path, default=ROOT / ('motion-settings.json' if moving else 'lidar-settings.json'))
    known, _ = bootstrap.parse_known_args(argv)
    path = known.settings.resolve()
    settings = read_settings(path)
    parser = argparse.ArgumentParser(parents=[bootstrap])
    parser.add_argument('--preview', action=argparse.BooleanOptionalAction, default=None,
                        help='Serve a live view of streaming returns for manual viewing')
    motion = settings.get('motion')
    mount = settings.get('mount', {})
    if motion:
        sys.path.insert(0, str((ROOT / mount['repo']).resolve()))
        from astromount_sequence import read_waypoints, add_arguments, controller_values, MOTION_FIELDS
        from astromount_config import FRAME, motion_defaults
        motion = settings['motion'] = {**motion_defaults(), **motion}
        add_arguments(parser, path_required=False, defaults=motion,
                      delta_help='Accumulate deltas from initial measured pointing and planned endpoints')
        parser.add_argument('--stop-at-end', action='store_true',
                            help='Stop the mount when the scheduled sweep duration elapses')
        parser.add_argument('--save-scan-replay', action='store_true',
                            help='Export a lidar-feedback simulation replay after capture and mount shutdown')
        parser.add_argument('--forward-fixed-scan', action='store_true', help=argparse.SUPPRESS)
        _add_wind_scan_arguments(parser)
    elif profile_name == 'measurement' and not moving:
        timing = parser.add_mutually_exclusive_group()
        # Omitted flags leave the profile unchanged. None means open-ended.
        timing.add_argument('--duration-ms', type=int, metavar='MS', default=argparse.SUPPRESS,
                            help='Override the configured recording duration in milliseconds')
        timing.add_argument('--until-stopped', dest='duration_ms', action='store_const', const=None,
                            default=argparse.SUPPRESS, help='Record until Ctrl+C')
    args = parser.parse_args(argv)
    if args.preview is not None:
        settings.setdefault('preview', {})['enabled'] = args.preview
    if motion:
        if 'targets' in motion or 'speed_deg_s' in motion: raise ValueError('Use sweep CSV input for lidarmove')
        settings['save_scan_replay'] = args.save_scan_replay
        wind_scan = _wind_scan_settings(args)
        if wind_scan is not None:
            motion['wind_scan'] = wind_scan
        _apply_motion_timing(motion, args, path, read_waypoints)
        if args.forward_fixed_scan and 'wind_scan' not in motion and not args.delta:
            if any(abs(FRAME.forward(*FRAME.inverse(target['azimuth'], target['elevation']))[0]) >= 90
                   for target in motion['targets']):
                raise ValueError('Sweep CSV points outside the forward half of the outlet zero. '
                                 'Regenerate the scan CSV before moving the mount.')
            from mount_motion import feedback_module
            geometry = feedback_module('scan_record').fixed_scan_geometry(motion)
            if geometry is not None:
                motion['fixed_scan'] = geometry
        motion.update(delta=args.delta, dry_run=args.dry_run, timeout_s=args.timeout,
                      polarity=str(args.polarity.resolve()), driver='sweep.py', stop_at_end=args.stop_at_end)
        motion.update(controller_values(args))
        mount.update(port=args.port, baseline=str(args.baseline.resolve()),
                     pitch_sign=FRAME.pitch_sign, yaw_sign=FRAME.yaw_sign)
        if 'path' in motion:
            motion['sweep_argv'] = ['--path', motion['path'], '--timeout', str(args.timeout),
                                   '--port', args.port, '--baseline', str(args.baseline.resolve()),
                                   '--polarity', str(args.polarity.resolve())]
            if args.delta: motion['sweep_argv'].append('--delta')
            if args.dry_run: motion['sweep_argv'].append('--dry-run')
            for key in MOTION_FIELDS:
                motion['sweep_argv'].extend(['--' + key.replace('_', '-'), str(motion[key])])
    else:
        mount.pop('baseline', None)  # Stationary logging resolves Astromount's active zero.
    profile = settings["profiles"][profile_name]
    if settings.get('motion'):
        from mount_motion import validate_motion
        motion = settings['motion']
        validate_motion(motion)
        profile['duration_ms'] = max(profile.get('window_ms', 1), math.ceil(1000 * sum(
            target.get('duration_s', motion['timeout_s']) for target in motion['targets'])))
    streaming = 'window_ms' in profile
    if hasattr(args, 'duration_ms'):
        profile['duration_ms'] = args.duration_ms
    duration_ms = profile['duration_ms']
    if duration_ms is None and (not streaming or moving):
        raise ValueError('An open-ended duration requires stationary streaming acquisition')
    profile['raw_t2'] = streaming and profile['mode'] == 'T2'
    kind = profile.get('kind', 'range')
    limit = profile.get('preview_max_events', 10000)
    if type(limit) is not int or limit <= 0: raise ValueError('preview_max_events must be a positive integer')
    if kind not in ('range', 'background'): raise ValueError('kind must be range or background')
    if kind == 'background' and (not streaming or profile['mode'] != 'T2'):
        raise ValueError('Background counting requires streaming T2')
    expected_mode = profile['mode']
    if expected_mode not in ('T2', 'T3'): raise ValueError('mode must be T2 or T3')
    keys = ["duration_ms"] if duration_ms is not None else []
    keys += ["window_ms", "max_records", "poll_ms", "preview_max_columns"] if streaming else ["export_bins"]
    keys += ["bin_width_ps", "num_bins"] if expected_mode == "T2" else ["expected_bin_width_ps"]
    for key in keys:
        if type(profile[key]) is not int or profile[key] <= 0: raise ValueError(f"{key} must be a positive integer")
    if expected_mode == "T2" and profile.get("export_bins", profile["num_bins"]) > profile["num_bins"]:
        raise ValueError("export_bins exceeds num_bins")
    if expected_mode == "T3" and (type(profile["binning_code"]) is not int or not 0 <= profile["binning_code"] <= 24):
        raise ValueError("Invalid binning_code")
    if type(profile["save_ptu"]) is not bool: raise ValueError("save_ptu must be a JSON boolean")
    if streaming and duration_ms is not None and profile["window_ms"] > duration_ms:
        raise ValueError("window_ms must not exceed duration_ms")
    if streaming:
        for key, default in [('chunk_records', 1000000), ('chunk_seconds', 5)]:
            value = profile.get(key, default)
            if type(value) is not int or value <= 0: raise ValueError(f'{key} must be a positive integer')
        reserve = profile["min_free_disk_gb"]
        if type(reserve) not in (float, int) or not math.isfinite(reserve) or reserve <= 0:
            raise ValueError("min_free_disk_gb must be finite and positive")
    if expected_mode == "T3" and "num_bins" in profile:
        bins = profile["num_bins"]
        if type(bins) is not int or bins < 1024 or bins > 32768 or bins & (bins - 1):
            raise ValueError("T3 num_bins must be a power of two from 1024 to 32768")
        if profile.get("export_bins", bins) > bins: raise ValueError("export_bins exceeds num_bins")
    settings["device_serial"] = str(settings["device_serial"])
    for key in ("system_ini", "device_ini"):
        settings[key] = str((path.parent / settings[key]).resolve())
        if not Path(settings[key]).is_file(): raise FileNotFoundError(settings[key])
    plot = settings["plot"]
    for key in ("reference_distance_m", "reference_delay_ns"):
        if type(plot[key]) not in (int, float) or not math.isfinite(plot[key]): raise ValueError(f"Invalid plot {key}")
    if plot["reference_distance_m"] < 0: raise ValueError("Reference distance must be nonnegative")
    if type(plot["channel"]) is not int or not 1 <= plot["channel"] <= 4:
        raise ValueError("Plot channel must be CH1 through CH4")
    window = plot["delay_window_ns"]
    if len(window) != 2 or not all(type(x) in (int, float) and math.isfinite(x) for x in window) or not 0 <= window[0] < window[1]:
        raise ValueError("Invalid delay_window_ns")
    if plot["y_transform"] != "counts_divided_by_range_fourth_power": raise ValueError("Unsupported plot y_transform")
    lower, upper = plot.get("range_axis_min_m", 0), plot.get("range_axis_max_m")
    if type(lower) not in (int, float) or not math.isfinite(lower) or lower < 0:
        raise ValueError("range_axis_min_m must be finite and nonnegative")
    if upper is not None and (type(upper) not in (int, float) or not math.isfinite(upper) or upper <= lower):
        raise ValueError("range_axis_max_m must exceed range_axis_min_m or be null")
    settings["output_dir"] = str((path.parent / settings.get("output_dir", "output")).resolve())
    settings["settings_source"] = str(path)
    return settings, profile


def snapshot_settings(settings, out):
    """Freeze the exact inputs before opening the device; load these copies."""
    snapshot = dict(settings, system_ini="system.ini", device_ini="device.ini")
    (out / "lidar-settings.json").write_text(json.dumps(snapshot, indent=2) + "\n")
    (out / "device.ini").write_text(Path(settings["device_ini"]).read_text())
    source = Path(settings["system_ini"]).read_text()
    (out / "system-source.ini").write_text(source)
    system = configparser.ConfigParser()
    system.optionxform = str
    system.read_string(source)
    if not system.has_section("Paths"): system.add_section("Paths")
    system.set("Paths", "Data", str(out / "snapi"))
    with (out / "system.ini").open("w") as handle: system.write(handle)


def configure(sn, settings, profile, out):
    from snAPI.Constants import MeasMode
    if not sn.getDevice(settings["device_serial"]) or not sn.initDevice(MeasMode[profile["mode"]]):
        raise RuntimeError("Device initialization failed")
    if not sn.loadIniConfig(str(out / "device.ini")): raise RuntimeError("Device configuration rejected")
    if profile["mode"] == "T2":
        sn.histogram.setRefChannel(0)  # Dedicated SYNC
        sn.histogram.setBinWidth(profile["bin_width_ps"])
        if not sn.histogram.setNumBins(profile["num_bins"]): raise RuntimeError("Histogram configuration rejected")
    elif not sn.device.setBinning(profile["binning_code"]): raise RuntimeError("T3 binning rejected")
    if profile["mode"] == "T3" and "num_bins" in profile:
        length_code = profile["num_bins"].bit_length() - 11
        if not sn.device.setHistoLength(length_code): raise RuntimeError("T3 histogram length rejected")
    if profile["save_ptu"] and not sn.setPTUFilePath(str(out / "measurement.ptu")):
        raise RuntimeError("PTU path rejected")


def check_rates(settings, rates):
    """Require SYNC for range capture, using the existing coordinator call signature."""
    if rates[0] == 0:
        raise RuntimeError("No SYNC signal. Range capture requires laser timing; no measurement was started. Background counting needs a SYNC-independent mode.")


def check_histogram(profile, data, bins):
    width = profile.get("expected_bin_width_ps", profile.get("bin_width_ps"))
    if len(bins) < 2 or abs(float(bins[1] - bins[0]) - width) > 1e-6:
        raise RuntimeError(f"Histogram bin width differs from requested {width} ps")
    if profile["export_bins"] > len(bins): raise RuntimeError("export_bins exceeds returned histogram length")
    if "num_bins" in profile and len(bins) != profile["num_bins"]:
        raise RuntimeError("Returned histogram length differs from configuration")

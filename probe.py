import argparse
import os
import ctypes as ct
import platform
import configparser
import time
from capture_config import configure, load_settings, snapshot_settings
from run_paths import create_run
from pathlib import Path

base = Path(__file__).resolve().parent
parser = argparse.ArgumentParser(description='Check device availability or read input count rates without acquiring.')
parser.add_argument('--settings', type=Path, default=base / 'lidar-settings.json')
parser.add_argument('--rates', action='store_true', help='Apply the measurement input settings and sample count rates')
args = parser.parse_args()
runtime = Path(os.environ['LIDAR_RUNTIME_DIR'])
print("Emulated Python:", platform.machine(), platform.python_version(), flush=True)
lib = ct.CDLL(str(runtime / "package/snapi-1.1.2/snAPI/libmhlib.so"))
lib.MH_GetLibraryVersion.argtypes = [ct.c_char_p]
version = ct.create_string_buffer(32)
print("MH_GetLibraryVersion:", lib.MH_GetLibraryVersion(version), version.value.decode(), flush=True)
from snAPI.Main import snAPI
print("snAPI imported", flush=True)
out = Path(os.environ['LIDAR_RUN_DIR']) if os.environ.get('LIDAR_RUN_DIR') else create_run(base / 'output', 'probe')
if args.rates:
    settings, profile = load_settings('measurement', ['--settings', str(args.settings)])
    snapshot_settings(settings, out)
else:
    config = configparser.ConfigParser()
    config.optionxform = str
    config.read(base / 'system.ini')
    config['Paths']['Data'] = str(out / 'snapi')
    with (out / 'system.ini').open('w') as handle: config.write(handle)
sn = snAPI(str(out / 'system.ini'))
try:
    if args.rates:
        configure(sn, settings, profile, out)
        time.sleep(.3)
        for sample in range(5):
            if sample:
                time.sleep(.25)
            sync, *detectors = sn.getCountRates().tolist()
            channels = ' · '.join(f'CH{i} {rate:,} cps' for i, rate in enumerate(detectors, start=1))
            print(f'SYNC {sync:,} Hz · {channels}', flush=True)
    else:
        ok = sn.getDeviceIDs()
        print("Enumeration:", ok, "IDs:", sn.deviceIDs, flush=True)
finally:
    sn.closeDevice()
print('Probe complete. No acquisition started.', flush=True)

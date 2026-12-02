# lidarmeasure

Record MultiHarp returns on Dusty and see photon counts versus range in your browser. Run acquisition commands from the `lidarmeasure` checkout on your computer or on Dusty. [ARM64 setup](docs/arm64-setup.md)

## Stationary measurements

**Record for the configured duration.** Edit `profiles.measurement.duration_ms` in `lidar-settings.json` on Dusty. For 30 seconds, set it to `30000`.

```bash
./run-python lidarmeasure.py
```

**Add `--duration-ms` to override the duration for one run.** This records for 30 seconds.

```bash
./run-python lidarmeasure.py --duration-ms 30000
```

**Add `--preview` to watch returns during the timed recording.**

```bash
./run-python lidarmeasure.py --preview
```

**Add `--until-stopped` to keep recording while you aim.**

```bash
./run-python lidarmeasure.py --until-stopped --preview
```

Press **Ctrl+C** once in the acquisition terminal to stop and save. Run folders and plots are saved under `output/` on Dusty.

**Add `--settings` to count background photons with the laser and SYNC off.**

```bash
./run-python lidarmeasure.py --settings background-settings.json
```

## Open the live preview

Open the URL printed by the launcher. If you started the recording inside an SSH session on Dusty, run this command in a second terminal on your computer and leave it open.

```bash
ssh -N -L 8766:127.0.0.1:8766 dusty@ubuntu.local
```

[Open the live preview](http://127.0.0.1:8766/)

The preview closes after the recording is saved and plotted.

## Mount sweeps

Verify the saved mount zero before a sweep. Each CSV row gives azimuth and elevation in degrees and a duration in seconds. [Mount zero instructions](https://github.com/maximilianadang/astromount/blob/main/README.md#command-line-pointing)

**Check the configured sweep with `--dry-run`.**

```bash
./run-python lidarmove.py --dry-run
```

**Run the configured sweep and record until the final waypoint settles. This moves the mount.**

```bash
./run-python lidarmove.py
```

**Add `--path` to select a waypoint CSV.**

```bash
./run-python lidarmove.py --path motion.csv
```

For wind-aligned scans, see the [lidar-feedback README](https://github.com/maximilianadang/lidar-feedback#live-near-to-far-scan).

## Replot a recording

Run these commands from the `lidarmeasure` checkout on the machine holding the recordings.
Use your saved run folder in the examples that select a capture. Replots use that run’s calibration. A raw replot replaces `waterfall.png` in that run folder.

**Replot the newest saved capture with detector data.**

```bash
/usr/bin/python3 -I plot_waterfall.py
```

**Pass a run folder to select a saved capture.** This example uses the 00:33 UTC recording.

```bash
/usr/bin/python3 -I plot_waterfall.py output/20261202T003336398710Z-measurement
```

**Add `--range-m` to set the displayed range in meters.**

```bash
/usr/bin/python3 -I plot_waterfall.py --range-m 0 10
```

**Add `--color-max` to cap the color scale.**

```bash
/usr/bin/python3 -I plot_waterfall.py --color-max 10
```

**Add `--start-seconds` and `--end-seconds` to select the highlighted histogram interval.**

```bash
/usr/bin/python3 -I plot_waterfall.py --start-seconds 2 --end-seconds 3
```

**Match a previous view.** Reuse the range, color cap, and histogram interval from `waterfall-summary.json`. Omit `--color-max` for automatic colors.

```bash
/usr/bin/python3 -I plot_waterfall.py output/20261202T003336398710Z-measurement --range-m 0 100 --color-max 10 --start-seconds 0 --end-seconds 1
```

**Add `--subtract-background` to estimate and subtract ambient counts beyond the strongest supported return.**

```bash
/usr/bin/python3 -I plot_waterfall.py --subtract-background
```

**Use `--target-range-m` when you know the target distance.**

```bash
/usr/bin/python3 -I plot_waterfall.py output/20261202T001732781288Z-measurement --target-range-m 9.75
```

**Use `--background-range-m` when you know a clear band.**

```bash
/usr/bin/python3 -I plot_waterfall.py output/20261202T001732781288Z-measurement --background-range-m 11 14
```

Background-subtracted files use the `-background-subtracted` suffix.

**Replot a capture with saved mount coordinates.** This writes `motion.png`.

```bash
/usr/bin/python3 -I plot_motion.py output/20261202T003336398710Z-measurement
```

## Check the input rates

**Read five SYNC and detector rate samples without starting a capture.**

```bash
./run-python probe.py --rates
```

[Acquisition reference](docs/acquisition-reference.md)

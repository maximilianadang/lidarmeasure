import argparse
import json
from pathlib import Path

import numpy as np
import matplotlib.pyplot as plt
from matplotlib.ticker import MultipleLocator
import matplotlib.gridspec as gridspec
from scipy.signal import savgol_filter

parser = argparse.ArgumentParser(description='Plot a saved LiDAR capture with background subtraction and smoothing.')
parser.add_argument('run_directory', type=Path)
parser.add_argument('--background-range', type=float, nargs=2, default=(30, 300),
                    metavar=('START_M', 'END_M'), help='Background limits in meters (default: 30 300)')
parser.add_argument('--show', action='store_true', help='Open the figure after saving it')
args = parser.parse_args()
run = args.run_directory

with np.load(run / 'waterfall.npz') as data:
    time_edges = data['time_edges_s']
    range_edges = data['range_edges_m']
    C = data['counts'].astype(float)
t = (time_edges[:-1] + time_edges[1:]) / 2
X = (range_edges[:-1] + range_edges[1:]) / 2

bg_start, bg_end = args.background_range
background = (X >= bg_start) & (X <= bg_end)
if not background.any():
    parser.error(f'Choose --background-range within the saved range of {range_edges[0]:g}–{range_edges[-1]:g} m')

with (run / 'mount-coordinates.jsonl').open() as coordinates:
    mount = [json.loads(line) for line in coordinates]
if len(mount) < 2:
    parser.error('Mount plots need at least two samples in mount-coordinates.jsonl')
clock_path = run / 'clock.json'
if clock_path.exists():
    clock = json.loads(clock_path.read_text())
    origin = clock['measurement_start_unix_seconds']
    t_mount = np.array([((row['started_unix_s'] - origin) + (row['finished_unix_s'] - origin)) / 2 for row in mount])
    t_mount -= clock['measurement_start_subsecond_ps'] / 1e12
else:
    t_mount = np.array([row['started_unix_s'] - mount[0]['started_unix_s'] for row in mount])
azi, elev = [np.interp(t, t_mount, [row[key] for row in mount], left=np.nan, right=np.nan)
             for key in ('azimuth_deg', 'elevation_deg')]

sg_window = 9  #Savitzky-Golay window (odd, bins) 
sg_order = 3   # Savitzky-Golay window poly order

def subtract_background(counts):
    """Estimate the background from the selected range bins."""
    bg = counts[background].mean()
    return counts - bg


def denoise_poisson(counts):
    """
    Anscombe transform stabilises Poisson variance (Anscombe 1948), then a
    Savitzky-Golay filter (Savitzky & Golay 1964), then inverse transform.
    """
    y = 2.0 * np.sqrt(np.clip(counts, 0.0, None) + 3.0 / 8.0)
    y_s = savgol_filter(y, sg_window, sg_order)
    return (y_s / 2.0) ** 2 - 3.0 / 8.0                # simple (biased) inverse

for ti in range(len(t)):
    C[ti,:]=subtract_background(C[ti,:])
    C[ti,:]=denoise_poisson(C[ti,:])        #De-noising
    #C[ti,:]=C[ti,:]*X**2                    #Range correction 

print('Run is %g s long'%(time_edges[-1]))
t_start=0
t_end=10
vmin=0
vmax=20
its= np.argmin(np.abs(time_edges-t_start))
ite= np.argmin(np.abs(time_edges-t_end))
if its==ite:ite+=1

t_slice=np.mean(C[its:ite,:],axis=0)
plt.close('all')
plt.figure(figsize=(14,10))

gs = gridspec.GridSpec(3,3,width_ratios=[2,1,1], height_ratios=[3 ,1,1])

ax=plt.subplot(gs[0:2,0])
plt.pcolormesh(time_edges, range_edges, C.T, cmap='inferno', vmin=vmin, vmax=vmax, shading='flat')
plt.colorbar(orientation='horizontal')
plt.axvline(time_edges[its], color='white', linestyle=':', lw=1)
plt.axvline(time_edges[ite], color='white', linestyle=':', lw=1)

plt.ylabel('X [m]')
ax.xaxis.set_major_locator(MultipleLocator(2))
ax.xaxis.set_minor_locator(MultipleLocator(0.25))
#plt.xlim([0,14])
plt.ylim([0, min(30, range_edges[-1])])

ax=plt.subplot(gs[2,0])

color = 'tab:red'
ax.set_xlabel('Time (s)')
ax.set_ylabel(r'Elevation $\phi$', color=color)
ax.plot(t, elev, color=color)
ax.tick_params(axis='y', labelcolor=color)

ax2 = ax.twinx()  # instantiate a second Axes that shares the same x-axis

color = 'tab:blue'
ax2.set_ylabel(r'Azimuth $\theta$', color=color)  # we already handled the x-label with ax1
ax2.plot(t, azi, color=color)
ax2.tick_params(axis='y', labelcolor=color)
ax.xaxis.set_major_locator(MultipleLocator(2))
ax.xaxis.set_minor_locator(MultipleLocator(0.25))
plt.xlabel('Time [s]')

ax=plt.subplot(gs[0,1:])
plt.step(X,t_slice)
plt.xlabel('X [m]')
plt.ylabel('Counts')
plt.xlim([0, min(50, range_edges[-1])])

#Elevation
plt.grid(False)
ax=plt.subplot(gs[1:,1],projection='polar')
valid = np.isfinite(elev[its:ite])
theta, radius = np.meshgrid(np.deg2rad(elev[its:ite][valid]), X, indexing='ij')
plt.scatter(theta, radius, c=C[its:ite][valid].ravel(), s=5, cmap='inferno', vmin=vmin, vmax=vmax)
plt.colorbar()
ax.set_thetamin(-30)
ax.set_thetamax(10)
ax.set_rmax(5)
plt.xlabel('X [m]')

#Azimuth
plt.grid(False)
ax=plt.subplot(gs[1:,2],projection='polar')
valid = np.isfinite(azi[its:ite])
theta, radius = np.meshgrid(np.deg2rad(azi[its:ite][valid]), X, indexing='ij')
plt.scatter(theta, radius, c=C[its:ite][valid].ravel(), s=5, cmap='inferno', vmin=vmin, vmax=vmax)
plt.colorbar()
ax.set_thetamin(-30)
ax.set_thetamax(30)
ax.set_rmax(min(50, range_edges[-1]))
ax.set_theta_zero_location("N")
ax.set_theta_direction(-1)

plt.tight_layout()
plot_path = run / 'lidar-analysis.png'
plt.savefig(plot_path, dpi=160)
print('PLOT', plot_path)
if args.show:
    plt.show()

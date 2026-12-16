# Ski Map Sync

An AI agent skill for editing ski footage with a synchronized terrain map, speed, slope and elevation. One prompt starts the workflow. The agent reviews frames and chooses cuts while Python and FFmpeg handle timing, drawing and export.

> $ski-map-sync 用今天的 GoPro 原片和 Slopes GPX 剪一分钟滑雪精华。保留现场声，叠加地图、速度、坡度和海拔，检查停止时速度归零，在 Final Cut Pro 打开。另外从成片里选一段 30 秒的朋友圈视频。

## Install for Codex

Use a fresh destination. You need an agent with local shell and image viewing, Python 3.11+ and either uv or pip. Opening an edit in Final Cut requires macOS, Final Cut Pro and a Computer Use session.

```sh
git clone https://github.com/kguniverse/ski-map-sync.git
cd ski-map-sync
dest="${CODEX_HOME:-$HOME/.codex}/skills"
mkdir -p "$dest"
test ! -e "$dest/ski-map-sync" && cp -R skills/ski-map-sync "$dest/"
```

Start a new agent session. Attach the GPX and point to your camera folder, then invoke the skill above or say **$ski-map-sync make a 60-second ski reel from this folder**. Export Slopes via Logbook → activity → … → Export As → GPX File → Raw GPS Data. The [skill](skills/ski-map-sync/SKILL.md) includes the full runbook and private plan format.

## What happens after the prompt

| Stage | Agent and tools |
| --- | --- |
| Prepare | Locate original footage, read video timecode and GPX time zones, create a private plan. |
| Sync | Rank offsets by acceleration versus downhill speed. Compare gyro rotation to heading changes in thirds of each recording. Review visible anchors. |
| Select | Inspect candidate contact sheets and extra frames. Sequence scenery, turns, follow shots and a natural finish. |
| Map | Rotate each map to the shot’s travel direction. Show shaded relief, 10 m contours, a north arrow, 50 m scale, optional pistes and lifts. Estimate local slope steepness even while traversing. |
| Verify | Check movement and stops in the export. Correct sparse terminal GPS samples using visible braking. Re-render and verify the editor when available. |

The outputs are **highlights.mp4** (UHD stereo), **map.mov** (ProRes 4444 with alpha) and **edit.fcpxml** (separate connected map clips). Keep the local originals and overlay available at their referenced paths. Rendered audio has brief fades and a wind filter. The timeline keeps original audio.

## Terrain and slope

The agent prefers USGS 3DEP where covered in the US. In a private plan, set `"dem": "usgs"` to download 1 m GeoTIFFs using `fetch`. Use a small resort box with at least 400 m around each shot centre. Downloads can be several hundred MB per tile. Fetch limits each request to 12 products. For a local cache, supply `geotiffs` as an array of absolute paths to USGS 1 m tiles. When running offline skip fetch and optionally place `mountain.osm` in the plan's terrain folder. Missing coverage stops rendering. Switch to `"dem": "terrarium"` and fetch again for the lower-resolution global option, which remains the default for existing plans.

Each shot has a fixed heading based on net horizontal travel. The north arrow rotates with the map. Shots with under 3 m net displacement use north up. The slope readout estimates the steepest local angle of a fitted surface within 12 m of the GPS position. It can exceed the descent angle along a traverse. A dash appears at speeds up to 1.2 m/s or when the plane residual exceeds 1.35 m. These display heuristics cannot account for snowpack, grooming or GPS drift.

## 30-second Moments export

Ask the agent to choose a continuous section or set `moments_start` in the plan to a number of seconds on the edited timeline. With an existing 29.97 fps master and the environment below, run

```sh
.venv/bin/python skills/ski-map-sync/scripts/ski.py moments highlights.mp4 runs/social --start 12
```

The exporter takes 900 frames (30.03 s), plays them at 30 fps, adjusts audio tempo and fades out. It writes `moments-30s.mp4` in 1080p landscape with H.264 video and AAC sound. It refuses to overwrite a previous short or silently deliver a truncated clip. Nothing is posted automatically.

## Try without personal files

After dependencies are installed, these tests use generated color bars, a fictional slope and synthetic GPS. They work offline.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r skills/ski-map-sync/requirements.txt
.venv/bin/python -m unittest discover -s tests
.venv/bin/python tests/demo.py runs/demo
```

Open `runs/demo/result/highlights.mp4`. Pick a fresh run directory for another test. The synthetic test exercises rendering and export. It has no camera sensors.

## Limits and privacy

- The editor targets 3840×2160 at 30000/1001 fps with stereo audio. Automatic sensor matching targets the tested GoPro HERO12 MP4 layout (GPMF, co64, roughly one sample chunk per second). For other layouts, use a verified manual offset. A recognizable shared moment may be needed. GPS interpolation and terrain slope are estimates.
- Agent image review follows your agent provider’s data settings. The scripts process media locally. Only the optional fetch command requests map tiles and a bounding box from USGS, AWS and optionally OpenStreetMap. Use cached terrain for offline work. Review any footage before sharing. The HUD may reveal your location and activity time.
- Keep plans, paths, GPX, caches and exports outside the repo. Final Cut can create large render caches. Cleanup is a separate, explicit operation.

## Credits

[USGS 3DEP](https://www.usgs.gov/3d-elevation-program) via [The National Map](https://apps.nationalmap.gov/downloader/). [Mapzen terrain tiles on AWS](https://registry.opendata.aws/terrain-tiles/) with [source attribution](https://github.com/tilezen/joerd/blob/master/docs/attribution.md). Trail data © [OpenStreetMap contributors](https://www.openstreetmap.org/copyright), ODbL. Retain relevant credits when publishing. The [MIT license](LICENSE) covers this repository's code and instructions. External datasets, dependencies and footage retain their respective licenses.

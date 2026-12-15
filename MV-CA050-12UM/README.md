# Hikrobot MV-CA050-12UM

| | |
|---|---|
| Vendor / model | Hikrobot MV-CA050-12UM |
| USB ID | `2bdf:0001` |
| Interface | USB3 Vision (needs a USB 3 port; check for `SuperSpeed` in `--list-features`) |
| Sensor | 5 MP monochrome, 2448 × 2048 |
| Pixel formats | Mono8, Mono10, Mono12 (packed variants not supported by `main.py`) |

The MindVision SDK does **not** support this camera. `main.py` uses
[Aravis](https://github.com/AravisProject/aravis), an open-source GenICam / USB3 Vision
library available from Ubuntu's package repositories (no vendor SDK required).

| File | Purpose |
|---|---|
| `main.py` | Opens the camera, applies `config.yaml`, saves frames, records video or shows a live preview |
| `config.yaml` | Camera settings and capture options, with comments |
| `99-hikrobot.rules` | udev rule so the camera can be used without `sudo` |

## Setup

Tested on Ubuntu 24.04 (Aravis 0.8.30, Python 3.12).

### 1. Install the packages

```bash
sudo apt update
sudo apt install gir1.2-aravis-0.8 aravis-tools python3-gi python3-numpy python3-opencv python3-yaml
```

| Package | Provides |
|---|---|
| `gir1.2-aravis-0.8` | Aravis library + Python bindings (`from gi.repository import Aravis`) |
| `aravis-tools` | `arv-viewer-0.8` GUI (live view and all camera settings) |
| `python3-gi` | PyGObject, used to load the Aravis bindings |
| `python3-numpy`, `python3-opencv`, `python3-yaml` | image arrays, saving/preview, config file |

> **Using a virtualenv?** The Aravis bindings come from apt, so create the venv with
> `python3 -m venv --system-site-packages .venv` to see them.

### 2. Allow access without root

By default only root can open the USB device. Install the udev rule (run from this folder):

```bash
sudo cp 99-hikrobot.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Then **unplug and replug the camera**.

### 3. Check it works

```bash
python3 main.py --list-features | head    # should print "Hikrobot MV-CA050-12UM SN=..."
python3 main.py                           # saves one frame to ../captures/
arv-viewer-0.8                            # optional GUI
```

### Troubleshooting

| Symptom | Fix |
|---|---|
| `No camera found` | Check `lsusb` shows `2bdf:0001`. If it does, the udev rule isn't applied: redo step 2 and replug. |
| `No MV-CA050-12UM found among the cameras above` | Another camera is attached but not this one. Each folder's `main.py` opens only its own model (use `--device` to override). |
| `Namespace Aravis not available` | `gir1.2-aravis-0.8` not installed, or venv created without `--system-site-packages`. |
| `Timed out waiting for a frame` | `TriggerMode` is `"On"` and no trigger arrived, or exposure is very long. |
| Dropped/incomplete frames | Use a USB 3 port and cable; reduce `AcquisitionFrameRate` or the region size. |
| Camera busy / can't open | Another program (e.g. `arv-viewer-0.8`) has it open. Close it. |

## Usage

```bash
python3 main.py                          # apply config.yaml, save capture.num frames
python3 main.py --preview                # live view; 's' = save frame, 'q' = quit
python3 main.py -n 10 --exposure 500     # 10 frames at 500 µs (overrides config)
python3 main.py --gain 6                 # 6 dB gain, GainAuto off
python3 main.py --pixel-format Mono12    # 16-bit PNG output
python3 main.py --config other.yaml      # use a different config file
python3 main.py --out /data/run1         # save somewhere else
python3 main.py --list-features          # every camera setting, current value and options
```

Saved files are named `<model>_<date>_<time>_<ms>.png`. Mono8 → 8-bit PNG;
Mono10/Mono12 → 16-bit PNG holding the raw 0–1023 / 0–4095 values (they look dark in normal
image viewers; scale them before viewing).

### Recording video

```bash
python3 main.py --video                          # record capture.video_duration seconds (default 10)
python3 main.py --video --duration 30            # 30 s
python3 main.py --video --duration 0             # until Ctrl+C
python3 main.py --video --preview                # live window while recording; 'q' stops
python3 main.py --video --codec XVID             # different codec (see table below)
python3 main.py --video --video-fps 10           # file plays at 10 fps (slow motion if camera runs faster)
```

Or set it in `config.yaml` so a plain `python3 main.py` records:

```yaml
capture:
  video: true
  video_duration: 10    # 0 = until 'q' / Ctrl+C
  video_codec: mp4v
  video_fps: null       # null = camera's actual frame rate
```

The video is saved to the output folder as `<model>_<date>_<time>_<ms>.<ext>`. Ctrl+C
always finishes the file properly. At the end the script prints how many frames were
recorded, the captured frame rate, and a warning if any frames were lost.

| `video_codec` | File | Notes |
|---|---|---|
| `mp4v` (default) | `.mp4` | MPEG-4, plays almost everywhere |
| `avc1` | `.mp4` | H.264, smallest files, slowest encoder |
| `XVID` | `.avi` | Fastest encoder: use if frames are dropped |
| `MJPG` | `.avi` | Every frame a JPEG; large files, easy to step through |
| `FFV1` | `.mkv` | Lossless (exact pixel values); very large files |

Notes:
- Videos are **8-bit grayscale**. With `PixelFormat: Mono10`/`Mono12` the frames are scaled
  down to 8 bits for the video; save PNGs instead if you need the full bit depth.
- Encoding runs in a background thread so it doesn't hold up the camera. Tested on this
  machine: full-resolution recording keeps up at the camera's maximum ~47 fps with `mp4v`
  and `XVID` with no lost frames.
- To change the recording frame rate, set `AcquisitionFrameRate` in the `camera:` section;
  `video_fps` only changes the playback speed written into the file.

## Configuring the camera

All settings live in [`config.yaml`](config.yaml), which has two sections:

```yaml
capture:              # what the script does
  num: 1              # frames to save
  out: ../captures    # output folder, relative to the YAML file
  preview: false      # true = live window
  video: false        # true = record video (see "Recording video")
  video_duration: 10
  video_codec: mp4v
  video_fps: null

camera:               # written to the camera, top to bottom
  PixelFormat: Mono8
  ExposureAuto: "Off"
  ExposureTime: 5000.0
  ...
```

### How the `camera:` section works

- Each key is a **GenICam feature name** on the camera, spelled exactly as the camera
  spells it (case-sensitive: `ExposureTime`, not `exposuretime`). The value is written as is.
- Features are written **in file order**, so order matters:
  - Turn `ExposureAuto` / `GainAuto` `"Off"` **before** setting `ExposureTime` / `Gain`.
  - Set binning/decimation **before** `Width`/`Height` (they change the maximum size).
  - The script zeroes `OffsetX/OffsetY` before writing the region, so you can list
    `Width`, `Height`, `OffsetX`, `OffsetY` in that order.
- **Quote `"Off"` and `"On"`.** Unquoted, YAML reads them as `false`/`true`.
- Any feature not in the file is **left as it is on the camera**. The camera keeps settings
  between runs until it is power-cycled, so if you remove a line you get whatever the last
  run set, not the factory default. Keep the important settings in the file.
- If a name is wrong or a value is out of range, the script stops and prints which line failed.
- Each value is printed after it is written, followed by a summary (region, format, exposure,
  gain, actual frame rate).

### Finding settings and allowed values

```bash
python3 main.py --list-features
```

prints every feature grouped by category, its current value, access mode (`rw` = settable,
`ro` = read-only) and, for choice settings, the allowed options. For example:

```
BinningHorizontal = BinningHorizontal1 [rw]  options: BinningHorizontal1, BinningHorizontal2, BinningHorizontal4
ExposureAuto = Off [rw]  options: Off, Once, Continuous
```

Anything marked `rw` can be added to `config.yaml`.

### Common settings

| Goal | Settings |
|---|---|
| Brighter image | Increase `ExposureTime` (µs) first, then `Gain` (dB, adds noise) |
| Freeze fast motion | Short `ExposureTime` (e.g. 100–500 µs) + more light or `Gain` |
| Automatic exposure | `ExposureAuto: Continuous` (limits: `AutoExposureTimeLowerLimit/UpperLimit`) |
| Higher frame rate | Lower `ExposureTime`, smaller `Width`/`Height`, or binning; set `AcquisitionFrameRateEnable: false` to remove the cap |
| Fixed frame rate | `AcquisitionFrameRateEnable: true`, `AcquisitionFrameRate: 20` |
| Crop | `Width` (multiple of 8), `Height` (multiple of 4), `OffsetX` (multiple of 8), `OffsetY` (multiple of 4) |
| Smaller image, less noise | `BinningHorizontal: BinningHorizontal2`, `BinningVertical: BinningVertical2` |
| Mirror / flip | `ReverseX: true`, `ReverseY: true` |
| More bit depth | `PixelFormat: Mono12` |
| External hardware trigger | `TriggerMode: "On"`, `TriggerSource: Line0`, `TriggerActivation: RisingEdge` |
| Check the pipeline without a scene | `TestPattern: MonoBar` (set back to `"Off"` afterwards) |

Frame rate is limited by exposure: at most about `1e6 / ExposureTime` fps
(5000 µs → ~200 fps cap from exposure; USB bandwidth limits full-resolution Mono8 to ~47 fps).

### Multiple configs

Keep one YAML per setup and pick one at run time:

```bash
cp config.yaml fast_crop.yaml    # edit Width/Height/ExposureTime...
python3 main.py --config fast_crop.yaml --preview
```

## Using it from Python

```python
from main import open_camera, apply_features, load_config, Grabber

cam = open_camera()
cfg, _ = load_config("config.yaml")
apply_features(cam, cfg["camera"])

with Grabber(cam) as g:
    img = g.read()        # numpy array, (2048, 2448) uint8 for Mono8; None on timeout
```

# MindVision MV-SUA133GC

| | |
|---|---|
| Vendor / model | MindVision MV-SUA133GC (reports itself as `SUA133GC`) |
| USB ID | `f622:0001` |
| Interface | USB3 Vision (5 Gbps) |
| Sensor | 1.3 MP **color**, 1280 × 1024, raw Bayer (BG) output |
| Pixel formats | BayerBG8, BayerBG12 (arrives as 16-bit); packed formats not supported by `main.py` |
| Frame rate (measured) | up to ~200 fps at full resolution; ~500 fps at 640 × 480 |

`main.py` uses [Aravis](https://github.com/AravisProject/aravis), an open-source GenICam /
USB3 Vision library, the same as [`../MV-CA050-12UM`](../MV-CA050-12UM). MindVision's own
SDK is not needed.

The camera sends **raw Bayer** images (each pixel sees one color). MindVision's SDK
normally converts these to color on the PC; here `main.py` does it instead
(debayering + white balance, see [Color](#color)).

| File | Purpose |
|---|---|
| `main.py` | Opens the camera, applies `config.yaml`, saves frames, records video or shows a live preview |
| `config.yaml` | Camera settings and capture options, with comments |
| `99-mindvision.rules` | udev rule so the camera can be used without `sudo` |

## Setup

Tested on Ubuntu 24.04 (Aravis 0.8.30, Python 3.12). Skip step 1 if you already set up
`MV-CA050-12UM`: it's the same packages.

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
| `python3-numpy`, `python3-opencv`, `python3-yaml` | image arrays, color conversion/saving/preview, config file |

> **Using a virtualenv?** The Aravis bindings come from apt, so create the venv with
> `python3 -m venv --system-site-packages .venv` to see them.

### 2. Allow access without root

By default only root can open the USB device. Install the udev rule (run from this folder):

```bash
sudo cp 99-mindvision.rules /etc/udev/rules.d/
sudo udevadm control --reload-rules
sudo udevadm trigger
```

Then **unplug and replug the camera**. (If MindVision's SDK installer was run on this
machine, its `88-mvusb.rules` already does this and the step can be skipped.)

### 3. Check it works

```bash
python3 main.py --list-features | head    # should print "MindVision SUA133GC SN=..."
python3 main.py                           # saves one color frame to ../captures/
arv-viewer-0.8                            # optional GUI
```

### Troubleshooting

| Symptom | Fix |
|---|---|
| `No camera found` | Check `lsusb` shows `f622:0001`. If it does, the udev rule isn't applied: redo step 2 and replug. |
| `No SUA133GC found among the cameras above` | Another camera is attached but not this one. Each folder's `main.py` opens only its own model (use `--device` to override). |
| `Namespace Aravis not available` | `gir1.2-aravis-0.8` not installed, or venv created without `--system-site-packages`. |
| Image is black | No light reaching the sensor: remove the lens cap, open the aperture, or raise `ExposureTime`/`Gain`. |
| Image is green or has a color cast | Use `white_balance: auto`, or tune the `[r, g, b]` gains (see [Color](#color)). |
| Wrong colors (red/blue swapped, checkerboard) | `OffsetY` is odd: use an even value. |
| `Timed out waiting for a frame` | `TriggerMode` is `"On"` and no trigger arrived, or exposure is very long. |
| `Frame error: missing-packets` | Use a USB 3 port and cable. Seen once, right after plugging the camera in; it cleared up by itself. If it persists, unplug and replug. |
| Camera busy / can't open | Another program (e.g. `arv-viewer-0.8`, MindVision's demo) has it open. Close it. |

## Usage

```bash
python3 main.py                          # apply config.yaml, save capture.num frames
python3 main.py --preview                # live view; 's' = save frame, 'q' = quit
python3 main.py -n 10 --exposure 500     # 10 frames at 500 µs (overrides config)
python3 main.py --gain 4                 # analog gain 2..6
python3 main.py --pixel-format BayerBG12 # 16-bit PNG output
python3 main.py --raw                    # save the raw Bayer image (no color conversion)
python3 main.py --config other.yaml      # use a different config file
python3 main.py --out /data/run1         # save somewhere else
python3 main.py --list-features          # every camera setting, current value and options
```

Saved files are named `MV-SUA133GC_<date>_<time>_<ms>.png`:

| Settings | PNG |
|---|---|
| `BayerBG8` (default) | 8-bit color |
| `BayerBG12` | 16-bit color (values 0–65535) |
| `--raw` / `debayer: false` | single-channel raw Bayer mosaic (8- or 16-bit) |

### Recording video

```bash
python3 main.py --video                          # record capture.video_duration seconds (default 10)
python3 main.py --video --duration 30            # 30 s
python3 main.py --video --duration 0             # until Ctrl+C
python3 main.py --video --preview                # live window while recording; 'q' stops
python3 main.py --video --max-fps 60             # keep up to 60 frames per second
python3 main.py --video --codec XVID             # different codec (see table below)
python3 main.py --video --video-fps 10           # file plays at 10 fps (slow motion)
```

Or set it in `config.yaml` so a plain `python3 main.py` records:

```yaml
capture:
  video: true
  video_duration: 10    # 0 = until 'q' / Ctrl+C
  video_codec: mp4v
  video_max_fps: 30     # keep at most 30 frames/s; 0 = every frame
  video_fps: null       # null = the recorded rate (plays in real time)
```

**Why `video_max_fps`?** The camera runs at up to ~200 fps, but this machine can only
encode about 130 fps of 1280 × 1024 color video. Without a limit most frames would be
dropped unevenly. With `video_max_fps: 30` the script keeps evenly spaced frames, so the
video plays at real speed. The camera keeps running at full speed; only the
video is thinned out.

At the end the script prints the camera's frame rate, how many frames were recorded,
and a warning if any were lost. Ctrl+C always finishes the file properly.

| `video_codec` | File | Notes |
|---|---|---|
| `mp4v` (default) | `.mp4` | MPEG-4, plays almost everywhere |
| `avc1` | `.mp4` | H.264, smallest files, slowest encoder |
| `XVID` | `.avi` | Fastest encoder: use if frames are dropped |
| `MJPG` | `.avi` | Every frame a JPEG; large files, easy to step through |
| `FFV1` | `.mkv` | Lossless (exact pixel values); very large files |

Tested on this machine: 30 fps (`mp4v`) and 60 fps (`XVID`) at full resolution with no lost
frames. Videos are 8-bit color; `BayerBG12` is scaled down to 8 bits for video.

## Color

Each sensor pixel sits under a red, green or blue filter in a repeating 2 × 2 pattern
(Bayer **BG**: blue, green / green, red). `main.py` turns this into a color image
(debayering) and then corrects the color balance:

```yaml
capture:
  debayer: true          # false = save the raw mosaic
  white_balance: auto    # auto | null | [r, g, b]
```

| `white_balance` | Effect |
|---|---|
| `auto` (default) | Gains are measured on the first frame (gray-world: makes the average color neutral), printed, and kept fixed for the rest of the run |
| `[r, g, b]` | Fixed gains, e.g. `[1.6, 1.0, 1.5]`. Use this for consistent colors between runs |
| `null` | No correction: images look green (the sensor has twice as many green pixels and they're more sensitive) |

Recommended: point the camera at a white or gray card, run `python3 main.py` with `auto`,
then copy the printed `Auto white balance gains (r, g, b): [...]` into `config.yaml`.

`ReverseX`/`ReverseY` change the Bayer order (the camera reports BG → GB/GR/RG). `main.py`
works the order out from those settings, so colors stay correct when flipping. Keep
`OffsetY` even, as an odd row offset would shift the pattern.

**In-camera alternative.** The camera can also balance colors itself with `RGain`,
`GGain`, `BGain` (percent, 100 = neutral, 0–400), and has in-camera `Saturation`, `Gamma` and
`Contrast` (tested: each changes the data the camera sends). These are applied before the
frame leaves the camera, so they also affect `--raw` images. To balance colors in the camera,
set the gains in the `camera:` section and `white_balance: null` so colors aren't corrected
twice.

Colors were checked against MindVision's own SDK: with white balance off in both, the color
balance matched to within 0.2 (out of 255) per channel, including with every
`ReverseX`/`ReverseY` combination.

## Configuring the camera

All settings live in [`config.yaml`](config.yaml), which has two sections:

```yaml
capture:              # what the script does (saving, color, video)
  num: 1
  out: ../captures
  ...

camera:               # written to the camera, top to bottom
  PixelFormat: BayerBG8
  ExposureAuto: "Off"
  ExposureTime: 5000.0
  ...
```

### How the `camera:` section works

- Each key is a **GenICam feature name** on the camera, spelled exactly as the camera
  spells it (case-sensitive). The value is written as is.
- Features are written **in file order**: turn `ExposureAuto` `"Off"` **before** setting
  `ExposureTime`. The script zeroes `OffsetX/OffsetY` before writing the region, so
  `Width`, `Height`, `OffsetX`, `OffsetY` can be listed in that order.
- **Quote `"Off"` and `"On"`.** Unquoted, YAML reads them as `false`/`true`.
- Any feature not in the file is **left as it is on the camera**. The camera keeps settings
  between runs until it is unplugged, so keep the important settings in the file.
- If a name is wrong or a value is out of range, the script stops and prints which line failed.
- Each value is printed after it is written, followed by a summary (region, Bayer order and
  bit depth, exposure, gain, speed).

This camera has fewer settings than standard GenICam cameras: no numeric frame rate, no
black level, no test pattern, and no device name fields. `--list-features` shows exactly
what's there.

### Finding settings and allowed values

```bash
python3 main.py --list-features
```

prints every feature grouped by category, its current value, access mode (`rw` = settable,
`ro` = read-only) and, for choice settings, the allowed options. For example:

```
AcquisitionFrameRate = High [rw]  options: Low, Mid, High
ExposureAuto = Off [rw]  options: Off, Continuous
```

### Common settings

| Goal | Settings |
|---|---|
| Brighter image | Increase `ExposureTime` (µs, max ~31776) first, then `Gain` (2–6, adds noise) |
| Freeze fast motion | Short `ExposureTime` (e.g. 100–1000 µs) + more light or `Gain` |
| Automatic exposure | `ExposureAuto: Continuous`, brightness target `AutoExposureTarget` (20–200) |
| Frame rate | `AcquisitionFrameRate: Low / Mid / High`; long exposures lower it further |
| Higher frame rate | `High` + short exposure + smaller region (640 × 480 ran at ~500 fps) |
| Crop | `Width` (multiple of 16), `Height`, `OffsetX` (multiple of 2), `OffsetY` (keep even) |
| Mirror / flip | `ReverseX: true`, `ReverseY: true` (colors handled automatically) |
| More bit depth | `PixelFormat: BayerBG12` (16-bit PNGs) |
| Raw sensor data | `debayer: false` or `--raw` |
| Color balance in the camera | `RGain` / `GGain` / `BGain` (100 = neutral) + `white_balance: null` |
| Less / more color | `Saturation` (0 = gray, 100 = normal, 200 = max) |
| External hardware trigger | `TriggerMode: "On"`, `TriggerActivation: RisingEdge`, `TriggerCount: 1` |

Measured frame rates at full resolution:

| Setting | fps |
|---|---|
| `High`, 1 ms exposure | ~239 |
| `High`, 3–5 ms | ~175–200 |
| `Mid`, 3 ms | ~121 |
| `Low`, 3 ms | ~81 |
| `Low`, 10 ms | ~34 |
| `Low`, 30 ms | ~11 |

Not available over Aravis (tested, no effect): binning (`ResolutionMod`) and
`ResolutionPresetSel`. Use `Width`/`Height` cropping instead.

### Multiple configs

Keep one YAML per setup and pick one at run time:

```bash
cp config.yaml fast_crop.yaml    # edit Width/Height/ExposureTime...
python3 main.py --config fast_crop.yaml --preview
```

## Using it from Python

```python
from main import open_camera, apply_features, load_config, Grabber, ColorConverter, bayer_pattern

cam = open_camera()
cfg, _ = load_config("config.yaml")
apply_features(cam, cfg["camera"])
to_color = ColorConverter(bayer_pattern(cam), white_balance="auto")

with Grabber(cam) as g:
    raw = g.read()        # raw Bayer numpy array, (1024, 1280) uint8 for BayerBG8; None on timeout
    img = to_color(raw)   # (1024, 1280, 3) BGR, ready for cv2.imwrite / cv2.imshow
```

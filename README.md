# industrial-cams

Scripts to capture images and record video from USB3 Vision industrial cameras on Linux.
Each camera has its own folder with a `main.py`, a commented `config.yaml`, a udev rule and
a README covering setup and every setting.

Both use [Aravis](https://github.com/AravisProject/aravis), an open-source camera library
from Ubuntu's package repositories, so no vendor SDK is needed.

## Cameras

| Folder | Camera | Sensor | Max frame rate (measured) | Output |
|---|---|---|---|---|
| [`MV-CA050-12UM/`](MV-CA050-12UM/) | Hikrobot MV-CA050-12UM (`2bdf:0001`) | 5 MP mono, 2448 × 2048 | ~47 fps | Grayscale, 8- or 16-bit |
| [`MV-SUA133GC/`](MV-SUA133GC/) | MindVision MV-SUA133GC (`f622:0001`) | 1.3 MP color, 1280 × 1024 | ~200 fps (~500 fps at 640 × 480) | Color (converted from raw Bayer), 8- or 16-bit |

Not sure which camera is plugged in? Run `lsusb` and look for the USB IDs above.

## Quick start

One-time setup, shared by both cameras:

```bash
sudo apt install gir1.2-aravis-0.8 aravis-tools python3-gi python3-numpy python3-opencv python3-yaml
```

Each camera also needs its udev rule installed so it can be used without `sudo`: see
**Setup** in the camera's README.

Then, from a camera's folder:

```bash
cd MV-SUA133GC                # or MV-CA050-12UM
python3 main.py               # save one image using config.yaml
python3 main.py --preview     # live view: 's' saves, 'q' quits
python3 main.py --video       # record a 10 s video
python3 main.py --help        # all options
```

Camera settings (exposure, gain, cropping, frame rate, trigger, …) are set in that
folder's `config.yaml`. The camera's README explains each one.

## Layout

```
MV-CA050-12UM/    Hikrobot monochrome camera
MV-SUA133GC/      MindVision color camera
captures/         where images and videos are saved (contents are git-ignored)
```

Both cameras can be attached at the same time: each folder's `main.py` opens only its own
model.

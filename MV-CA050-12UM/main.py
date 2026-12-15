#!/usr/bin/env python3
"""Read images from a Hikrobot MV-CA050-12UM (USB3 Vision, mono, 2448x2048).

Uses Aravis (open-source GenICam / USB3 Vision driver) through PyGObject.
Camera settings are loaded from config.yaml (see that file for documentation).

Examples:
    python3 main.py                       # settings from config.yaml, save frame(s)
    python3 main.py -n 10 --exposure 500  # override: 10 frames, 500 us exposure
    python3 main.py --preview             # live view: 's' saves, 'q' quits
    python3 main.py --video --duration 10 # record a 10 s video
    python3 main.py --video --preview     # record while showing a live view ('q' stops)
    python3 main.py --config my.yaml      # use another config file
    python3 main.py --list-features       # print every camera setting and exit
"""
import argparse
import os
import queue
import sys
import threading
import time

import cv2
import gi
import numpy as np
import yaml

gi.require_version("Aravis", "0.8")
from gi.repository import Aravis  # noqa: E402

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_CONFIG = os.path.join(HERE, "config.yaml")
ROI_FEATURES = ("Width", "Height", "OffsetX", "OffsetY")
MODEL = "MV-CA050-12UM"     # model name the camera reports over USB


def open_camera(device_id=None):
    """Open the camera. Without device_id, picks the first MV-CA050-12UM (other cameras are skipped)."""
    Aravis.update_device_list()
    n = Aravis.get_n_devices()
    if n == 0:
        sys.exit("No camera found. Is it plugged in and is the udev rule installed? (see README.md)")
    for i in range(n):
        print(f"{i}: {Aravis.get_device_vendor(i)} {Aravis.get_device_model(i)} "
              f"SN={Aravis.get_device_serial_nbr(i)} ({Aravis.get_device_protocol(i)})")
    if device_id is None:
        matches = [i for i in range(n) if Aravis.get_device_model(i) == MODEL]
        if not matches:
            sys.exit(f"No {MODEL} found among the cameras above (use --device to pick another one)")
        device_id = Aravis.get_device_id(matches[0])
    cam = Aravis.Camera.new(device_id)
    print(f"Opened {cam.get_vendor_name()} {cam.get_model_name()} SN={cam.get_device_serial_number()}")
    return cam


def load_config(path):
    if path is None:
        return {}, HERE
    with open(path) as f:
        cfg = yaml.safe_load(f) or {}
    return cfg, os.path.dirname(os.path.abspath(path))


def set_feature(cam, name, value):
    """Write one GenICam feature, given as a YAML value (bool/int/float/str)."""
    node = cam.get_device().get_genicam().get_node(name)
    if node is None:
        raise ValueError(f"camera has no feature named '{name}' (names are case-sensitive)")
    if isinstance(value, bool):
        value = "true" if value else "false"
    node.set_value_from_string(str(value))
    return node.get_value_as_string()


def apply_features(cam, features):
    """Write features to the camera in the order given. Exits on the first error."""
    if any(k in features for k in ROI_FEATURES):
        # Zero the offsets first so a larger Width/Height is never rejected
        # because of an old offset; the configured offsets are applied afterwards.
        for k in ("OffsetX", "OffsetY"):
            set_feature(cam, k, 0)
    for name, value in features.items():
        try:
            actual = set_feature(cam, name, value)
        except Exception as e:
            sys.exit(f"Failed to set {name} = {value!r}: {e}")
        print(f"  {name} = {actual}")


def print_summary(cam):
    x, y, w, h = cam.get_region()
    fps = cam.get_device().get_float_feature_value("ResultingFrameRate")
    print(f"Region {w}x{h} @ ({x},{y}), pixel format {cam.get_pixel_format_as_string()}, "
          f"exposure {cam.get_exposure_time():.0f} us, gain {cam.get_gain():.2f} dB, "
          f"frame rate {fps:.1f} fps")


def list_features(cam):
    """Print every available camera feature with its current value and access mode."""
    genicam = cam.get_device().get_genicam()

    def walk(name, depth):
        node = genicam.get_node(name)
        if node is None:
            return
        if isinstance(node, Aravis.GcCategory):
            print("  " * depth + f"[{name}]")
            for child in node.get_features():
                walk(child, depth + 1)
            return
        try:
            if not (node.is_available() and node.is_implemented()):
                return
            value = node.get_value_as_string()
        except Exception:
            value = "-"
        try:
            access = node.get_actual_access_mode().value_nick
        except Exception:
            access = "?"
        extra = ""
        if isinstance(node, Aravis.GcEnumeration):
            try:
                extra = "  options: " + ", ".join(node.dup_available_string_values())
            except Exception:
                pass
        print("  " * depth + f"{name} = {value} [{access}]{extra}")

    walk("Root", 0)


def buffer_to_array(buf):
    w, h = buf.get_image_width(), buf.get_image_height()
    data = buf.get_data()
    if len(data) == w * h:
        dtype = np.uint8            # Mono8
    elif len(data) == 2 * w * h:
        dtype = np.uint16           # Mono10 / Mono12 (one pixel per 16-bit word)
    else:
        raise RuntimeError("Packed pixel formats (Mono10Packed/Mono12Packed) are not supported; "
                           "use Mono8, Mono10 or Mono12")
    return np.frombuffer(data, dtype=dtype, count=w * h).reshape(h, w).copy()


class Grabber:
    def __init__(self, cam, n_buffers=8):
        self.cam = cam
        self.stream = cam.create_stream(None, None)
        payload = cam.get_payload()
        for _ in range(n_buffers):
            self.stream.push_buffer(Aravis.Buffer.new_allocate(payload))

    def __enter__(self):
        self.cam.start_acquisition()
        return self

    def __exit__(self, *exc):
        self.cam.stop_acquisition()

    def read(self, timeout_s=2.0):
        """Return the next frame as a numpy array, or None on timeout/error."""
        buf = self.stream.timeout_pop_buffer(int(timeout_s * 1e6))
        if buf is None:
            return None
        try:
            if buf.get_status() != Aravis.BufferStatus.SUCCESS:
                print(f"Frame error: {buf.get_status().value_nick}")
                return None
            return buffer_to_array(buf)
        finally:
            self.stream.push_buffer(buf)


def timestamp():
    return f"{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}"


def save(img, out_dir, tag):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{tag}_{timestamp()}.png")
    cv2.imwrite(path, img)
    print(f"Saved {path}")


def to_8bit(img, bits):
    """Scale a Mono10/Mono12 frame (uint16) down to uint8 for display or video."""
    if img.dtype == np.uint8:
        return img
    return (img >> (bits - 8)).astype(np.uint8)


# FourCC -> file extension. Videos are always 8-bit grayscale.
VIDEO_CODECS = {
    "mp4v": "mp4",   # MPEG-4 Part 2: fast, plays almost everywhere (default)
    "avc1": "mp4",   # H.264: smaller files, slower to encode
    "XVID": "avi",   # MPEG-4 in AVI: fastest encoder
    "MJPG": "avi",   # Motion-JPEG: every frame a JPEG, big files, easy to seek
    "FFV1": "mkv",   # lossless: exact pixels, very big files, slow
}


class VideoRecorder:
    """Writes frames to a video file in a background thread.

    The camera loop only puts frames in a queue, so slow encoding doesn't stall
    acquisition. If the encoder falls behind and the queue fills, frames are
    dropped and counted rather than blocking the camera.
    """

    def __init__(self, path, fps, size, codec, queue_size=64):
        self.path = path
        self.writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*codec), fps, size, isColor=False)
        if not self.writer.isOpened():
            raise RuntimeError(f"OpenCV could not open a '{codec}' writer for {path}")
        self.queue = queue.Queue(maxsize=queue_size)
        self.written = 0
        self.dropped = 0
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def _run(self):
        while True:
            frame = self.queue.get()
            if frame is None:
                break
            self.writer.write(frame)
            self.written += 1

    def write(self, frame):
        try:
            self.queue.put_nowait(frame)
        except queue.Full:
            self.dropped += 1

    def close(self):
        self.queue.put(None)
        self.thread.join()
        self.writer.release()


def show(img, bits, title):
    view = to_8bit(img, bits)
    cv2.imshow(title, cv2.resize(view, (view.shape[1] // 3, view.shape[0] // 3)))


def record_video(grabber, path, fps, codec, duration, preview, bits):
    """Record frames to `path` for `duration` seconds (0 = until 'q' in preview or Ctrl+C)."""
    stop_hint = "'q' in the preview window or Ctrl+C" if preview else "Ctrl+C"
    if duration > 0:
        print(f"Recording {path} ({codec}, {fps:.1f} fps, {duration:g} s); stop early with {stop_hint}")
    else:
        print(f"Recording {path} ({codec}, {fps:.1f} fps); stop with {stop_hint}")

    recorder = None
    start = None
    _, failures0, underruns0 = grabber.stream.get_statistics()
    try:
        while True:
            img = grabber.read()
            if img is None:
                print("Timed out waiting for a frame (if TriggerMode is On, the camera waits for a trigger)")
                continue
            frame = to_8bit(img, bits)
            if recorder is None:  # open on the first frame so the size always matches
                recorder = VideoRecorder(path, fps, (frame.shape[1], frame.shape[0]), codec)
                start = time.time()
            recorder.write(frame)
            if preview:
                show(img, bits, "Recording (q=stop)")
                if (cv2.waitKey(1) & 0xFF) == ord("q"):
                    break
            if duration > 0 and time.time() - start >= duration:
                break
    except KeyboardInterrupt:
        print("\nStopped by Ctrl+C")
    finally:
        # Count only frames lost while recording (the camera keeps streaming while the file is finished).
        _, failures, underruns = grabber.stream.get_statistics()
        failures, underruns = failures - failures0, underruns - underruns0
        if preview:
            cv2.destroyAllWindows()
        if recorder is None:
            print("No frames recorded")
            return
        elapsed = time.time() - start
        print("Finishing video file...")
        recorder.close()
        print(f"Saved {path}")
        print(f"  {recorder.written} frames in {elapsed:.1f} s ({recorder.written / max(elapsed, 1e-6):.1f} fps captured, "
              f"file plays at {fps:.1f} fps)")
        lost = recorder.dropped + failures + underruns
        if lost:
            print(f"  WARNING: {lost} frames lost (encoder too slow: {recorder.dropped}, "
                  f"USB/stream errors: {failures}, no free buffer: {underruns}). "
                  f"Try codec XVID, a lower AcquisitionFrameRate, or a smaller region.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=DEFAULT_CONFIG if os.path.exists(DEFAULT_CONFIG) else None,
                   help="YAML config file (default: config.yaml next to this script)")
    p.add_argument("-n", "--num", type=int, help="frames to save (overrides capture.num)")
    p.add_argument("--exposure", type=float, help="exposure in us; sets ExposureAuto=Off (overrides config)")
    p.add_argument("--gain", type=float, help="gain in dB; sets GainAuto=Off (overrides config)")
    p.add_argument("--pixel-format", help="e.g. Mono8, Mono12 (overrides config)")
    p.add_argument("--out", help="output folder (overrides capture.out)")
    p.add_argument("--preview", action="store_true", help="live preview window (overrides capture.preview)")
    p.add_argument("--video", action="store_true", help="record a video instead of saving PNGs (overrides capture.video)")
    p.add_argument("--duration", type=float, help="video length in seconds, 0 = until 'q'/Ctrl+C (overrides capture.video_duration)")
    p.add_argument("--codec", choices=sorted(VIDEO_CODECS), help="video codec (overrides capture.video_codec)")
    p.add_argument("--video-fps", type=float, help="frame rate stored in the video file (overrides capture.video_fps; default: camera frame rate)")
    p.add_argument("--device", default=None, help="Aravis device id (default: first MV-CA050-12UM)")
    p.add_argument("--list-features", action="store_true", help="print all camera features and exit")
    args = p.parse_args()

    cam = open_camera(args.device)
    if args.list_features:
        list_features(cam)
        return

    cfg, cfg_dir = load_config(args.config)
    capture = cfg.get("capture") or {}
    features = dict(cfg.get("camera") or {})

    # Command-line overrides (appended last so they win).
    if args.pixel_format:
        features["PixelFormat"] = args.pixel_format
    if args.exposure is not None:
        features.pop("ExposureTime", None)
        features["ExposureAuto"] = "Off"
        features["ExposureTime"] = args.exposure
    if args.gain is not None:
        features.pop("Gain", None)
        features["GainAuto"] = "Off"
        features["Gain"] = args.gain

    print(f"Applying settings from {args.config or '(no config file)'}:")
    apply_features(cam, features)
    print_summary(cam)

    num = args.num if args.num is not None else int(capture.get("num", 1))
    out = args.out or os.path.join(cfg_dir, capture.get("out", "../captures"))
    preview = args.preview or bool(capture.get("preview", False))
    video = args.video or bool(capture.get("video", False))
    tag = cam.get_model_name()
    pixel_format = cam.get_pixel_format_as_string()
    bits = {"Mono10": 10, "Mono12": 12}.get(pixel_format, 8)

    with Grabber(cam) as g:
        if video:
            duration = args.duration if args.duration is not None else float(capture.get("video_duration", 10))
            codec = args.codec or capture.get("video_codec", "mp4v")
            if codec not in VIDEO_CODECS:
                sys.exit(f"Unknown video_codec '{codec}'. Choose from: {', '.join(VIDEO_CODECS)}")
            fps = args.video_fps or capture.get("video_fps") or \
                cam.get_device().get_float_feature_value("ResultingFrameRate")
            os.makedirs(out, exist_ok=True)
            path = os.path.join(out, f"{tag}_{timestamp()}.{VIDEO_CODECS[codec]}")
            record_video(g, path, fps, codec, duration, preview, bits)
        elif preview:
            while True:
                img = g.read()
                if img is not None:
                    show(img, bits, "MV-CA050-12UM (s=save, q=quit)")
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("s") and img is not None:
                    save(img, out, tag)
            cv2.destroyAllWindows()
        else:
            saved = 0
            while saved < num:
                img = g.read()
                if img is None:
                    print("Timed out waiting for a frame (if TriggerMode is On, the camera waits for a trigger)")
                    continue
                save(img, out, tag)
                saved += 1


if __name__ == "__main__":
    main()

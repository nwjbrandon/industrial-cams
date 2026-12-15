#!/usr/bin/env python3
"""Read images from a MindVision MV-SUA133GC (USB3 Vision, color, 1280x1024).

Uses Aravis (open-source GenICam / USB3 Vision driver) through PyGObject.
Camera settings are loaded from config.yaml (see that file for documentation).

The camera sends raw Bayer data; this script converts it to color (debayer) and
applies white balance in software.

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
MODEL = "SUA133GC"          # model name the camera reports over USB
TAG = "MV-SUA133GC"         # prefix for saved files

# Bayer pattern (first two pixels of the first two rows) -> OpenCV conversion.
BAYER_TO_BGR = {
    "BG": cv2.COLOR_BayerBGGR2BGR,
    "RG": cv2.COLOR_BayerRGGB2BGR,
    "GR": cv2.COLOR_BayerGRBG2BGR,
    "GB": cv2.COLOR_BayerGBRG2BGR,
}


def bayer_pattern(cam):
    """Bayer pattern of the frames the camera sends.

    The sensor is BG (BGGR); ReverseX/ReverseY mirror the image and so change the
    pattern. The camera's PixelFormat value can't be trusted for this (writing
    PixelFormat after a flip resets the name to BG), so work it out from the flips.
    """
    d = cam.get_device()
    rows = [["B", "G"], ["G", "R"]]
    if d.get_boolean_feature_value("ReverseY"):
        rows = rows[::-1]
    if d.get_boolean_feature_value("ReverseX"):
        rows = [r[::-1] for r in rows]
    return rows[0][0] + rows[0][1]


def open_camera(device_id=None):
    """Open the camera. Without device_id, picks the first MV-SUA133GC (other cameras are skipped)."""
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
    # This camera doesn't implement DeviceVendorName/DeviceModelName, so name it from the USB info.
    print(f"Opened {device_id}")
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
    speed = cam.get_device().get_string_feature_value("AcquisitionFrameRate")
    depth = 8 if cam.get_payload() == w * h else 16
    print(f"Region {w}x{h} @ ({x},{y}), Bayer {bayer_pattern(cam)} {depth}-bit, "
          f"exposure {cam.get_exposure_time():.0f} us, gain {cam.get_gain():.2f}, speed {speed}")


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


class ColorConverter:
    """Raw Bayer frame -> BGR image with white balance.

    white_balance: None = no correction, "auto" = gray-world gains measured on the
    first frame and then held fixed, or [r, g, b] gains (e.g. [1.6, 1.0, 1.4]).
    """

    def __init__(self, pattern, debayer=True, white_balance="auto"):
        self.code = BAYER_TO_BGR[pattern] if debayer else None
        self.white_balance = white_balance
        self.gains = None  # (b, g, r)
        if isinstance(white_balance, (list, tuple)):
            r, g, b = (float(v) for v in white_balance)
            self.gains = (b, g, r)
        elif white_balance not in (None, "auto"):
            raise ValueError(f"white_balance must be null, auto or [r, g, b], not {white_balance!r}")

    def __call__(self, raw):
        if self.code is None:
            return raw
        bgr = cv2.cvtColor(raw, self.code)
        if self.white_balance == "auto" and self.gains is None:
            b, g, r = (max(float(m), 1e-3) for m in cv2.mean(bgr)[:3])
            self.gains = (g / b, 1.0, g / r)
            print(f"Auto white balance gains (r, g, b): [{self.gains[2]:.2f}, 1.00, {self.gains[0]:.2f}]")
        if self.gains is not None:
            bgr = cv2.multiply(bgr, self.gains + (0,))  # saturates instead of wrapping
        return bgr


class Grabber:
    def __init__(self, cam, n_buffers=8):
        self.cam = cam
        # The camera's frame leader doesn't carry the image size, so take it from the settings.
        _, _, self.width, self.height = cam.get_region()
        self.stream = cam.create_stream(None, None)
        payload = cam.get_payload()
        for _ in range(n_buffers):
            self.stream.push_buffer(Aravis.Buffer.new_allocate(payload))

    def __enter__(self):
        self.cam.start_acquisition()
        return self

    def __exit__(self, *exc):
        self.cam.stop_acquisition()

    def _to_array(self, data):
        w, h = self.width, self.height
        if len(data) == w * h:
            dtype = np.uint8            # Bayer..8
        elif len(data) == 2 * w * h:
            dtype = np.uint16           # BayerBG12: the camera scales it to the full 0..65535 range
        else:
            raise RuntimeError("Packed pixel formats (Bayer..12Packed) are not supported; "
                               "use BayerBG8 or BayerBG12")
        return np.frombuffer(data, dtype=dtype, count=w * h).reshape(h, w).copy()

    def read(self, timeout_s=2.0):
        """Return the next raw frame as a numpy array, or None on timeout/error."""
        buf = self.stream.timeout_pop_buffer(int(timeout_s * 1e6))
        if buf is None:
            return None
        try:
            if buf.get_status() != Aravis.BufferStatus.SUCCESS:
                print(f"Frame error: {buf.get_status().value_nick}")
                return None
            return self._to_array(buf.get_data())
        finally:
            self.stream.push_buffer(buf)


def timestamp():
    return f"{time.strftime('%Y%m%d_%H%M%S')}_{int(time.time() * 1000) % 1000:03d}"


def save(img, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    path = os.path.join(out_dir, f"{TAG}_{timestamp()}.png")
    cv2.imwrite(path, img)
    print(f"Saved {path}")


def to_8bit(img):
    """Scale a 16-bit frame down to uint8 for display or video."""
    if img.dtype == np.uint8:
        return img
    return (img >> 8).astype(np.uint8)


# FourCC -> file extension.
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

    def __init__(self, path, fps, size, codec, is_color, queue_size=64):
        self.path = path
        self.writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*codec), fps, size, isColor=is_color)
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


def show(img, title):
    view = to_8bit(img)
    scale = 960 / view.shape[1] if view.shape[1] > 960 else 1.0
    cv2.imshow(title, cv2.resize(view, None, fx=scale, fy=scale) if scale != 1.0 else view)


def record_video(grabber, convert, path, fps, max_fps, codec, duration, preview):
    """Record frames to `path` for `duration` seconds (0 = until 'q' in preview or Ctrl+C).

    max_fps: keep at most this many frames per second (others are skipped), so the
    encoder keeps up and the file plays at real-time speed. None/0 = keep every frame.
    fps: playback rate written into the file. None = the recorded rate: max_fps, or the
    camera's frame rate measured over the first second if that is lower.
    """
    stop_hint = "'q' in the preview window or Ctrl+C" if preview else "Ctrl+C"
    fps_text = f"{fps:.1f} fps" if fps else "fps measured from the camera"
    if max_fps:
        fps_text += f", keeping at most {max_fps:g} fps"
    if duration > 0:
        print(f"Recording {path} ({codec}, {fps_text}, {duration:g} s); stop early with {stop_hint}")
    else:
        print(f"Recording {path} ({codec}, {fps_text}); stop with {stop_hint}")

    recorder = None
    pending = []      # frames held while measuring the frame rate
    start = None
    camera_frames = 0
    next_keep = 0.0   # time the next frame may be kept (for max_fps)
    _, failures0, underruns0 = grabber.stream.get_statistics()
    try:
        while True:
            raw = grabber.read()
            if raw is None:
                print("Timed out waiting for a frame (if TriggerMode is On, the camera waits for a trigger)")
                continue
            now = time.time()
            if start is None:
                start = next_keep = now
            camera_frames += 1
            if max_fps and now < next_keep:
                continue                          # skip: over the max_fps budget
            if max_fps:
                if now - next_keep > 1.0 / max_fps:
                    next_keep = now               # fell behind (e.g. a stall): don't burst to catch up
                next_keep += 1.0 / max_fps
            frame = to_8bit(convert(raw))
            if recorder is None:
                pending.append(frame)
                if fps is None and now - start < 1.0:
                    continue
                if fps is None:
                    camera_fps = (camera_frames - 1) / (now - start)
                    fps = (len(pending) - 1) / (now - start)
                    if max_fps and abs(fps - max_fps) < 0.05 * max_fps:
                        fps = float(max_fps)
                    print(f"Camera runs at {camera_fps:.1f} fps; recording at {fps:.1f} fps")
                recorder = VideoRecorder(path, fps, (frame.shape[1], frame.shape[0]), codec,
                                         is_color=frame.ndim == 3)
                for f in pending:
                    recorder.write(f)
                pending = []
            else:
                recorder.write(frame)
            if preview:
                show(frame, "Recording (q=stop)")
                if (cv2.waitKey(1) & 0xFF) == ord("q"):
                    break
            if duration > 0 and now - start >= duration:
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
            print("Stopped before the video was started; nothing saved")
            return
        elapsed = time.time() - start
        print("Finishing video file...")
        recorder.close()
        print(f"Saved {path}")
        print(f"  {recorder.written} frames in {elapsed:.1f} s ({recorder.written / max(elapsed, 1e-6):.1f} fps recorded, "
              f"file plays at {fps:.1f} fps; camera delivered {camera_frames} frames)")
        lost = recorder.dropped + failures + underruns
        if lost:
            print(f"  WARNING: {lost} frames lost (encoder too slow: {recorder.dropped}, "
                  f"USB/stream errors: {failures}, no free buffer: {underruns}). "
                  f"Try a lower video_max_fps, codec XVID, or a smaller region.")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--config", default=DEFAULT_CONFIG if os.path.exists(DEFAULT_CONFIG) else None,
                   help="YAML config file (default: config.yaml next to this script)")
    p.add_argument("-n", "--num", type=int, help="frames to save (overrides capture.num)")
    p.add_argument("--exposure", type=float, help="exposure in us; sets ExposureAuto=Off (overrides config)")
    p.add_argument("--gain", type=float, help="analog gain 2..6 (overrides config)")
    p.add_argument("--pixel-format", help="e.g. BayerBG8, BayerBG12 (overrides config)")
    p.add_argument("--out", help="output folder (overrides capture.out)")
    p.add_argument("--preview", action="store_true", help="live preview window (overrides capture.preview)")
    p.add_argument("--raw", action="store_true", help="save the raw Bayer image, no debayer/white balance (overrides capture.debayer)")
    p.add_argument("--video", action="store_true", help="record a video instead of saving PNGs (overrides capture.video)")
    p.add_argument("--duration", type=float, help="video length in seconds, 0 = until 'q'/Ctrl+C (overrides capture.video_duration)")
    p.add_argument("--codec", choices=sorted(VIDEO_CODECS), help="video codec (overrides capture.video_codec)")
    p.add_argument("--video-fps", type=float, help="frame rate stored in the video file (overrides capture.video_fps; default: recorded rate)")
    p.add_argument("--max-fps", type=float, help="keep at most this many frames/s in the video, 0 = all (overrides capture.video_max_fps)")
    p.add_argument("--device", default=None, help="Aravis device id (default: first MV-SUA133GC)")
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
        features["Gain"] = args.gain

    print(f"Applying settings from {args.config or '(no config file)'}:")
    apply_features(cam, features)
    print_summary(cam)

    num = args.num if args.num is not None else int(capture.get("num", 1))
    out = args.out or os.path.join(cfg_dir, capture.get("out", "../captures"))
    preview = args.preview or bool(capture.get("preview", False))
    video = args.video or bool(capture.get("video", False))
    debayer = False if args.raw else bool(capture.get("debayer", True))
    convert = ColorConverter(bayer_pattern(cam), debayer, capture.get("white_balance", "auto"))

    with Grabber(cam) as g:
        if video:
            duration = args.duration if args.duration is not None else float(capture.get("video_duration", 10))
            codec = args.codec or capture.get("video_codec", "mp4v")
            if codec not in VIDEO_CODECS:
                sys.exit(f"Unknown video_codec '{codec}'. Choose from: {', '.join(VIDEO_CODECS)}")
            fps = args.video_fps or capture.get("video_fps")  # None = recorded rate
            max_fps = args.max_fps if args.max_fps is not None else capture.get("video_max_fps", 30)
            os.makedirs(out, exist_ok=True)
            path = os.path.join(out, f"{TAG}_{timestamp()}.{VIDEO_CODECS[codec]}")
            record_video(g, convert, path, fps, max_fps, codec, duration, preview)
        elif preview:
            while True:
                raw = g.read()
                img = convert(raw) if raw is not None else None
                if img is not None:
                    show(img, "MV-SUA133GC (s=save, q=quit)")
                key = cv2.waitKey(1) & 0xFF
                if key == ord("q"):
                    break
                if key == ord("s") and img is not None:
                    save(img, out)
            cv2.destroyAllWindows()
        else:
            saved = 0
            while saved < num:
                raw = g.read()
                if raw is None:
                    print("Timed out waiting for a frame (if TriggerMode is On, the camera waits for a trigger)")
                    continue
                save(convert(raw), out)
                saved += 1


if __name__ == "__main__":
    main()

import argparse
from contextlib import ExitStack, suppress
from datetime import datetime, timezone
import fcntl
import json
import logging
import math
from pathlib import Path
import signal
import subprocess
import time
from uuid import uuid4

import cv2
import numpy as np

from archive import Archive

# Zero-based index of "bird" in the 80-class COCO YOLO output.
BIRD = 14


def detections(result, threshold):
    for row in result[BIRD]:
        y0, x0, y1, x1, score = map(float, row[:5])
        if not all(map(math.isfinite, (x0, y0, x1, y1, score))):
            continue
        if not threshold <= score <= 1:
            continue
        x0, y0, x1, y1 = np.clip([x0, y0, x1, y1], 0, 1).tolist()
        if x1 > x0 and y1 > y0:
            yield score, x0, y0, x1, y1


class Motion:
    def __init__(self, config):
        self.config = config
        self.mask = np.zeros((180, 320), np.uint8)
        for polygon in config["motion_regions"]:
            points = np.rint(np.array(polygon) * [319, 179]).astype(np.int32)
            cv2.fillPoly(self.mask, [points], 255)
        self.area = cv2.countNonZero(self.mask)
        if not self.area:
            raise ValueError("motion_regions must cover part of the frame")
        self.previous = None
        self.streak = 0

    def update(self, frame):
        small = cv2.resize(frame, (320, 180), interpolation=cv2.INTER_AREA)
        gray = cv2.GaussianBlur(cv2.cvtColor(small, cv2.COLOR_BGR2GRAY), (5, 5), 0)
        if self.previous is not None:
            delta = cv2.absdiff(self.previous, gray)
            _, moving = cv2.threshold(delta, self.config["pixel_threshold"], 255, cv2.THRESH_BINARY)
            changed = cv2.countNonZero(cv2.bitwise_and(moving, self.mask))
            self.streak = self.streak + 1 if changed / self.area >= self.config["motion_threshold"] else 0
        self.previous = gray
        return self.streak >= self.config["motion_frames"]


class Clip:
    def __init__(self, archive, frame, fps, started):
        self.archive = archive
        self.started = started
        self.id = datetime.fromtimestamp(started, timezone.utc).strftime("%Y%m%dT%H%M%S") + "-" + uuid4().hex[:12]
        self.temporary = archive.clips / f"{self.id}.part.mp4"
        self.fps = fps
        self.frames = 0
        self.events = []
        self.last_inference = float("-inf")
        height, width = frame.shape[:2]
        self.encoder = subprocess.Popen([
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin",
            "-f", "rawvideo", "-pixel_format", "bgr24", "-video_size", f"{width}x{height}",
            "-framerate", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264",
            "-threads", "2", "-preset", "ultrafast", "-crf", "24", "-pix_fmt", "yuv420p",
            "-movflags", "+faststart", str(self.temporary),
        ], stdin=subprocess.PIPE)

    @property
    def offset(self):
        return self.frames / self.fps

    def write(self, frame):
        self.encoder.stdin.write(frame.tobytes())
        self.frames += 1

    def close(self, publish=True):
        try:
            with suppress(BrokenPipeError):
                self.encoder.stdin.close()
            try:
                status = self.encoder.wait(timeout=20)
            except subprocess.TimeoutExpired:
                self.encoder.kill()
                self.encoder.wait()
                raise
            if publish and status != 0:
                raise RuntimeError(f"FFmpeg failed with status {status}")
            if publish and self.frames:
                self.archive.publish(self.id, self.temporary, self.started, self.offset, self.events)
                logging.info("Saved %s with %d bird detections", self.id, len(self.events))
        finally:
            self.temporary.unlink(missing_ok=True)


def run(config, archive, stop):
    from gpiozero import DigitalInputDevice
    from picamera2 import Picamera2
    from picamera2.devices import Hailo

    model = Path(config["model"])
    if not model.is_file():
        raise FileNotFoundError(f"Missing Hailo-10H HEF: {model}")
    fps = config["fps"]
    motion = Motion(config)
    with (archive.root / "capture.lock").open("a") as lock, ExitStack() as resources:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        archive.recover()
        can_record = archive.prune(config)
        camera = resources.enter_context(Picamera2())
        hailo = resources.enter_context(Hailo(str(model)))
        pir = DigitalInputDevice(config["pir_gpio"], pull_up=False)
        resources.callback(pir.close)
        model_h, model_w, _ = hailo.get_input_shape()
        camera.configure(camera.create_video_configuration(
            main={"size": (config["width"], config["height"]), "format": "RGB888"},
            controls={"FrameRate": fps},
        ))
        camera.start()
        resources.callback(camera.stop)
        warm_until = time.monotonic() + config["pir_warmup_seconds"]
        next_prune = time.monotonic() + 60
        clip = None
        try:
            while not stop[0]:
                frame = camera.capture_array()
                now = time.monotonic()
                observed = time.time()
                visual_motion = motion.update(frame)
                triggered = now >= warm_until and pir.is_active and visual_motion
                if clip is None and now >= next_prune:
                    can_record = archive.prune(config)
                    next_prune = now + 60
                if triggered and clip is None and can_record:
                    clip = Clip(archive, frame, fps, observed)
                    clip_start = now
                    logging.info("Recording %s", clip.id)
                if clip is None:
                    continue
                if triggered:
                    last_motion = now
                if now - clip.last_inference >= config["inference_seconds"]:
                    bgr = cv2.resize(frame, (model_w, model_h))
                    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
                    for bird in detections(hailo.run(rgb), config["bird_confidence"]):
                        clip.events.append((clip.offset, observed, *bird))
                    clip.last_inference = now
                clip.write(frame)
                if now - clip_start >= config["max_clip_seconds"] or now - last_motion >= config["tail_seconds"]:
                    completed, clip = clip, None
                    completed.close()
                    can_record = archive.prune(config)
        except Exception:
            if clip is not None:
                clip.close(publish=False)
                clip = None
            raise
        finally:
            if clip is not None:
                clip.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--data", default="data")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop = [False]

    def request_stop(_signal, _frame):
        stop[0] = True

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)
    run(json.loads(Path(args.config).read_text()), Archive(args.data), stop)

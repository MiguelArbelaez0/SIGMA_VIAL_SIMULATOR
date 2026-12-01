"""Análisis de los cuatro videos en el PC con una sola copia del detector."""

from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from time import monotonic

from sigma_vial.domain.image_tracking import ImageCalibration, ImageDetection, ImageTracker
from sigma_vial.domain.scenario import Access
from sigma_vial.infrastructure.image_vision import ImageFrame, YoloXDetector


@dataclass(frozen=True)
class CameraReading:
    frame: ImageFrame
    vehicles: tuple[ImageDetection, ...]
    stopped: tuple[ImageDetection, ...] | None


class CameraAnalysis:
    max_age = 4.0

    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="vision-pc")
        self.detector = None
        self.trackers = {}
        self.waiting = {}
        self.readings = {}
        self.errors = {}
        self.job = None
        self.last_started = {}

    def offer(self, access, frame):
        if frame.timestamp - self.last_started.get(access, float("-inf")) >= 0.45:
            self.waiting[access] = frame

    def detect(self, frame):
        if self.detector is None:
            model = Path(__file__).resolve().parents[3] / "assets/vision/yolox.onnx"
            self.detector = YoloXDetector(str(model))
        return tuple(self.detector.detect(frame))

    def poll(self):
        if self.job:
            access, tracker, frame, future = self.job
            if not future.done():
                return
            self.job = None
            if self.trackers.get(access) is tracker:
                try:
                    vehicles = future.result()
                except Exception:
                    self.errors[access] = "Análisis no disponible. Revisa OpenCV y el modelo YOLOX."
                    self.readings.pop(access, None)
                else:
                    self.errors.pop(access, None)
                    recent = (
                        tracker.last_time >= 0
                        and frame.timestamp - tracker.last_time <= self.max_age
                    )
                    tracks = tracker.update(vehicles, frame.timestamp, frame.pixels.shape[0])
                    stopped = tuple(
                        t.detection
                        for t in tracks
                        if t.state == "confirmado" and t.movement == "detenido" and t.wait >= 0.4
                    )
                    self.readings[access] = CameraReading(
                        frame, vehicles, stopped if recent else None
                    )
        if self.waiting:
            # Actualizar un fotograma pendiente conserva su turno en el diccionario.
            access = next(iter(self.waiting))
            frame = self.waiting.pop(access)
            tracker = self.trackers.get(access)
            if tracker is None or frame.timestamp - tracker.last_time > self.max_age:
                tracker = self.trackers[access] = ImageTracker(
                    ImageCalibration(max_missing=self.max_age)
                )
            self.last_started[access] = frame.timestamp
            self.job = access, tracker, frame, self.executor.submit(self.detect, frame)

    def current(self, access):
        reading = self.readings.get(access)
        if reading and monotonic() - reading.frame.timestamp <= self.max_age:
            return reading
        return None

    def discard(self, access):
        for mapping in (self.waiting, self.trackers, self.readings, self.errors, self.last_started):
            mapping.pop(access, None)

    def close(self):
        for access in Access:
            self.discard(access)
        self.executor.shutdown(wait=True, cancel_futures=True)

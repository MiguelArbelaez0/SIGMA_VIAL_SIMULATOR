"""Una captura HTTP por URL. El consumidor solo recibe el fotograma más reciente."""

from dataclasses import replace
from pathlib import Path
from socket import gaierror
from threading import Event, Lock
from time import monotonic

from PySide6.QtCore import QThread

from sigma_vial.infrastructure.image_vision import ImageFrame, YoloXDetector, read_next_frame
from sigma_vial.infrastructure.usb_camera import camera_jpegs, com_port
from sigma_vial.infrastructure.wifi_camera import is_esp32_stream, wifi_jpegs


class LiveStream(QThread):
    def __init__(self, url):
        super().__init__()
        self.setObjectName(f"sigma-camera-{url}")
        self.url = url
        self.stopping = Event()
        self.lock = Lock()
        self.latest = None
        self.north_token = None
        self.recognition_token = None
        self.detector = None
        self.failed_token = None
        self.error = ""
        self.last_received = monotonic()

    def take_frame(self):
        with self.lock:
            frame, self.latest = self.latest, None
            return frame

    def is_alive(self):
        return self.isRunning()

    def run(self):
        capture = None
        try:
            import cv2

            if com_port(self.url) or is_esp32_stream(self.url):
                import numpy as np

                frames = (
                    camera_jpegs(self.url, self.stopping, lambda: self.north_token)
                    if com_port(self.url)
                    else wifi_jpegs(self.url, self.stopping)
                )
                for jpeg, token, count in frames:
                    pixels = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_COLOR)
                    if pixels is not None:
                        self.publish(ImageFrame(pixels, monotonic(), token, count))
                return

            capture = cv2.VideoCapture(
                self.url,
                cv2.CAP_FFMPEG,
                [
                    cv2.CAP_PROP_OPEN_TIMEOUT_MSEC,
                    4000,
                    cv2.CAP_PROP_READ_TIMEOUT_MSEC,
                    2500,
                ],
            )
            if not capture.isOpened():
                self.error = "Comprueba la URL y la red de la cámara."
                return
            while not self.stopping.is_set():
                frame = read_next_frame(capture, monotonic())
                if frame is None:
                    break
                self.publish(frame)
        except ImportError:
            self.error = 'Instala el extra de video con pip install -e ".[vision]".'
        except TimeoutError:
            if com_port(self.url):
                self.error = (
                    f"{self.url} no respondió con una imagen. Comprueba que esta cámara tenga "
                    "cargado el firmware de la carpeta firmware/esp32-camara y suficiente energía."
                )
            elif is_esp32_stream(self.url):
                self.error = "La cámara aún no ha entregado una imagen."
            else:
                self.error = "La cámara agotó el tiempo de espera. Comprueba la red y la URL."
        except gaierror:
            self.error = "Nombre de cámara sin resolver. En Opciones puedes introducir su IP."
        except OSError as exc:
            if com_port(self.url):
                self.error = (
                    f"No se pudo abrir {self.url}: {exc}. Cierra PlatformIO/Monitor serie y "
                    "pulsa Reintentar."
                )
            else:
                self.error = f"No se pudo leer la cámara: {exc}. Comprueba la URL y la red."
        except Exception as exc:
            if com_port(self.url):
                self.error = (
                    f"Error leyendo {self.url} ({type(exc).__name__}). Revisa la cámara USB."
                )
            else:
                self.error = f"No se pudo leer el video ({type(exc).__name__})."
        finally:
            if capture is not None:
                capture.release()

    def publish(self, frame):
        token = self.recognition_token
        if token is not None:
            try:
                if self.failed_token is not token:
                    if self.detector is None:
                        model = Path(__file__).resolve().parents[3] / "assets/vision/yolox.onnx"
                        self.detector = YoloXDetector(str(model))
                    frame = replace(frame, vehicles=tuple(self.detector.detect(frame)))
            except Exception:
                self.failed_token = token
                self.detector = None
            frame = replace(
                frame,
                recognition_token=token,
                recognition_error="Reconocimiento no disponible. Revisa el modelo YOLOX local."
                if self.failed_token is token
                else "",
            )
        with self.lock:
            self.latest = frame
            self.last_received = monotonic()

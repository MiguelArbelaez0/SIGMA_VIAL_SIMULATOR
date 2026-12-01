"""Una captura HTTP por URL. El consumidor solo recibe el fotograma más reciente."""

from socket import gaierror
from threading import Event, Lock
from time import monotonic
from urllib.parse import urlsplit

from PySide6.QtCore import QThread

from sigma_vial.infrastructure.image_vision import ImageFrame, read_next_frame
from sigma_vial.infrastructure.usb_camera import camera_jpegs, campus_identity, com_port
from sigma_vial.infrastructure.wifi_camera import is_esp32_stream, wifi_jpegs


class LiveStream(QThread):
    def __init__(self, url):
        super().__init__()
        self.setObjectName(f"sigma-camera-{url}")
        self.url = url
        self.stopping = Event()
        self.lock = Lock()
        self.latest = None
        self.fallback_port = ""
        self.transport = ""
        self.has_image = False
        self.error = ""
        self.last_received = monotonic()

    def take_frame(self):
        with self.lock:
            frame, self.latest = self.latest, None
            return frame

    def is_alive(self):
        return self.isRunning()

    def jpegs(self):
        if com_port(self.url):
            self.transport = f"USB · {self.url}"
            yield from camera_jpegs(self.url, self.stopping)
            return
        self.transport = "Wi-Fi"
        try:
            yield from wifi_jpegs(self.url, self.stopping)
        except OSError:
            if self.stopping.is_set():
                return
            expected = urlsplit(self.url).hostname.split(".")[0]
            if not self.fallback_port:
                raise
            if not campus_identity(self.fallback_port, expected, self.stopping):
                raise OSError(
                    f"Sin video por Wi-Fi. {self.fallback_port} no confirmó el acceso {expected}."
                ) from None
            self.transport = f"USB · {self.fallback_port}"
            self.has_image = False
            self.last_received = monotonic()
            yield from camera_jpegs(self.fallback_port, self.stopping)

    def run(self):
        capture = None
        try:
            import cv2

            if com_port(self.url) or is_esp32_stream(self.url):
                import numpy as np

                for jpeg, token, count in self.jpegs():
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
        with self.lock:
            self.latest = frame
            self.has_image = True
            self.last_received = monotonic()

"""Video MJPEG servido por el firmware de las cuatro cámaras de presentación."""

from contextlib import closing
from http.client import HTTPConnection, IncompleteRead
from time import monotonic
from urllib.parse import urlsplit

from sigma_vial.domain.scenario import Access

PRESENTATION_STREAMS = {
    Access.NORTH: "http://192.168.4.240/stream",
    Access.SOUTH: "http://192.168.4.241/stream",
    Access.EAST: "http://192.168.4.242/stream",
    Access.WEST: "http://192.168.4.243/stream",
}
CAMPUS_STREAMS = {
    access: f"http://sigma-cam-{access.value.lower()}.local/stream" for access in Access
}


def is_esp32_stream(url):
    return url in PRESENTATION_STREAMS.values() or url in CAMPUS_STREAMS.values()


def wifi_jpegs(url, stopping):
    last_frame = None
    while not stopping.is_set():
        try:
            for jpeg in _read_stream(url, stopping):
                last_frame = monotonic()
                yield jpeg, None, None
            if stopping.is_set():
                return
            raise ConnectionError("La cámara cerró el video.")
        except OSError, IncompleteRead:
            if last_frame is None or monotonic() - last_frame >= 5:
                raise
            stopping.wait(0.25)


def _read_stream(url, stopping):
    address = urlsplit(url)
    with closing(HTTPConnection(address.hostname, address.port, timeout=2.5)) as connection:
        connection.request("GET", address.path)
        with connection.getresponse() as response:
            if (
                response.status != 200
                or response.headers.get_content_type() != "multipart/x-mixed-replace"
            ):
                raise OSError("La cámara no respondió con video MJPEG.")
            boundary = response.headers.get_boundary()
            if not boundary:
                raise OSError("Falta el separador del video MJPEG.")
            delimiter = b"--" + boundary.encode("ascii")
            while not stopping.is_set():
                line = response.readline(256)
                if line == b"\r\n":
                    continue
                if not line or line.rstrip() == delimiter + b"--":
                    return
                if line.rstrip() != delimiter:
                    raise OSError("Separador de fotograma inválido.")
                length = 0
                for _ in range(12):
                    line = response.readline(256)
                    if line == b"\r\n":
                        break
                    key, _, value = line.partition(b":")
                    if key.lower() == b"content-length" and value.strip().isdigit():
                        length = int(value.strip())
                else:
                    raise OSError("Cabecera de fotograma incompleta.")
                if not 0 < length <= 256 * 1024:
                    raise OSError("Tamaño de fotograma inválido.")
                jpeg = response.read(length)
                if len(jpeg) != length:
                    raise OSError("La cámara interrumpió el fotograma.")
                yield jpeg

from contextlib import ExitStack, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from threading import Event, Thread

import pytest
from PySide6.QtCore import QSettings, Qt
from PySide6.QtWidgets import QPushButton

from sigma_vial.domain.scenario import Access
from sigma_vial.presentation.camera_central import CameraCentral, camera_url
from sigma_vial.presentation.camera_wifi_join import CameraWifiJoin
from sigma_vial.presentation.main_window import MainWindow


@pytest.fixture(autouse=True)
def simulated_camera_ports(monkeypatch):
    monkeypatch.setattr("sigma_vial.presentation.camera_central.camera_ports", lambda: [])


@pytest.fixture
def wifi_disponible(monkeypatch):
    monkeypatch.setattr(CameraWifiJoin, "start", lambda join: join.finished.emit(True))


@contextmanager
def camera_server(color):
    import cv2
    import numpy as np

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            if server.offline.is_set():
                self.send_error(503)
                return
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            server.connections += 1
            try:
                n = 0
                while not server.stop.wait(0.04):
                    if server.stalled.is_set():
                        continue
                    pixels = np.full((80, 120, 3), color, dtype=np.uint8)
                    pixels[:, n % 110 : n % 110 + 6] = 255
                    jpeg = cv2.imencode(".jpg", pixels)[1].tobytes()
                    self.wfile.write(
                        b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: "
                        + str(len(jpeg)).encode()
                        + b"\r\n\r\n"
                        + jpeg
                        + b"\r\n"
                    )
                    n += 1
            except OSError:
                pass
            finally:
                server.connections -= 1

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.stop = Event()
    server.stalled = Event()
    server.offline = Event()
    server.connections = 0
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/stream", server
    finally:
        server.stop.set()
        server.shutdown()
        server.server_close()
        thread.join()


def test_four_camera_lifecycle(qtbot, tmp_path):
    pytest.importorskip("cv2")
    settings = QSettings(str(tmp_path / "cameras.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    center.show()
    n, s, e, w = Access
    panels = center.panels
    assert all(p.state.text() == "Sin configurar" for p in panels.values())
    with camera_server((0, 0, 215)) as (red, first), camera_server((255, 0, 0)) as (blue, second):
        center.assign(n, red)
        center.assign(s, blue)
        qtbot.waitUntil(
            lambda: all(panels[a].state.text() == "En vivo" for a in (n, s)), timeout=10000
        )
        assert panels[n].video.image.pixelColor(119, 40).red() > 180
        assert panels[s].video.image.pixelColor(119, 40).blue() > 180
        with pytest.raises(ValueError):
            center.assign(e, red)
        center.focus_camera(n)
        assert panels[s].isHidden()
        streams = center.streams.copy()
        center.showMinimized()
        qtbot.waitUntil(lambda: center.full_geometry is not None and not center.isMinimized())
        assert all(p.isVisible() and p.details.isHidden() for p in panels.values())
        keys = [panels[a].video.image.cacheKey() for a in (n, s)]
        qtbot.waitUntil(
            lambda: all(
                panels[a].video.image.cacheKey() != k for a, k in zip((n, s), keys, strict=True)
            )
        )
        center.corner_button.click()
        assert center.focused == n
        assert center.streams == streams
        center.focus_camera(n)
        assert panels[s].isVisible()
        assert first.connections == second.connections == 1
        center.move(n, e)
        qtbot.waitUntil(lambda: panels[e].state.text() == "En vivo")
        assert panels[n].state.text() == panels[w].state.text() == "Sin configurar"
        first.stalled.set()
        qtbot.waitUntil(lambda: panels[e].state.text() == "Sin señal", timeout=8000)
        assert panels[e].connection_help.isVisible()
        assert "no está enviando imágenes" in panels[e].connection_help.text()
        assert panels[e].video.image.isNull()
        old = panels[s].video.image.cacheKey()
        qtbot.waitUntil(lambda: panels[s].video.image.cacheKey() != old)
        center.stop(s)
        center.start(s)
        qtbot.waitUntil(lambda: panels[s].state.text() == "En vivo", timeout=10000)
        center.close()
        qtbot.waitUntil(lambda: second.connections == 0 and not center.streams, timeout=7000)
        center.show()
        center.start(s)
        qtbot.waitUntil(lambda: panels[s].state.text() == "En vivo", timeout=10000)
        assert second.connections == 1
        center.assign(e, "")
        center.close()
        qtbot.waitUntil(lambda: not center.streams, timeout=7000)
    restored = CameraCentral(None, settings)
    qtbot.addWidget(restored)
    assert restored.urls == {s: blue}
    assert restored.panels[s].state.text() == "Desconectada"


def test_camera_address_validation():
    assert camera_url("HTTP://EXAMPLE.COM:80/stream#test") == "http://example.com/stream"
    for value in ("", "file:///video", "http://user:pw@localhost/stream", "http://"):
        with pytest.raises(ValueError):
            camera_url(value)


def test_wifi_preset_saves_each_access_and_starts_all_four(qtbot, tmp_path, wifi_disponible):
    settings = QSettings(str(tmp_path / "wifi.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    center.urls = {Access.NORTH: "COM9", Access.WEST: "http://192.168.4.240/stream"}
    center.configure_wifi_cameras()
    expected = {
        access: f"http://192.168.4.{suffix}/stream"
        for access, suffix in zip(Access, (240, 241, 242, 243), strict=True)
    }
    assert center.urls == expected
    assert center.active == set(expected)
    assert all(panel.state.text() == "Conectando…" for panel in center.panels.values())
    center.close()
    restored = CameraCentral(None, settings)
    qtbot.addWidget(restored)
    assert restored.urls == expected


def test_wifi_camera_decodes_frames_while_other_accesses_are_offline(
    monkeypatch, qtbot, tmp_path, wifi_disponible
):
    from sigma_vial.infrastructure.wifi_camera import PRESENTATION_STREAMS

    settings = QSettings(str(tmp_path / "cameras.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    with camera_server((255, 0, 0)) as (url, _):
        for access in Access:
            endpoint = url if access == Access.EAST else f"http://127.0.0.1:1/{access.name}"
            monkeypatch.setitem(PRESENTATION_STREAMS, access, endpoint)
        center.configure_wifi_cameras()
        east = center.panels[Access.EAST]
        qtbot.waitUntil(lambda: east.state.text() == "En vivo")
        assert east.video.image.pixelColor(119, 40).blue() > 180
        first = east.video.image.cacheKey()
        qtbot.waitUntil(lambda: first != east.video.image.cacheKey())
        qtbot.waitUntil(
            lambda: all(
                center.panels[access].state.text() == "Sin señal"
                for access in (Access.NORTH, Access.SOUTH, Access.WEST)
            ),
            timeout=5000,
        )
        center.close()


def test_group_start_keeps_saved_usb_ports_and_moved_wifi_cameras(qtbot, tmp_path, wifi_disponible):
    from sigma_vial.infrastructure.wifi_camera import PRESENTATION_STREAMS

    settings = QSettings(str(tmp_path / "mixed.ini"), QSettings.Format.IniFormat)
    settings.setValue("red_wifi", "presentacion")
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    north, south, east, west = Access
    center.urls = {
        north: "COM9",
        south: PRESENTATION_STREAMS[west],
        west: PRESENTATION_STREAMS[south],
    }
    expected = {**center.urls, east: PRESENTATION_STREAMS[east]}
    center.activate_all()
    assert center.urls == expected and center.active == set(Access)
    center.close()


def test_wifi_camera_recovers_after_live_stream_closes(monkeypatch):
    from sigma_vial.infrastructure import wifi_camera

    chunks = iter(([b"first"], [b"second"]))
    monkeypatch.setattr(wifi_camera, "_read_stream", lambda *_: next(chunks))
    stopping = Event()
    frames = wifi_camera.wifi_jpegs("http://192.168.4.242/stream", stopping)
    assert next(frames) == (b"first", None, None)
    assert next(frames) == (b"second", None, None)
    stopping.set()
    assert list(frames) == []


def test_campus_preset_persists_and_streams_without_switching_windows_wifi(
    qtbot, tmp_path, monkeypatch
):
    from sigma_vial.infrastructure.wifi_camera import CAMPUS_STREAMS

    settings = QSettings(str(tmp_path / "campus.ini"), QSettings.Format.IniFormat)
    monkeypatch.setattr(CameraWifiJoin, "start", lambda *_: pytest.fail("Cambio de red en CEIPA"))
    with ExitStack() as servers:
        for access in Access:
            url, _ = servers.enter_context(camera_server((30, 80, 160)))
            monkeypatch.setitem(CAMPUS_STREAMS, access, url)
        center = CameraCentral(None, settings)
        qtbot.addWidget(center)
        center.configure_wifi_cameras(CAMPUS_STREAMS)
        qtbot.waitUntil(lambda: center.live_count.text() == "4 de 4 cámaras en vivo")
        center.close()
        restored = CameraCentral(None, settings)
        qtbot.addWidget(restored)
        assert restored.wifi_preset is CAMPUS_STREAMS
        assert restored.urls == CAMPUS_STREAMS
        restored.activate_all()
        qtbot.waitUntil(lambda: restored.live_count.text() == "4 de 4 cámaras en vivo")
        restored.close()


def test_one_click_from_dashboard_recovers_a_late_camera(
    monkeypatch, qtbot, tmp_path, wifi_disponible
):
    from sigma_vial.infrastructure.wifi_camera import PRESENTATION_STREAMS
    from sigma_vial.presentation import camera_central

    settings = QSettings(str(tmp_path / "arrival.ini"), QSettings.Format.IniFormat)
    settings.setValue("red_wifi", "presentacion")
    monkeypatch.setattr(camera_central, "QSettings", lambda *_: settings)
    window = MainWindow()
    qtbot.addWidget(window)
    window.show()
    monkeypatch.setattr(camera_central, "WIFI_RETRY_SECONDS", 0.15)
    with ExitStack() as servers:
        for access, color in zip(Access, (50, 100, 150, 200), strict=True):
            url, server = servers.enter_context(camera_server((color, color, color)))
            monkeypatch.setitem(PRESENTATION_STREAMS, access, url)
            if access is Access.SOUTH:
                south = server
                south.offline.set()
        view = window.findChild(QPushButton, "openCameraCentral")
        qtbot.mouseClick(view, Qt.MouseButton.LeftButton)
        center = window.camera_central
        try:
            assert center.isVisible()
            qtbot.waitUntil(lambda: center.panels[Access.SOUTH].state.text() == "Sin señal")
            assert center.panels[Access.SOUTH].video.image.isNull()
            south.offline.clear()
            qtbot.waitUntil(
                lambda: all(panel.state.text() == "En vivo" for panel in center.panels.values()),
                timeout=7000,
            )
            assert center.live_count.text() == "4 de 4 cámaras en vivo"
            streams = center.streams.copy()
            original = center.geometry()
            center.corner_button.click()
            compact = center.size()
            assert compact.width() < original.width() and compact.height() < original.height()
            area = center.screen().availableGeometry()
            assert (
                center.frameGeometry().bottomRight() - area.bottomRight()
            ).manhattanLength() < 40
            center.size_buttons[1].click()
            assert center.width() > compact.width()
            center.size_buttons[0].click()
            assert center.live_count.text() == "4 de 4 cámaras en vivo"
            keys = {a: p.video.image.cacheKey() for a, p in center.panels.items()}
            qtbot.waitUntil(
                lambda: all(center.panels[a].video.image.cacheKey() != k for a, k in keys.items())
            )
            assert center.streams == streams
            center.corner_button.click()
            assert center.size() == original.size()
            center.focus_camera(Access.NORTH)
            center.showMinimized()
            view.click()
            assert not center.isMinimized() and center.streams == streams
            assert center.focused is None and all(p.isVisible() for p in center.panels.values())
            for access, color in zip(Access, (50, 100, 150, 200), strict=True):
                assert abs(center.panels[access].video.image.pixelColor(119, 40).red() - color) < 8
            center.toggle(Access.SOUTH)
            assert Access.SOUTH not in center.active
            assert center.panels[Access.SOUTH].state.text() == "Desconectada"
            center.group_button.click()
            assert not center.active and center.live_count.text() == "0 de 4 cámaras en vivo"
            center.close()
            view.click()
            qtbot.waitUntil(lambda: center.live_count.text() == "4 de 4 cámaras en vivo")
        finally:
            center.close()


def test_windows_wifi_button_waits_for_confirmed_network(monkeypatch, qtbot, tmp_path):
    from sigma_vial.presentation import camera_central

    settings = QSettings(str(tmp_path / "network.ini"), QSettings.Format.IniFormat)
    settings.setValue("red_wifi", "presentacion")
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    monkeypatch.setattr(camera_central.sys, "platform", "win32")
    monkeypatch.setattr(center.wifi_join, "start", lambda: None)
    center.group_button.click()
    assert not center.active and center.waiting_for_wifi == set(Access)
    center.wifi_join.finished.emit(False)
    assert not center.active and not center.waiting_for_wifi
    assert not center.network_help.isHidden()
    center.group_button.click()
    center.group_button.click()
    center.wifi_join.finished.emit(True)
    assert not center.active and not center.waiting_for_wifi
    center.group_button.click()
    center.wifi_join.finished.emit(True)
    assert center.active == set(Access) and center.network_help.isHidden()
    center.close()


def test_wifi_loss_is_rechecked_without_losing_the_active_streams(monkeypatch, qtbot, tmp_path):
    from sigma_vial.infrastructure.wifi_camera import PRESENTATION_STREAMS
    from sigma_vial.presentation import camera_central

    settings = QSettings(str(tmp_path / "roaming.ini"), QSettings.Format.IniFormat)
    settings.setValue("red_wifi", "presentacion")
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    monkeypatch.setattr(camera_central.sys, "platform", "win32")
    checks = []
    monkeypatch.setattr(center.wifi_join, "start", lambda: checks.append(True))
    with camera_server((0, 60, 200)) as (url, north):
        north.offline.set()
        for access in Access:
            endpoint = url if access is Access.NORTH else f"http://127.0.0.1:1/{access.name}"
            monkeypatch.setitem(PRESENTATION_STREAMS, access, endpoint)
        center.activate_all()
        center.wifi_join.finished.emit(True)
        center.next_wifi_check = 0
        qtbot.waitUntil(lambda: len(checks) == 2)
        assert not center.network_help.isHidden() and "Comprobando" in center.network_help.text()
        center.wifi_join.finished.emit(False)
        assert "Windows no pudo conectarse" in center.network_help.text()
        assert center.active == set(Access)
        center.activate_all()
        assert len(checks) == 3
        center.wifi_join.finished.emit(True)
        assert "esperando imágenes" in center.network_help.text()
        north.offline.clear()
        qtbot.waitUntil(lambda: center.panels[Access.NORTH].state.text() == "En vivo", timeout=8000)
        assert center.network_help.isHidden()
        center.next_wifi_check = 0
        center.refresh()
        assert len(checks) == 3
        center.close()
        assert center.next_wifi_check is None


def test_usb_timeout_explains_how_to_recover(monkeypatch):
    from sigma_vial.infrastructure import live_stream

    def timeout(*args, **kwargs):
        raise TimeoutError

    monkeypatch.setattr(live_stream, "camera_jpegs", timeout)
    stream = live_stream.LiveStream("COM12")
    stream.run()
    assert "firmware/esp32-camara" in stream.error
    assert "suficiente energía" in stream.error


def test_detect_four_usb_cameras_assigns_ports_by_access(monkeypatch, qtbot, tmp_path):
    from PySide6 import QtSerialPort

    from sigma_vial.infrastructure.usb_camera import camera_ports

    class Port:
        def __init__(self, name, vendor, product):
            self.name, self.vendor, self.product = name, vendor, product

        def portName(self):
            return self.name

        def vendorIdentifier(self):
            return self.vendor

        def productIdentifier(self):
            return self.product

    ports = [
        Port("COM12", 0x1A86, 0x7523),
        Port("COM3", 0x10C4, 0xEA60),
        Port("COM10", 0x1A86, 0x7523),
        Port("COM9", 0x1A86, 0x7523),
        Port("COM11", 0x1A86, 0x7523),
    ]
    monkeypatch.setattr(QtSerialPort.QSerialPortInfo, "availablePorts", lambda: ports)
    monkeypatch.setattr("sigma_vial.presentation.camera_central.camera_ports", camera_ports)
    settings = QSettings(str(tmp_path / "usb-cameras.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    center.urls.update({Access.NORTH: "COM12", Access.WEST: "COM9"})
    center.configure_usb_cameras()
    assert center.urls == dict(zip(Access, ("COM9", "COM10", "COM11", "COM12"), strict=True))
    assert center.active == set(Access)
    center.close()


def test_campus_uses_usb_only_after_matching_camera_identity(monkeypatch):
    from sigma_vial.infrastructure import live_stream

    def timeout(*_):
        raise TimeoutError()

    stream = live_stream.LiveStream("http://sigma-cam-occidente.local/stream")
    stream.fallback_port = "COM12"
    monkeypatch.setattr(live_stream, "wifi_jpegs", timeout)
    monkeypatch.setattr(live_stream, "campus_identity", lambda *_: False)
    monkeypatch.setattr(live_stream, "camera_jpegs", lambda *_: pytest.fail("Cámara incorrecta"))
    with pytest.raises(OSError, match="no confirmó"):
        list(stream.jpegs())
    monkeypatch.setattr(
        live_stream, "campus_identity", lambda p, h, _: (p, h) == ("COM12", "sigma-cam-occidente")
    )
    monkeypatch.setattr(live_stream, "camera_jpegs", lambda *_: [(b"jpeg", None, None)])
    assert list(stream.jpegs()) == [(b"jpeg", None, None)]
    assert stream.transport == "USB · COM12"


def test_only_north_uses_fresh_frames_from_current_calibration(qtbot, tmp_path):
    from time import monotonic
    from types import SimpleNamespace

    from sigma_vial.infrastructure.image_vision import ImageFrame

    settings = QSettings(str(tmp_path / "north.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    n = Access.NORTH
    panel = center.panels[n]
    assert not panel.detect.isChecked() and not panel.detect.isEnabled()
    assert all(not hasattr(center.panels[a], "detect") for a in Access if a != n)
    center.urls[n] = "COM4"
    center.streams["COM4"] = SimpleNamespace()
    panel.detect.setEnabled(True)
    panel.detect.setChecked(True)
    panel.mark.click()
    for point in [(120, 20), (121, 22)]:
        center.pick_point(*point)
    assert len(panel.video.points) == 1 and not panel.calibrate.isEnabled()
    for point in [(125, 130), (155, 20), (158, 130)]:
        center.pick_point(*point)
    panel.calibrate.click()
    token = center.north_token
    assert token.points == panel.video.points and center.north_observation() is None
    center.north_frame = ImageFrame(None, monotonic(), token, 0)
    assert center.north_observation() == (token, 0)
    center.north_frame = ImageFrame(None, monotonic() - 3, token, 5)
    assert center.north_observation() is None
    panel.calibrate.click()
    center.north_frame = ImageFrame(None, monotonic(), token, 3)
    assert center.north_observation() is None
    panel.detect.setChecked(False)
    assert center.north_token is None and center.north_observation() is None


def test_automatic_alignment_uses_camera_pixels_and_loses_moved_reference(qtbot, tmp_path):
    from types import SimpleNamespace

    cv2 = pytest.importorskip("cv2")
    import numpy as np
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QImage, QPainter

    from sigma_vial.infrastructure.image_vision import ImageFrame
    from sigma_vial.presentation.intersection_scene import IntersectionScene

    scene = IntersectionScene()
    empty = False
    settings = QSettings(str(tmp_path / "cal.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings, north_scene=scene, north_clear=lambda: empty)
    qtbot.addWidget(center)
    panel = center.panels[Access.NORTH]
    center.urls[Access.NORTH] = "COM4"
    center.streams["COM4"] = SimpleNamespace()
    panel.detect.setEnabled(True)
    panel.detect.setChecked(True)
    assert len(center.markers) == 2
    image = QImage(640, 480, QImage.Format.Format_BGR888)
    with QPainter(image) as painter:
        scene.render(painter, QRectF(0, 0, 640, 480), QRectF(-280, -510, 480, 360))
    pixels = np.frombuffer(image.bits(), np.uint8).reshape(480, 640, 3)
    original = np.float32([(0, 0), (639, 0), (639, 479), (0, 479)])
    transform = cv2.getPerspectiveTransform(
        original, np.float32([(14, 38), (610, 10), (632, 467), (48, 432)])
    )
    frame = ImageFrame(cv2.warpPerspective(pixels, transform, (640, 480)), 1)
    expected = ((center.alignment.lanes + (280, 510)) * (4 / 3)).astype(np.float32)
    expected = cv2.perspectiveTransform(expected[None], transform)[0] / 2
    for _ in range(4):
        center.align_frame(panel, frame)
    assert center.north_token is None
    empty = True
    for _ in range(3):
        center.align_frame(panel, frame)
    assert np.allclose(center.north_token.points, expected, atol=2)
    # One briefly obscured code can validate the previous geometry. A fresh
    # calibration still requires both codes and expires if the image is blank.
    left_hidden = frame.pixels.copy()
    endpoints = cv2.perspectiveTransform(
        ((center.alignment.source[:4] + (280, 510)) * (4 / 3)).astype(np.float32)[None],
        transform,
    )[0]
    cv2.fillConvexPoly(left_hidden, endpoints.astype(np.int32), (255, 255, 255))
    assert center.alignment.locate(left_hidden) == center.north_token.points
    center.align_frame(panel, ImageFrame(np.zeros_like(pixels), 2))
    assert center.north_token is None and center.north_observation() is None
    panel.detect.setChecked(False)
    assert not center.markers


def test_vehicle_recognition_on_local_traffic_clip():
    pytest.importorskip("cv2")
    from sigma_vial.infrastructure.camera_analysis import CameraAnalysis
    from sigma_vial.infrastructure.image_vision import LocalVideoSource

    source = LocalVideoSource("assets/vision/traffic-demo.mp4")
    try:
        frame = source.read(4)
    finally:
        source.close()
    analyzer = CameraAnalysis()
    try:
        assert any(v.category == "automóvil" for v in analyzer.detect(frame))
    finally:
        analyzer.close()


def test_pc_analysis_tracks_each_access_and_revokes_partial_or_stale_priority(
    qtbot, tmp_path, monkeypatch
):
    from time import monotonic

    import numpy as np

    from sigma_vial.domain.image_tracking import ImageDetection
    from sigma_vial.infrastructure.image_vision import ImageFrame

    settings = QSettings(str(tmp_path / "pc.ini"), QSettings.Format.IniFormat)
    center = CameraCentral(None, settings)
    qtbot.addWidget(center)
    center.active.update(Access)
    center.urls.update({a: f"COM{i}" for i, a in enumerate(Access, 9)})
    assert center.camera_axis() is None
    counts = {Access.NORTH: 0, Access.SOUTH: 1, Access.EAST: 2, Access.WEST: 1}
    monkeypatch.setattr(
        center.analysis,
        "detect",
        lambda frame: tuple(
            ImageDetection((5 + i * 80, 20, 35 + i * 80, 60), "automóvil", 0.9)
            for i in range(int(frame.pixels[0, 0, 0]))
        ),
    )
    now = monotonic()
    for t in (now - 0.6, now):
        for access in Access:
            pixels = np.full((80, 220, 3), counts[access], np.uint8)
            center.analysis.offer(access, ImageFrame(pixels, t))

        def all_read(expected=t):
            center.analysis.poll()
            return all(
                a in center.analysis.readings
                and center.analysis.readings[a].frame.timestamp == expected
                for a in Access
            )

        qtbot.waitUntil(all_read)
    assert center.camera_counts() == counts and center.camera_axis() == "ew"
    center.stop(Access.WEST)
    assert center.camera_axis() is None and Access.WEST not in center.camera_counts()
    monkeypatch.setattr("sigma_vial.infrastructure.camera_analysis.monotonic", lambda: now + 10)
    assert center.camera_counts() == {}
    center.close()


@pytest.mark.parametrize(
    ("detect", "fast", "bad_frame"),
    [(False, False, False), (True, True, False), (True, True, True)],
)
def test_usb_camera_handles_fragmented_frame_and_closes(monkeypatch, detect, fast, bad_frame):
    from PySide6 import QtSerialPort

    from sigma_vial.infrastructure.usb_camera import NorthCalibration, camera_jpegs

    token = NorthCalibration() if detect else None

    class Port:
        def __init__(self):
            self.requests = []
            self.ack = False
            self.rates = []
            self.chunks = iter(
                ([b"SVJ2\x00\x00\x00\x00\xff"] if bad_frame else [])
                + [
                    b"boot\r\nSV",
                    b"J2\x04",
                    b"\x00\x00\x00\xffab",
                    b"cd",
                    b"SVJ2\x04\x00\x00\x00\x28abcd",
                ]
                if detect
                else [b"boot\r\nSV", b"J1\x04", b"\x00\x00\x00ab", b"cd"]
            )
            self.closed = False

        def setPortName(self, name):
            assert name == "COM4"

        def setBaudRate(self, rate):
            self.rates.append(rate)
            return True

        def open(self, mode):
            return True

        def clear(self):
            pass

        def write(self, request):
            self.requests.append(request)
            self.ack = request == b"F"
            return len(request)

        def waitForBytesWritten(self, timeout):
            return True

        def bytesAvailable(self):
            return 1

        def readAll(self):
            if self.ack:
                return b"SVF1" if fast else b""
            return next(self.chunks)

        def close(self):
            self.closed = True

    port = Port()
    monkeypatch.setattr(QtSerialPort, "QSerialPort", lambda: port)
    frames = camera_jpegs(camera_url(" com4 "), Event(), lambda: token)
    assert next(frames) == (b"abcd", token, None)
    if detect:
        assert next(frames) == (b"abcd", token, 40)
        if bad_frame:
            assert port.requests == [b"F", token.command(), token.command(), b"N"]
            assert port.rates == [460800, 921600, 460800]
        else:
            assert port.requests == [b"F", token.command(), b"F", b"N"]
            assert port.rates == [460800, 921600, 460800, 921600, 460800]
    else:
        assert port.requests == [b"F", b"J"]
    frames.close()
    assert port.closed

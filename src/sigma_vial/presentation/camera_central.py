"""Central de cámaras físicas, independiente de las observaciones del simulador."""

import json
import sys
from dataclasses import replace
from time import monotonic

from PySide6.QtCore import (
    QEvent,
    QPoint,
    QPointF,
    QRectF,
    QSettings,
    QSize,
    Qt,
    QTimer,
    QUrl,
    Signal,
)
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QMessageBox,
    QPushButton,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from sigma_vial.domain.scenario import Access
from sigma_vial.infrastructure.camera_analysis import CameraAnalysis
from sigma_vial.infrastructure.live_stream import LiveStream
from sigma_vial.infrastructure.north_alignment import NorthAlignment, same_guides
from sigma_vial.infrastructure.presentation_wifi import PRESENTATION_SSID
from sigma_vial.infrastructure.usb_camera import NorthCalibration, camera_ports, com_port
from sigma_vial.infrastructure.wifi_camera import (
    CAMPUS_STREAMS,
    PRESENTATION_STREAMS,
    is_esp32_stream,
)
from sigma_vial.presentation.camera_wifi_join import CameraWifiJoin

SUGGESTED_URL = "http://172.20.10.2/stream"
WIFI_RETRY_SECONDS = 3
WIFI_RECHECK_SECONDS = 15
CENTRAL_STYLE = """
QDialog#cameraCentral { background: #101d2c; }
QFrame#cameraPanel { background: #203247; border: 1px solid #64788d; border-radius: 8px; }
QLabel#cameraTitle { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#cameraState { color: #dbe9f6; font-size: 14px; font-weight: 600; }
QLabel#liveCount { color: #ffffff; font-size: 18px; font-weight: 700; }
QLabel#cameraConnectionHelp { color: #ffe2a8; font-size: 12px; }
QCheckBox, QLabel#northHelp { color: #edf6ff; }
QPushButton, QToolButton {
    color: #142b44; background: #f4f7fb; border: 2px solid #acbbcc;
    border-radius: 6px; padding: 6px 12px;
}
QToolButton { padding-right: 22px; }
QPushButton:hover, QToolButton:hover, QToolButton:open {
    color: #142b44; background: #d6eafe; border-color: #7ea4c5;
}
QPushButton:focus, QToolButton:focus { border-color: #08709c; }
QToolButton::menu-indicator { subcontrol-position: right center; right: 6px; }
QMenu {
    color: #142b44; background: #f4f7fb; border: 1px solid #617890; padding: 4px;
}
QMenu::item {
    color: #142b44; background: #f4f7fb; padding: 7px 30px 7px 12px;
    border: 2px solid transparent; border-radius: 3px;
}
QMenu::item:selected { color: #102942; background: #c5e3fc; border-color: #216a98; }
QMenu::item:disabled { color: #586778; background: #e7ecf1; }
"""


def camera_url(text):
    if port := com_port(text):
        return port
    url = QUrl(text.strip(), QUrl.ParsingMode.StrictMode)
    if not url.isValid() or url.scheme() not in ("http", "https") or not url.host():
        raise ValueError("Introduce una URL completa que comience con http:// o https://.")
    if url.userInfo():
        raise ValueError("Usa una URL de video sin usuario ni contraseña.")
    url.setFragment(None)
    if url.port() == {"http": 80, "https": 443}[url.scheme()]:
        url.setPort(-1)
    if not url.path():
        url.setPath("/")
    return bytes(url.toEncoded()).decode("ascii")


class VideoDisplay(QWidget):
    pointPicked = Signal(int, int)

    def __init__(self):
        super().__init__()
        self.image = QImage()
        self.guides = False
        self.points = NorthCalibration().points
        self.vehicles = ()
        self.picking = False
        self.setMinimumSize(120, 75)

    def display(self, image):
        self.image = image
        self.update()

    def image_rect(self):
        size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        target = QRectF(0, 0, size.width(), size.height())
        target.moveCenter(QRectF(self.rect()).center())
        return target

    def mousePressEvent(self, event):
        if self.picking and event.button() == Qt.MouseButton.LeftButton and not self.image.isNull():
            target = self.image_rect()
            pos = event.position()
            if target.contains(pos):
                x = min(319, int(320 * (pos.x() - target.left()) / target.width()))
                y = min(239, int(240 * (pos.y() - target.top()) / target.height()))
                self.pointPicked.emit(x, y)
                return
        super().mousePressEvent(event)

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), "#10243d")
        if not self.image.isNull():
            target = self.image_rect()
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            painter.drawImage(target, self.image)
            for vehicle in self.vehicles:
                x1, y1, x2, y2 = vehicle.box
                sx = target.width() / self.image.width()
                sy = target.height() / self.image.height()
                box = QRectF(
                    target.left() + x1 * sx, target.top() + y1 * sy, (x2 - x1) * sx, (y2 - y1) * sy
                )
                painter.setPen(QPen(QColor("#ffda58"), 2))
                painter.drawRect(box)
                label = painter.fontMetrics().boundingRect(vehicle.category).adjusted(-3, -2, 3, 2)
                label.moveBottomLeft(box.topLeft().toPoint())
                if label.top() < target.top():
                    label.moveTop(int(target.top()))
                painter.fillRect(label, QColor("#142b44"))
                painter.drawText(label, Qt.AlignmentFlag.AlignCenter, vehicle.category)
            if self.guides:
                painter.setPen(QPen(QColor("#00ffb4"), 2, Qt.PenStyle.DashLine))
                points = [
                    QPointF(
                        target.left() + target.width() * x / 320,
                        target.top() + target.height() * y / 240,
                    )
                    for x, y in self.points
                ]
                for index, point in enumerate(points):
                    painter.drawEllipse(point, 2, 2)
                    if index % 2:
                        painter.drawLine(points[index - 1], point)


class CameraPanel(QFrame):
    def __init__(self, central, access):
        super().__init__()
        self.setObjectName("cameraPanel")
        self.setAccessibleName(access.value)
        title = QLabel(access.value)
        title.setObjectName("cameraTitle")
        self.video = VideoDisplay()
        self.state = QLabel()
        self.state.setObjectName("cameraState")
        self.transport = QLabel()
        self.transport.setObjectName("northHelp")
        self.connection_help = QLabel()
        self.connection_help.setObjectName("cameraConnectionHelp")
        self.connection_help.setWordWrap(True)
        self.connection_help.hide()
        self.expand = QPushButton("Ampliar")
        self.expand.clicked.connect(lambda: central.focus_camera(access))
        self.options = QToolButton()
        self.options.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.options.setText("Opciones")
        self.options.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(self.options)
        self.connection_action = menu.addAction("Conectar", lambda: central.toggle(access))
        self.edit_action = menu.addAction("Editar URL", lambda: central.configure(access))
        move = menu.addMenu("Mover a")
        self.move_action = move.menuAction()
        for other in Access:
            if other != access:
                action = move.addAction(other.value)
                action.triggered.connect(
                    lambda checked=False, dest=other: central.move(access, dest)
                )
        self.remove_action = menu.addAction("Quitar asignación", lambda: central.assign(access, ""))
        self.options.setMenu(menu)
        controls = QHBoxLayout()
        controls.addWidget(self.expand, 1)
        controls.addWidget(self.options)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 10, 12, 12)
        header = QHBoxLayout()
        header.addWidget(title, 1)
        header.addWidget(self.transport)
        header.addWidget(self.state)
        layout.addLayout(header)
        layout.addWidget(self.video, 1)
        self.details = QWidget()
        layout.addWidget(self.details)
        layout = QVBoxLayout(self.details)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addLayout(controls)
        layout.addWidget(self.connection_help)
        self.recognized = QLabel()
        self.recognized.setObjectName("northHelp")
        layout.addWidget(self.recognized)
        self.recognized.hide()
        if access is Access.NORTH:
            self.detect = QCheckBox("Medir la fila con esta cámara")
            self.detect.setEnabled(False)
            self.detect.toggled.connect(central.toggle_detection)
            self.calibrate = QPushButton("Calibrar con los carriles vacíos")
            self.calibrate.clicked.connect(central.calibrate_north)
            self.mark = QPushButton("Marcar los dos carriles")
            self.mark.clicked.connect(central.mark_lanes)
            self.auto_align = QPushButton("Volver a la alineación automática")
            self.auto_align.clicked.connect(lambda: central.toggle_detection(True))
            self.video.pointPicked.connect(central.pick_point)
            self.help = QLabel()
            self.help.setObjectName("northHelp")
            self.help.setWordWrap(True)
            layout.addWidget(self.detect)
            layout.addWidget(self.help)
            actions = QHBoxLayout()
            actions.addWidget(self.mark)
            actions.addWidget(self.calibrate)
            layout.addLayout(actions)
            layout.addWidget(self.auto_align)
            self.auto_align.hide()
            self.help.hide()
            self.calibrate.hide()
            self.mark.hide()

    def status(self, text, button, configured=True, detail=""):
        self.state.setText(text)
        self.state.setToolTip("")
        self.connection_action.setText(button)
        for action in (self.edit_action, self.move_action, self.remove_action):
            action.setVisible(configured)
        self.connection_help.setText(detail)
        self.connection_help.setVisible(bool(detail))
        if text != "En vivo":
            self.transport.clear()
            self.video.display(QImage())


class CameraCentral(QDialog):
    openLaboratory = Signal()
    analysisChanged = Signal(str)

    def __init__(self, owner, settings=None, *, north_scene=None, north_clear=lambda: True):
        super().__init__(owner)
        self.setWindowFlag(Qt.WindowType.WindowMinimizeButtonHint)
        self.setObjectName("cameraCentral")
        self.setStyleSheet(CENTRAL_STYLE)
        self.setWindowTitle("SIGMA VIAL · Central de Monitoreo")
        self.resize(1024, 700)
        self.full_geometry = None
        self.full_focus = None
        self.corner_size = QSize(460, 300)
        self.settings = settings if settings is not None else QSettings("SIGMA VIAL", "Cámaras")
        self.wifi_preset = (
            PRESENTATION_STREAMS
            if self.settings.value("red_wifi") == "presentacion"
            else CAMPUS_STREAMS
        )
        self.urls = {}
        try:
            saved = json.loads(self.settings.value("accesos", "{}", type=str))
        except ValueError:
            saved = {}
        for access in Access:
            if isinstance(saved, dict) and isinstance(saved.get(access.name), str):
                try:
                    url = camera_url(saved[access.name])
                except ValueError:
                    continue
                if url not in self.urls.values():
                    self.urls[access] = url
        self.active = set()
        self.waiting_for_wifi = set()
        self.next_wifi_check = None
        self.streams = {}
        self.campus_ports = {}
        self.retry_at = {}
        self.wifi_join = CameraWifiJoin(self)
        self.wifi_join.finished.connect(self._wifi_joined)
        self.panels = {}
        self.focused = None
        self.north_token = None
        self.analysis = CameraAnalysis()
        self.analysis_summary = ""
        self.north_frame = None
        self.north_scene = north_scene
        self.north_clear = north_clear
        self.alignment = None
        self.markers = []
        self.candidate = None
        self.stable_frames = 0
        layout = QVBoxLayout(self)
        toolbar = QHBoxLayout()
        self.live_count = QLabel("0 de 4 cámaras en vivo")
        self.live_count.setObjectName("liveCount")
        toolbar.addWidget(self.live_count, 1)
        self.analyze = QCheckBox("Analizar tráfico en el PC")
        self.analyze.setChecked(True)
        self.analyze.toggled.connect(self.reset_analysis)
        toolbar.addWidget(self.analyze)
        self.group_button = QPushButton("Activar las 4 cámaras")
        self.group_button.clicked.connect(self.toggle_all)
        toolbar.addWidget(self.group_button)
        settings_button = QToolButton()
        settings_button.setText("Ajustes")
        settings_button.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        menu = QMenu(settings_button)
        menu.addAction(
            "Usar las cámaras de Estudiantes-CEIPA",
            lambda: self.configure_wifi_cameras(CAMPUS_STREAMS),
        )
        menu.addAction(
            "Usar las cámaras Wi-Fi del procesador",
            lambda: self.configure_wifi_cameras(PRESENTATION_STREAMS),
        )
        menu.addAction("Detectar y conectar las cuatro cámaras USB", self.configure_usb_cameras)
        menu.addSeparator()
        menu.addAction(
            "Monitoreo simulado y laboratorio de visión", lambda: self.openLaboratory.emit()
        )
        settings_button.setMenu(menu)
        toolbar.addWidget(settings_button)
        self.full_controls = (self.analyze, self.group_button, settings_button)
        self.size_buttons = []
        for label, factor, description in (
            ("−", 0.84, "Reducir ventana"),
            ("+", 1.2, "Agrandar ventana"),
        ):
            button = QToolButton()
            button.setText(label)
            button.setStyleSheet("QToolButton { padding: 2px 6px; }")
            button.setAccessibleName(description)
            button.setToolTip(description)
            button.clicked.connect(
                lambda checked=False, f=factor: self.resize_corner(self.size() * f)
            )
            button.hide()
            toolbar.addWidget(button)
            self.size_buttons.append(button)
        self.corner_button = QPushButton("Vista de esquina")
        self.corner_button.clicked.connect(lambda: self.set_compact(self.full_geometry is None))
        toolbar.addWidget(self.corner_button)
        layout.addLayout(toolbar)
        self.network_help = QLabel()
        self.network_help.setObjectName("cameraConnectionHelp")
        self.network_help.setWordWrap(True)
        self.network_help.hide()
        self.network_area = QWidget()
        network_layout = QVBoxLayout(self.network_area)
        network_layout.setContentsMargins(0, 0, 0, 0)
        network_layout.addWidget(self.network_help)
        layout.addWidget(self.network_area)
        self.grid = QGridLayout()
        layout.addLayout(self.grid, 1)
        for index, access in enumerate(Access):
            panel = self.panels[access] = CameraPanel(self, access)
            self.grid.addWidget(panel, index // 2, index % 2)
            self.idle(access)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self.refresh)
        QApplication.instance().aboutToQuit.connect(self.close)

    def set_compact(self, compact):
        if compact == (self.full_geometry is not None):
            return
        if compact:
            self.full_geometry = self.saveGeometry()
            self.full_focus = self.focused
            if self.focused is not None:
                self.focus_camera(self.focused)
            if self.isMaximized():
                self.showNormal()
        else:
            self.corner_size = self.size()
        for control in (*self.full_controls, self.network_area):
            control.setVisible(not compact)
        for panel in self.panels.values():
            panel.details.setVisible(not compact)
            panel.transport.setVisible(not compact)
            panel.layout().setContentsMargins(*((6, 4, 6, 4) if compact else (12, 10, 12, 12)))
            panel.video.setMinimumSize(QSize(90, 48) if compact else QSize(120, 75))
        self.live_count.setStyleSheet("font-size: 14px;" if compact else "")
        for button in self.size_buttons:
            button.setVisible(compact)
        self.corner_button.setText("Volver a la Central" if compact else "Vista de esquina")
        self.layout().activate()
        if compact:
            self.resize_corner(self.corner_size, dock=True)
        else:
            self.restoreGeometry(self.full_geometry)
            self.full_geometry = None
            if self.full_focus is not None:
                self.focus_camera(self.full_focus)

    def resize_corner(self, size, dock=False):
        area = self.screen().availableGeometry().adjusted(8, 8, -8, -8)
        margins = self.windowHandle().frameMargins()
        anchor = area.bottomRight() if dock else self.frameGeometry().bottomRight()
        self.resize(size.boundedTo(area.marginsRemoved(margins).size()))
        frame = self.frameGeometry().size()
        right = min(area.right(), anchor.x())
        bottom = min(area.bottom(), anchor.y())
        super().move(
            QPoint(
                max(area.left(), right - frame.width() + 1),
                max(area.top(), bottom - frame.height() + 1),
            )
        )

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.WindowStateChange and self.isMinimized():
            QTimer.singleShot(0, self, self._minimize_to_corner)

    def _minimize_to_corner(self):
        if (
            self.isMinimized()
            and self.isVisible()
            and not (self.parentWidget() and self.parentWidget().isMinimized())
        ):
            self.showNormal()
            self.set_compact(True)

    def activate_all(self):
        if self.wifi_preset is CAMPUS_STREAMS:
            ports = camera_ports()
            if len(ports) == len(Access):
                self.campus_ports = dict(zip(CAMPUS_STREAMS.values(), ports, strict=True))
        if self.focused is not None:
            self.focus_camera(self.focused)
        self.network_help.hide()
        if self.waiting_for_wifi:
            return
        join_processor = sys.platform == "win32" and self.wifi_preset is PRESENTATION_STREAMS
        # Un acceso movido conserva su cámara; una misma URL solo ocupa una tarjeta.
        defaults = {
            access: url
            for access, url in self.wifi_preset.items()
            if access not in self.urls and url not in self.urls.values()
        }
        if defaults:
            self.urls.update(defaults)
            self.save()
        for access, url in self.urls.items():
            if access in self.active:
                continue
            if join_processor and url in PRESENTATION_STREAMS.values():
                self.waiting_for_wifi.add(access)
                self.panels[access].status("Esperando Wi-Fi…", "Cancelar")
            else:
                self.start(access)
        if self.waiting_for_wifi or (join_processor and self._wifi_video_missing()):
            self.next_wifi_check = None
            self.wifi_join.start()
        self.update_group_controls()

    def _wifi_video_missing(self):
        states = [
            self.panels[access].state.text()
            for access in self.active
            if self.urls[access] in PRESENTATION_STREAMS.values()
        ]
        return bool(states) and all(state == "Sin señal" for state in states)

    def update_group_controls(self):
        live = sum(p.state.text() == "En vivo" for p in self.panels.values())
        text = (
            "Conectando al Wi-Fi del procesador…"
            if self.waiting_for_wifi and not live
            else f"{live} de 4 cámaras en vivo"
        )
        if self.live_count.text() != text:
            self.live_count.setText(text)
        label = (
            "Detener cámaras" if self.active or self.waiting_for_wifi else "Activar las 4 cámaras"
        )
        if self.group_button.text() != label:
            self.group_button.setText(label)

    def toggle_all(self):
        if not self.active and not self.waiting_for_wifi:
            self.activate_all()
            return
        self._end_wifi_join()
        for access in tuple(self.active):
            self.stop(access)
        self.update_group_controls()

    def _end_wifi_join(self):
        self.wifi_join.cancel()
        self.next_wifi_check = None
        for access in self.waiting_for_wifi:
            self.idle(access)
        self.waiting_for_wifi.clear()
        self.network_help.hide()

    def _wifi_joined(self, success):
        waiting = tuple(self.waiting_for_wifi)
        self._end_wifi_join()
        if success and (waiting or self.active):
            self.next_wifi_check = monotonic() + WIFI_RECHECK_SECONDS
        if not waiting and not self._wifi_video_missing():
            return
        if success:
            for access in waiting:
                self.start(access)
            if not waiting:
                self.network_help.setText(
                    "Wi-Fi del procesador comprobado. Seguimos esperando imágenes de las cámaras."
                )
                self.network_help.show()
        else:
            self.network_help.setText(
                f"Windows no pudo conectarse a {PRESENTATION_SSID}. "
                "Con el procesador encendido, pulsa «Ver las 4 cámaras» en la pantalla principal."
            )
            self.network_help.show()
        self.update_group_controls()

    def configure_wifi_cameras(self, preset=PRESENTATION_STREAMS):
        self._end_wifi_join()
        self.wifi_preset = preset
        self.settings.setValue("red_wifi", "ceipa" if preset is CAMPUS_STREAMS else "presentacion")
        for access, url in preset.items():
            if self.urls.get(access) != url:
                self.stop(access)
        self.urls.update(preset)
        self.save()
        self.activate_all()

    def configure_usb_cameras(self):
        self._end_wifi_join()
        cameras = camera_ports()
        if len(cameras) != 4:
            self.update_group_controls()
            QMessageBox.information(
                self,
                "Cámaras USB",
                f"Windows detecta {len(cameras)} de las 4 cámaras CH340 necesarias. "
                "Conecta las cuatro y vuelve a intentarlo.",
            )
            return
        assignments = dict(zip(Access, cameras, strict=True))
        for access, port in assignments.items():
            if self.urls.get(access) != port:
                self.stop(access)
        self.urls.update(assignments)
        self.save()
        self.activate_all()

    def closeEvent(self, event):
        self._end_wifi_join()
        self.retry_at.clear()
        self.timer.stop()
        for access in tuple(self.active):
            self.stop(access)
        for stream in self.streams.values():
            if hasattr(stream, "wait") and stream.isRunning():
                # La resolución de nombres del campus puede durar más que una lectura HTTP.
                stream.wait()
        self.streams.clear()
        self.analysis.close()
        self.analysis = CameraAnalysis()
        super().closeEvent(event)

    def idle(self, access):
        panel = self.panels[access]
        self.analysis.discard(access)
        panel.video.vehicles = ()
        panel.recognized.hide()
        if access is Access.NORTH:
            panel.detect.setChecked(False)
            panel.detect.setEnabled(False)
        if access in self.urls:
            panel.status("Desconectada", "Conectar")
        else:
            panel.status("Sin configurar", "Configurar cámara", False)

    def reset_analysis(self):
        for access, panel in self.panels.items():
            self.analysis.discard(access)
            panel.video.vehicles = ()
            panel.recognized.hide()
            panel.video.update()
        self.north_frame = None
        self.panels[Access.NORTH].detect.setChecked(False)
        self.update_analysis_summary()

    def camera_counts(self):
        counts = {}
        for access in self.active:
            reading = self.analysis.current(access)
            if reading is None or reading.stopped is None:
                continue
            if access is Access.NORTH and self.panels[access].detect.isChecked():
                observation = self.north_observation()
                if observation:
                    counts[access] = observation[1]
            else:
                counts[access] = len(reading.stopped)
        return counts

    def camera_axis(self):
        counts = self.camera_counts()
        if len(counts) != len(Access):
            return None
        ns = counts[Access.NORTH] + counts[Access.SOUTH]
        ew = counts[Access.EAST] + counts[Access.WEST]
        return "ns" if ns > ew else "ew" if ew > ns else None

    def update_analysis_summary(self):
        counts = self.camera_counts()
        if counts:
            detail = " · ".join(f"{a.value} {counts.get(a, '—')}" for a in Access)
            summary = f"Vehículos detenidos según el PC · {detail}"
            if len(counts) == len(Access):
                axis = self.camera_axis()
                if axis == "ns":
                    result = "Mayor fila en Norte–Sur."
                elif axis == "ew":
                    result = "Mayor fila en Oriente–Occidente."
                else:
                    result = "Empate entre los dos ejes." if any(counts.values()) else "Sin fila."
                summary += f"\n{result}"
        else:
            summary = "Procesamiento en este PC · Esperando imágenes."
        if not self.analyze.isChecked():
            summary = "Análisis de tráfico en pausa."
        if summary != self.analysis_summary:
            self.analysis_summary = summary
            self.analysisChanged.emit(summary)

    def toggle_detection(self, enabled):
        self.stop_alignment()
        panel = self.panels[Access.NORTH]
        self.north_token = self.north_frame = None
        panel.video.guides = enabled
        panel.video.picking = False
        if len(panel.video.points) != 4:
            panel.video.points = NorthCalibration().points
        panel.video.update()
        panel.help.setText("Mantén la cámara fija y marca los dos carriles antes de la cebra.")
        panel.help.setVisible(enabled)
        panel.calibrate.setVisible(enabled)
        panel.calibrate.setEnabled(enabled)
        panel.mark.setVisible(enabled)
        panel.auto_align.hide()
        if enabled and self.north_scene is not None:
            geometry = self.north_scene.geometry
            self.alignment = NorthAlignment(geometry.lane_width, geometry.stop_distance)
            for key, (x, y) in zip(self.alignment.ids, self.alignment.origins, strict=True):
                pixels = self.alignment.marker(key)
                h, w = pixels.shape
                image = QImage(
                    pixels.data, w, h, pixels.strides[0], QImage.Format.Format_Grayscale8
                )
                item = self.north_scene.addPixmap(QPixmap.fromImage(image))
                scale = self.alignment.side / self.alignment.marker_pixels
                margin = scale * self.alignment.margin
                item.setScale(scale)
                item.setPos(x - margin, y - margin)
                item.setZValue(100)
                self.markers.append(item)
            panel.video.guides = False
            panel.calibrate.hide()
            panel.help.setText("Apunta a las dos marcas de Norte con los carriles vacíos.")

    def stop_alignment(self):
        for item in self.markers:
            self.north_scene.removeItem(item)
        self.markers.clear()
        self.alignment = self.candidate = None
        self.stable_frames = 0

    def align_frame(self, panel, frame):
        points = self.alignment.locate(frame.pixels)
        if self.north_token and same_guides(self.north_token.points, points):
            return
        self.north_token = self.north_frame = None
        panel.video.guides = False
        if points is None or not self.north_clear():
            self.candidate = None
            self.stable_frames = 0
            panel.help.setText(
                "Encuadra ambas marcas de Norte. Puedes ampliar el cruce o marcar a mano."
                if points is None
                else "Esperando que se vacíen los carriles de Norte para calibrar."
            )
            return
        if not same_guides(self.candidate, points):
            self.candidate = points
            self.stable_frames = 0
        self.stable_frames += 1
        panel.help.setText("Carriles localizados. Mantén la cámara quieta un momento.")
        if self.stable_frames >= 2:
            panel.video.points = points
            panel.video.guides = True
            self.calibrate_north()

    def mark_lanes(self):
        self.stop_alignment()
        panel = self.panels[Access.NORTH]
        self.north_token = self.north_frame = None
        panel.video.guides = True
        panel.video.points = ()
        panel.video.picking = True
        panel.calibrate.show()
        panel.auto_align.setVisible(self.north_scene is not None)
        panel.calibrate.setEnabled(False)
        panel.help.setText("Carril 1: pulsa donde empieza la fila que quieres medir.")

    def pick_point(self, x, y):
        panel = self.panels[Access.NORTH]
        video = panel.video
        if not video.picking:
            return
        if len(video.points) % 2:
            px, py = video.points[-1]
            if abs(x - px) + abs(y - py) < 20:
                panel.help.setText("El tramo es muy corto. Pulsa más lejos sobre el mismo carril.")
                return
        video.points += ((x, y),)
        video.update()
        panel.help.setText(
            (
                "Carril 1: pulsa en el mismo carril, justo antes de la cebra.",
                "Carril 2: pulsa donde empieza la fila que quieres medir.",
                "Carril 2: pulsa en ese carril, justo antes de la cebra.",
                "Con los dos carriles vacíos, pulsa Calibrar.",
            )[len(video.points) - 1]
        )
        if len(video.points) == 4:
            video.picking = False
            panel.calibrate.setEnabled(True)

    def calibrate_north(self):
        stream = self.streams.get(self.urls.get(Access.NORTH))
        if stream and self.panels[Access.NORTH].detect.isChecked():
            self.north_frame = None
            self.north_token = NorthCalibration(self.panels[Access.NORTH].video.points)
            self.panels[Access.NORTH].help.setText("Tomando la referencia de la vía vacía…")

    def north_observation(self):
        frame = self.north_frame
        if (
            frame is not None
            and frame.north_count is not None
            and frame.north_token is self.north_token
            and monotonic() - frame.timestamp <= 2
        ):
            return self.north_token, frame.north_count
        return None

    def save(self):
        self.settings.setValue("accesos", json.dumps({a.name: u for a, u in self.urls.items()}))

    def configure(self, access):
        text, ok = QInputDialog.getText(
            self,
            f"Configurar cámara · {access.value}",
            "URL del video o puerto USB (ej. COM4) · Aceptar para conectar",
            text=self.urls.get(access, SUGGESTED_URL),
        )
        if ok:
            try:
                self.assign(access, camera_url(text))
            except ValueError as exc:
                QMessageBox.warning(self, "Configurar cámara", str(exc))

    def assign(self, access, url):
        if url and any(a != access and u == url for a, u in self.urls.items()):
            raise ValueError("Esta URL ya tiene un acceso. Usa Opciones → Mover a.")
        self.stop(access)
        if url:
            self.urls[access] = url
            self.start(access)
        else:
            self.urls.pop(access, None)
            self.idle(access)
        self.save()

    def move(self, source, dest):
        if dest in self.urls:
            QMessageBox.information(
                self, "Mover cámara", "El acceso de destino ya tiene una cámara."
            )
            return
        running = source in self.active
        if source is Access.NORTH:
            self.panels[source].detect.setChecked(False)
        self.analysis.discard(source)
        self.active.discard(source)
        self.urls[dest] = self.urls.pop(source)
        self.idle(source)
        self.idle(dest)
        if source in self.waiting_for_wifi:
            self.waiting_for_wifi.remove(source)
            self.waiting_for_wifi.add(dest)
            self.panels[dest].status("Esperando Wi-Fi…", "Cancelar")
        if running:
            self.start(dest)
        self.save()

    def toggle(self, access):
        if access not in self.urls:
            self.configure(access)
        elif access in self.active or access in self.waiting_for_wifi:
            self.stop(access)
        else:
            self.start(access)

    def start(self, access):
        self.active.add(access)
        self.panels[access].status("Conectando…", "Desconectar")
        self.timer.start()
        self.update_group_controls()

    def stop(self, access):
        if access in self.waiting_for_wifi:
            self.waiting_for_wifi.remove(access)
        self.active.discard(access)
        if not self.waiting_for_wifi and not any(
            self.urls[a] in PRESENTATION_STREAMS.values() for a in self.active
        ):
            self._end_wifi_join()
        self.retry_at.pop(self.urls.get(access), None)
        stream = self.streams.get(self.urls.get(access))
        if stream:
            stream.stopping.set()
        if not self.active and not self.streams:
            self.timer.stop()
        self.idle(access)
        self.update_group_controls()
        self.update_analysis_summary()

    def refresh(self):
        self.analysis.poll()
        for url, stream in list(self.streams.items()):
            if stream.stopping.is_set() and not stream.isRunning():
                del self.streams[url]
        for access in tuple(self.active):
            url = self.urls[access]
            panel = self.panels[access]
            stream = self.streams.get(url)
            if stream is None:
                if monotonic() < self.retry_at.get(url, 0):
                    continue
                self.retry_at.pop(url, None)
                stream = self.streams[url] = LiveStream(url)
                candidate = self.campus_ports.get(url, "")
                if url.endswith(".local/stream") and candidate not in self.urls.values():
                    stream.fallback_port = candidate
                stream.start()
            if stream.stopping.is_set():
                continue
            timeout = 18 if url in CAMPUS_STREAMS.values() and not stream.has_image else 5
            if not stream.isRunning() or monotonic() - stream.last_received > timeout:
                detail = stream.error or f"{url} no está enviando imágenes."
                if com_port(url) or is_esp32_stream(url) or self.wifi_preset is CAMPUS_STREAMS:
                    stream.stopping.set()
                    self.retry_at[url] = monotonic() + WIFI_RETRY_SECONDS
                    self.idle(access)
                    panel.status(
                        "Sin señal", "Detener reintentos", detail=f"{detail} Reintentando…"
                    )
                else:
                    self.stop(access)
                    panel.status("Sin señal", "Reintentar", detail=detail)
                panel.state.setToolTip(detail)
                continue
            frame = stream.take_frame()
            if frame is not None:
                pixels = frame.pixels
                height, width = pixels.shape[:2]
                image = QImage(
                    pixels.data, width, height, pixels.strides[0], QImage.Format.Format_BGR888
                )
                panel.video.display(image.copy())
                panel.state.setText("En vivo")
                panel.transport.setText(stream.transport or "Red")
                panel.state.setToolTip(stream.transport or url)
                panel.connection_action.setText("Desconectar")
                panel.connection_help.clear()
                panel.connection_help.hide()
                if (
                    sys.platform == "win32"
                    and self.wifi_preset is PRESENTATION_STREAMS
                    and url in PRESENTATION_STREAMS.values()
                ):
                    self.network_help.hide()
                    self.next_wifi_check = monotonic() + WIFI_RECHECK_SECONDS
                if self.analyze.isChecked():
                    if access is Access.NORTH:
                        frame = replace(frame, north_token=self.north_token)
                    self.analysis.offer(access, frame)
                if access is Access.NORTH:
                    panel.detect.setEnabled(self.analyze.isChecked())
                    if self.alignment is not None:
                        self.align_frame(panel, frame)
            if self.analyze.isChecked() and panel.state.text() == "En vivo":
                reading = self.analysis.current(access)
                panel.recognized.show()
                if reading is None:
                    panel.video.vehicles = ()
                    panel.recognized.setText(self.analysis.errors.get(access, "Analizando imagen…"))
                else:
                    panel.video.vehicles = reading.vehicles
                    stopped = "…" if reading.stopped is None else len(reading.stopped)
                    panel.recognized.setText(
                        f"Vehículos visibles: {len(reading.vehicles)} · Detenidos: {stopped}"
                    )
                    if (
                        access is Access.NORTH
                        and self.north_token
                        and reading.frame.north_token is self.north_token
                    ):
                        count = self.north_token.count_in_lanes(reading)
                        self.north_frame = replace(reading.frame, north_count=count)
                        value = count if count is not None else "…"
                        panel.help.setText(f"Detenidos en los carriles marcados: {value}")
        self.update_analysis_summary()
        if (
            self.next_wifi_check is not None
            and monotonic() >= self.next_wifi_check
            and self._wifi_video_missing()
        ):
            self.next_wifi_check = None
            self.network_help.setText("Comprobando la conexión del PC al Wi-Fi del procesador…")
            self.network_help.show()
            self.wifi_join.start()
        self.update_group_controls()
        if not self.active and not self.streams:
            self.timer.stop()

    def focus_camera(self, access):
        self.focused = None if self.focused == access else access
        for index, (which, panel) in enumerate(self.panels.items()):
            self.grid.removeWidget(panel)
            if self.focused == which:
                self.grid.addWidget(panel, 0, 0, 2, 2)
            elif self.focused is None:
                self.grid.addWidget(panel, index // 2, index % 2)
            panel.setVisible(self.focused in (None, which))
            panel.expand.setText("Volver a la cuadrícula" if self.focused == which else "Ampliar")

    def done(self, result):
        self._end_wifi_join()
        for access in tuple(self.active):
            self.stop(access)
        if self.focused:
            self.focus_camera(self.focused)
        super().done(result)
